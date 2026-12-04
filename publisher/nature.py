"""
Nature Journal Publisher Implementation
Handles extraction from Nature and Nature-family journals (Nature Physics, Nature Materials, etc.)
"""

from publisher.base import PublisherHandler
import re
import json
from pathlib import Path
from typing import Optional, Dict, List
import asyncio
from html import unescape
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from html_to_md_converter import cleanup_markdown, convert_html_to_markdown, mathml_to_latex_pandoc
from playwright.async_api import async_playwright

from publisher.wildcard import (
    convert_html_fragment_to_markdown,
    goto_and_capture_document,
    extract_abstract_with_fallbacks,
    find_generic_article_body,
    format_citation_as_text,
    init_extract_all_page,
    prepare_mathjax_html_fragment,
    set_actual_base_url,
    generate_reference_text_from_crossref,
)


class NatureHandler(PublisherHandler):
    """Handler for Nature and Springer Nature journals"""

    PUBLISHER = 'nature'

    def __init__(self, journal_name: str = 'nature', page=None, captured_data_dir=None, doi: str = None):
        """
        Initialize Nature handler

        Args:
            journal_name: Journal name (nature, nature_physics, nature_materials, etc.)
        """
        super().__init__(page=page, captured_data_dir=captured_data_dir, doi=doi)
        self.journal_name = journal_name

    async def extract_all(self, page=None, doi: str = None, captured: dict = None) -> dict:
        """Execute complete extraction flow for Nature articles

        Args:
            page: Playwright page object (should already be navigated to DOI)
            doi: DOI of the paper
            captured: unused; kept for the shared extract_all signature. The
                     article response arrives on _raw_server_html.

        Returns:
            dict with keys: 'metadata', 'links', 'fulltext_data', 'journal_name'
            where 'links' contains: 'pdf_url', 'figure_urls', 'supplemental_urls'
        """
        # Initialize page and managed resources using shared function
        page, managed_playwright, managed_browser, managed_context = await init_extract_all_page(
            self, page, doi, 'NatureHandler'
        )
        doi = self.doi  # resolve doi from handler after init (may have been None)


        # Get the actual page URL for correct base_url resolution
        set_actual_base_url(self, page)

        try:
            # 1. Extract metadata
            metadata = await self.extract_metadata(page)
            metadata['doi'] = doi

            # 2. Extract figures
            figure_urls = await self.get_figures(page, metadata)
            # Convert figure format to match APS format: {fig_id: {'url': '...', 'caption': '...'}}
            figure_urls_formatted = {}
            for fig_id, fig_data in figure_urls.items():
                figure_urls_formatted[fig_id] = {
                    'url': fig_data.get('url'),
                    'caption': fig_data.get('caption', '')
                }

            # 3. Extract references
            references, refs_raw = await self.extract_references(page)
            metadata['references'] = references
            metadata['_refs_raw'] = refs_raw

            # 4. Get supplemental materials links
            try:
                supplemental_urls, supplemental_descriptions = await self.get_supplemental_links(page)
            except:
                supplemental_urls = []
                supplemental_descriptions = {}

            # 5. Build links dict
            links = {
                'pdf_url': await self.get_pdf_url(page),  # May be None if PDF not accessible
                'figure_urls': figure_urls_formatted,
                'supplemental_urls': supplemental_urls,
                'supplemental_descriptions': supplemental_descriptions
            }

            # 6. The article HTML for the fulltext (Nature has no JSON API).
            # The raw server response, not the rendered DOM: Nature renders its
            # formulas with MathJax, which leaves nothing recoverable behind.
            fulltext_html = await self.get_page_html(page) or None

            # 6.5 Fetch inline table pages and convert to markdown
            table_data = {}
            if fulltext_html:
                table_infos = self._extract_table_infos(fulltext_html)
                if table_infos:
                    print(f"  📊 发现 {len(table_infos)} 个行内表格，正在获取...")
                for table_id, caption, href in table_infos:
                    table_page_html = await self._fetch_table_page(page, href, table_id)
                    if table_page_html:
                        table_md = self._convert_table_html_to_md(table_page_html)
                        if table_md:
                            # Use caption text as key for matching in convert_to_markdown
                            table_key = caption
                            table_data[table_key] = {'caption': caption, 'markdown': table_md}
                            print(f"    ✓ {caption}")

            links['table_data'] = table_data

            return {
                'metadata': metadata,
                'links': links,
                'fulltext_data': fulltext_html,  # Store HTML instead of JSON for Nature
                'journal_name': self.journal_name
            }
        finally:
            if managed_context is not None:
                try:
                    await managed_context.close()
                except:
                    pass
            if managed_browser is not None:
                try:
                    await managed_browser.close()
                except:
                    pass
            if managed_playwright is not None:
                try:
                    await managed_playwright.stop()
                except:
                    pass
            if managed_context is not None:
                self.page = None

    # ⚠️ Nature's own network listener is gone, the same one APS carried:
    # core.network_capture printed a line per response and wrote every HTML
    # document it saw into the paper's directory. Here it bought even less
    # than it did there -- the dict it filled was read by nothing, and step 7
    # of extract_all only printed that the capture had saved the HTML. The
    # workflow's capture holds the article response on _raw_server_html.

    # ------------------------------------------------------------------
    # Reading the page without scripting it
    # ------------------------------------------------------------------
    # Everything below used to run as page.evaluate() against the live DOM.
    # All four read things the server already sent -- <meta> tags, the
    # ld+json block, the supplementary section's links -- so the captured
    # response answers them, and the article page is left with navigation
    # and the passive listener.

    @staticmethod
    def _meta_map(html: str) -> dict:
        """``{name: content}`` for every meta tag that has both.

        Later duplicates overwrite earlier ones, which is what the JS did
        (``data[name] = content`` in a forEach) -- Nature emits one
        ``citation_author`` per author, so this keeps the last of them.
        Changing that here would quietly change the output.
        """
        data = {}
        if not html:
            return data
        for meta in BeautifulSoup(html, 'html.parser').find_all('meta'):
            name = (meta.get('name') or meta.get('property') or '').strip()
            content = (meta.get('content') or '').strip()
            if name and content:
                data[name] = content
        return data

    @staticmethod
    def _json_ld_entity(html: str):
        """The first ld+json entity carrying a description or an image."""
        if not html:
            return None
        for script in BeautifulSoup(html, 'html.parser').find_all(
                'script', attrs={'type': 'application/ld+json'}):
            try:
                data = json.loads(script.string or script.get_text() or '')
            except Exception:
                continue
            entity = data.get('mainEntity') if isinstance(data, dict) else None
            entity = entity or data
            if isinstance(entity, dict) and (entity.get('description')
                                             or entity.get('image')):
                return entity
        return None

    @staticmethod
    def _supplemental_candidates(html: str) -> list:
        """``[{href, label, section_title}]`` -- the links the JS collected."""
        if not html:
            return []
        soup = BeautifulSoup(html, 'html.parser')
        keywords = ('supplementary', 'supporting', 'supplemental', 'extended')
        links = []

        for section in soup.find_all('section', attrs={'data-title': True}):
            title = (section.get('data-title') or '')
            if not any(k in title.lower() for k in keywords):
                continue
            for link in section.find_all('a', href=True):
                links.append({
                    'href': link.get('href') or '',
                    'label': re.sub(r'\s+', ' ',
                                    link.get_text(' ', strip=True)).strip(),
                    'section_title': title,
                })

        selectors = ('a[data-test="supp-info-link"], '
                     'a[href*="static-content.springer.com/esm"], '
                     'a[href*="/esm/"], a[href*="MOESM"]')
        for link in soup.select(selectors):
            href = link.get('href') or ''
            label = re.sub(r'\s+', ' ',
                           link.get_text(' ', strip=True)).strip()
            if any(l['href'] == href and l['label'] == label for l in links):
                continue
            links.append({'href': href, 'label': label,
                          'section_title': 'Direct link'})
        return links

    @staticmethod
    def _supplemental_videos(html: str) -> list:
        """``[{url, filename, label}]`` for player-embedded supplementary videos."""
        if not html:
            return []
        soup = BeautifulSoup(html, 'html.parser')
        videos = []
        for box in soup.select('[data-video-selector]'):
            frame = box.find('iframe')
            src = (frame.get('data-src') or frame.get('src') or '') if frame else ''
            if 'video-cdn.net/watch' not in src:
                continue
            if src.startswith('//'):
                src = 'https:' + src
            caption = box.find(attrs={'data-test': 'bottom-caption'})
            label = re.sub(r'\s+', ' ', caption.get_text(' ', strip=True)).strip() if caption else ''
            # The ESM id ("MOESM1") names the file; the stream is mp4 whatever
            # the original format was (the caption still says "WMV").
            name = box.get('id') or f'video_{len(videos) + 1}'
            videos.append({'url': src, 'filename': f'{name}.mp4', 'label': label})
        return videos

    @staticmethod
    def _citation_references(html: str) -> list:
        """The ``citation_reference`` meta contents, in document order."""
        if not html:
            return []
        return [
            (meta.get('content') or '').strip()
            for meta in BeautifulSoup(html, 'html.parser').find_all(
                'meta', attrs={'name': 'citation_reference'})
            if (meta.get('content') or '').strip()
        ]

    async def extract_metadata(self, page) -> dict:
        """Extract metadata from Nature article page

        Extracts from:
        - Meta tags (citation_*, dc.*, prism.* prefixes)
        - JSON-LD structured data
        - HTML DOM elements

        Returns:
            Dictionary with extracted metadata
        """
        metadata = {
            'title': None,
            'authors': [],
            'author_emails': [],
            'abstract': None,
            'journal': None,
            'year': None,
            'volume': None,
            'issue': None,
            'pages': None,
            'doi': None,
            'author_with_affiliations': [],
            'corresponding_author_emails': [],
            'references': [],
            'image': [],
        }

        print("  🔍 Extracting metadata from Nature article...")

        # The captured server response, read once and reused below -- meta
        # tags, ld+json and the abstract all come out of the same string.
        html_content = await self.get_page_html(page)
        meta_data = self._meta_map(html_content)

        # Map meta tags to metadata fields
        metadata['title'] = meta_data.get('citation_title') or meta_data.get('dc.title')
        metadata['journal'] = meta_data.get('citation_journal_title', 'Nature')
        extracted_doi = (meta_data.get('citation_doi') or meta_data.get('prism.doi', '').replace('doi:', ''))
        metadata['doi'] = extracted_doi or metadata.get('doi')  # Fallback to passed-in DOI

        # Parse publication date (format: 2026/04/22 or 2026-04-22)
        pub_date = meta_data.get('citation_online_date', '')
        if pub_date:
            # Handle both / and - separators
            date_parts = pub_date.replace('-', '/').split('/')
            if len(date_parts) >= 1:
                metadata['year'] = date_parts[0]

        # Get first author from meta tag
        if meta_data.get('citation_author'):
            metadata['authors'].append(meta_data['citation_author'])

        print(f"  ✅ Title: {metadata['title'][:60] if metadata['title'] else 'N/A'}...")
        print(f"  ✅ Journal: {metadata['journal']}")
        print(f"  ✅ DOI: {metadata['doi']}")

        # JSON-LD, for non-abstract metadata such as image URLs.
        json_ld_data = self._json_ld_entity(html_content)

        try:
            metadata['abstract'] = self.extract_abstract_from_html_content(html_content)
        except Exception as e:
            print(f"  ⚠️  Abstract HTML extraction failed: {str(e)[:80]}")

        if not metadata['abstract'] and json_ld_data and 'description' in json_ld_data:
            metadata['abstract'] = json_ld_data['description']
            print(f"  ⚠️  Abstract fallback from JSON-LD: {metadata['abstract'][:60]}...")

        if json_ld_data and json_ld_data.get('image'):
            images = json_ld_data['image']
            if isinstance(images, str):
                images = [images]
            metadata['image'] = [img for img in images if isinstance(img, str) and img]
            print(f"  ✅ JSON-LD images: {len(metadata['image'])}")

        if json_ld_data:
            self.extract_authors_from_json_ld(json_ld_data, metadata)

        return metadata

    def extract_authors_from_json_ld(self, json_ld_data: dict, metadata: dict) -> None:
        """Extract author names, affiliations, and emails from JSON-LD author entries."""
        authors_data = json_ld_data.get('author') or []
        if isinstance(authors_data, dict):
            authors_data = [authors_data]
        if not isinstance(authors_data, list):
            return

        authors = []
        author_with_affiliations = []
        emails = []

        for author_data in authors_data:
            if isinstance(author_data, str):
                name = self.clean_text(author_data)
                affiliations = []
                email = None
            elif isinstance(author_data, dict):
                name = self.clean_text(author_data.get('name'))
                affiliations = self.extract_affiliations_from_json_ld(author_data.get('affiliation'))
                email = self.clean_text(author_data.get('email'))
            else:
                continue

            if not name:
                continue

            authors.append(name)
            author_entry = {
                'author': name,
                'affiliations': affiliations,
            }
            if email:
                author_entry['email'] = email
                emails.append(email)
            author_with_affiliations.append(author_entry)

        if authors:
            metadata['authors'] = authors
            metadata['author_with_affiliations'] = author_with_affiliations
            metadata['author_emails'] = emails
            metadata['corresponding_author_emails'] = emails
            print(f"  ✅ Authors found from JSON-LD: {len(authors)}")
            if emails:
                print(f"  ✅ Author emails found from JSON-LD: {len(emails)}")

    def extract_affiliations_from_json_ld(self, affiliation_data) -> List[str]:
        """Extract readable affiliation strings from JSON-LD affiliation entries."""
        if not affiliation_data:
            return []
        if isinstance(affiliation_data, (str, dict)):
            affiliation_data = [affiliation_data]
        if not isinstance(affiliation_data, list):
            return []

        affiliations = []
        seen = set()
        for affiliation in affiliation_data:
            if isinstance(affiliation, str):
                values = [affiliation]
            elif isinstance(affiliation, dict):
                values = []
                name = affiliation.get('name')
                address = affiliation.get('address')
                address_name = address.get('name') if isinstance(address, dict) else address

                if address_name:
                    values.append(address_name)
                elif name:
                    values.append(name)
            else:
                continue

            for value in values:
                value = self.clean_text(value)
                if value and value not in seen:
                    seen.add(value)
                    affiliations.append(value)

        return affiliations

    def clean_text(self, text) -> str:
        """Normalize text extracted from JSON-LD."""
        if text is None:
            return ""
        text = re.sub(r'\s+', ' ', unescape(str(text))).strip()
        return re.sub(r'\s+([),.;:])', r'\1', text)

    async def get_fulltext_url(self, page) -> Optional[str]:
        """Nature doesn't have a separate fulltext API, content is on the page itself"""
        return page.url

    async def get_pdf_url(self, page) -> Optional[str]:
        """Find PDF download URL

        Nature articles typically have a PDF button/link that needs to be located
        """
        print("  🔍 Looking for PDF download link...")

        actual_base_url = self.actual_base_url

        # Look for PDF download link - try multiple selectors
        selectors = [
            'a[href*=".pdf"]',
            'a[title*="PDF"]',
            '[class*="pdf-download"]',
            'a[href*="pdf"]',
            'button:has-text("PDF")',
            '[data-test*="pdf"]'
        ]

        for selector in selectors:
            try:
                pdf_link = await page.query_selector(selector)
                if pdf_link:
                    href = await pdf_link.get_attribute('href')
                    if href:
                        if not href.startswith('http'):
                            href = urljoin(actual_base_url, href)
                        print(f"  ✅ Found PDF: {href[:80]}...")
                        return href
            except:
                continue

        print("  ⚠️  PDF link not found (may require subscription)")
        return None

    async def get_supplemental_links(self, page) -> tuple:
        """Find Nature supplementary material file links.

        Searches for any section with title containing: supplementary, supporting,
        supplemental, extended (case-insensitive). Returns links from all matching sections.
        """
        print("  🔍 Looking for supplementary materials...")

        actual_base_url = self.actual_base_url

        candidates = self._supplemental_candidates(
            await self.get_page_html(page))

        supplemental_urls = []
        supplemental_descriptions = {}
        seen = set()
        section_sources = {}  # Track which section each URL came from

        for item in candidates:
            href = (item.get('href') or '').strip()
            if not href:
                continue

            url = urljoin(actual_base_url, href)
            url_lower = url.lower()
            if 'support.nature.com' in url_lower:
                continue
            if not (
                'static-content.springer.com/esm' in url_lower
                or '/esm/' in url_lower
            ):
                continue

            if url in seen:
                continue

            seen.add(url)
            supplemental_urls.append(url)

            filename = Path(urlparse(url).path).name
            label = item.get('label') or ''
            if filename and label:
                supplemental_descriptions[filename] = label

            # Track which section this came from
            section_title = item.get('section_title', 'Unknown')
            if url not in section_sources:
                section_sources[url] = section_title

        # Videos embedded with a player instead of linked as files: Springer's
        # ESM movies sit on movingimage (iframe data-src
        # //e.video-cdn.net/watch?video-id=…), an HLS stream. The downloader
        # hands such URLs to yt-dlp. Measured on 10.1007/s11104-011-0983-8:
        # "ESM 1 (WMV 21177 kb)" had no file link at all, so this found 0.
        for video in self._supplemental_videos(await self.get_page_html(page)):
            if video['url'] in seen:
                continue
            seen.add(video['url'])
            supplemental_urls.append(
                {'url': video['url'], 'filename': video['filename']})
            if video['label']:
                supplemental_descriptions[video['url']] = video['label']
            section_sources[video['url']] = 'Embedded video'

        if supplemental_urls:
            print(f"  ✅ Found supplementary materials: {len(supplemental_urls)}")
            # Group and display by section
            sections_found = {}
            for entry in supplemental_urls:
                url = entry['url'] if isinstance(entry, dict) else entry
                section = section_sources.get(url, 'Unknown')
                if section not in sections_found:
                    sections_found[section] = []
                sections_found[section].append(url)

            for section, urls in sections_found.items():
                print(f"     📋 From '{section}': {len(urls)} link(s)")
                for url in urls[:3]:
                    print(f"        - {url[:100]}...")
                if len(urls) > 3:
                    print(f"        ... and {len(urls) - 3} more")
        else:
            print("  ⚠️  Supplementary materials link not found")

        return supplemental_urls, supplemental_descriptions

    async def get_supplemental_url(self, page) -> Optional[str]:
        """Find the first supplementary materials link."""
        supplemental_urls, _ = await self.get_supplemental_links(page)
        if not supplemental_urls:
            return None
        first = supplemental_urls[0]
        return first['url'] if isinstance(first, dict) else first

    async def extract_references(self, page):
        """Parse references from citation_reference meta tags.

        Returns:
            (reference_text_list, raw_strings_list)
        """
        print("  🔍 Extracting references...")

        raw_refs = self._citation_references(await self.get_page_html(page))

        bibtex_refs = [
            self.format_citation_reference(ref)
            for ref in raw_refs
            if ref and ref.strip()
        ]

        if bibtex_refs:
            print(f"  ✅ References found from citation_reference meta tags: {len(bibtex_refs)}")
        else:
            print("  ⚠️  No references found")

        return bibtex_refs, raw_refs

    def format_citation_reference(self, citation_reference: str) -> str:
        """Format Nature citation_reference content as readable reference text.

        The meta content is semi-colon separated ``key=value`` pairs. It used
        to become a BibTeX entry; the reference list now keeps the citation as
        prose with its DOI link, which is what the Markdown is read for.
        """
        parts = {}
        for segment in (citation_reference or '').split(';'):
            if '=' not in segment:
                continue
            k, v = segment.split('=', 1)
            k = k.strip()
            v = re.sub(r'\s+', ' ', v).strip()
            if k and v:
                parts[k] = v
        if not parts:
            return (citation_reference or '').strip()
        return format_citation_as_text(parts)

    def extract_paragraphs_from_html_content(self, html_content: str) -> List[str]:
        """Extract paragraph, equation, and heading HTML blocks from Nature main-content.

        Falls back to generic article body extraction for non-Nature publishers
        (IOP, Springer, Elsevier) routed through the Nature handler.
        """
        soup = BeautifulSoup(html_content, 'html.parser')
        main_content_div = soup.find('div', {'class': 'main-content'})

        if not main_content_div:
            main_content_div = soup.find('div', {'class': 'main-content', 'data-nosnippet': ''})

        if not main_content_div:
            main_content_div = find_generic_article_body(soup)

        if not main_content_div:
            print("  ⚠️  main-content div not found")
            return []

        main_content_html = str(main_content_div)

        # Match figure blocks first so the paragraph regex doesn't grab their inner <p>.
        # ❌ A box illustration is also a div.c-article-section__figure, but
        # with no <figure>: the lazy match ran on to the *next* figure's
        # </figure> and swallowed everything between -- 10.1038/s41578-019-0124-1
        # lost Box 2 and Box 3 whole, with Fig. 2 printed in their place. The
        # body may not cross the start of another figure div.
        # ⚠️ The guard is the exact class token: a real figure's own children
        # are c-article-section__figure-item / -description, which must not
        # stop it.
        _FIG_OPEN = r'<div[^>]*class="[^"]*c-article-section__figure[^"]*"[^>]*>'
        _FIG_TOKEN = r'<div[^>]*class="(?:[^"]*\s)?c-article-section__figure(?=[\s"])'
        figure_matches = list(re.finditer(
            _FIG_OPEN + r'((?:(?!' + _FIG_TOKEN + r').)*?)</figure>\s*</div>',
            main_content_html,
            re.DOTALL,
        ))
        figure_spans = [(m.start(), m.end()) for m in figure_matches]
        # The box illustrations themselves: an image, no caption.
        illustration_matches = [
            m for m in re.finditer(
                r'<div[^>]*class="[^"]*c-article-section__illustration[^"]*"[^>]*>.*?(?:</picture>|<img\b[^>]*>)',
                main_content_html, re.DOTALL)
            if not any(s <= m.start() < e for s, e in figure_spans)
        ]

        def _inside_figure(pos: int) -> bool:
            return any(s <= pos < e for s, e in figure_spans)

        # `<p\b` so the regex doesn't accidentally match <picture>
        paragraph_matches = [
            m for m in re.finditer(r'<p\b[^>]*>(.*?)</p>', main_content_html, re.DOTALL)
            if not _inside_figure(m.start())
        ]
        equation_matches = list(
            re.finditer(
                r'<div[^>]*class="c-article-equation"[^>]*>(.*?)</div>\s*</div>',
                main_content_html,
                re.DOTALL,
            )
        )
        heading_matches = list(re.finditer(r'<h([2-6])[^>]*>(.*?)</h\1>', main_content_html, re.DOTALL))
        table_matches = list(re.finditer(
            r'<div[^>]*class="c-article-table"[^>]*>(.*?)</figure>\s*</div>',
            main_content_html,
            re.DOTALL,
        ))

        ordered_items = []
        for match in paragraph_matches:
            ordered_items.append((match.start(), match.group(0)))
        for match in equation_matches:
            ordered_items.append((match.start(), match.group(0)))
        for match in heading_matches:
            ordered_items.append((match.start(), match.group(0)))
        for match in table_matches:
            ordered_items.append((match.start(), match.group(0)))
        for match in figure_matches:
            ordered_items.append((match.start(), match.group(0)))
        for match in illustration_matches:
            ordered_items.append((match.start(), match.group(0)))

        ordered_items.sort(key=lambda item: item[0])
        items = [content for _, content in ordered_items]

        print(f"  ✅ Main content blocks: {len(paragraph_matches)} paragraphs, {len(equation_matches)} equations, {len(heading_matches)} headings, {len(table_matches)} tables, {len(figure_matches)} figures")
        return items

    def extract_paragraphs_from_html(self, html_file: str) -> List[str]:
        """Extract paragraph and equation HTML blocks from a Nature HTML file."""
        with open(html_file, 'r', encoding='utf-8') as f:
            html_content = f.read()
        return self.extract_paragraphs_from_html_content(html_content)

    # ------------------------------------------------------------------
    # Table page fetching and conversion
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_table_infos(html_content: str) -> list:
        """Extract (table_id, caption, url) tuples from main article HTML."""
        soup = BeautifulSoup(html_content, 'html.parser')
        table_infos = []
        for table_div in soup.find_all('div', class_='c-article-table'):
            table_id = table_div.get('id', '')
            figcaption = table_div.find('figcaption')
            caption = figcaption.get_text(' ', strip=True) if figcaption else ''
            caption = re.sub(r'\s+', ' ', caption).strip()
            table_link = table_div.find('a', href=re.compile(r'/tables?/\d+'))
            href = table_link.get('href', '') if table_link else ''
            if href:
                table_infos.append((table_id, caption, href))
        return table_infos

    async def _fetch_table_page(self, page, table_url: str,
                                table_id: str = '') -> str:
        """Open a table page and return the response the server sent.

        Nature keeps inline tables on their own pages, so this is the one
        navigation the handler makes beyond the article. It reads the raw
        document rather than page.content(): a table can carry formulas, and
        MathJax rewrites them in the rendered DOM exactly as in the article.
        Retries live in goto_and_capture_document, which also explains the
        ways a capture can come back empty.

        The document lands as ``table_<id>.html`` beside the other captures --
        it is a page this run fetched, and the markdown is built from it.

        The article stays available regardless: _raw_server_html was pinned
        before this ran, so get_page_html still answers with the article even
        though the page is now standing on a table.
        """
        full_url = table_url if table_url.startswith('http') else self.actual_base_url + table_url
        html = await goto_and_capture_document(
            page, full_url, label=f"\u8868\u683c\u9875 {table_id or table_url}")
        if not html:
            print(f"  \u26a0\ufe0f  \u8868\u683c\u9875\u59cb\u7ec8\u672a\u6355\u83b7\u5230\u539f\u59cb\u54cd\u5e94\uff0c\u8df3\u8fc7"
                  f"\uff08\u5b81\u53ef\u7f3a\u8fd9\u5f20\u8868\uff0c\u4e5f\u4e0d\u7528\u516c\u5f0f\u5df2\u88ab\u66ff\u6389\u7684 DOM\uff09")
            return ''
        self._save_table_html(html, table_id)
        return html

    def _save_table_html(self, html: str, table_id: str) -> None:
        """Land a fetched table page beside the other captures."""
        if not html or not self.captured_data_dir:
            return
        safe = re.sub(r'[^A-Za-z0-9_.-]', '_', table_id or 'table')[:60]
        try:
            out = Path(self.captured_data_dir) / f'table_{safe}.html'
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(html, encoding='utf-8')
            print(f"    \u2713 {out.name} \u5df2\u4fdd\u5b58 ({out.stat().st_size:,} bytes)")
        except Exception as exc:
            print(f"    \u26a0\ufe0f  table_{safe}.html \u4fdd\u5b58\u5931\u8d25: {str(exc)[:60]}")

    @classmethod
    def _convert_table_html_to_md(cls, table_page_html: str) -> str:
        """Convert a Nature table page to a markdown table with footnotes.

        Pre-processes MathJax in table cells and footer (data-mathml → LaTeX)
        before converting to markdown via pandoc.
        """
        soup = BeautifulSoup(table_page_html, 'html.parser')
        table = soup.find('table')
        if not table:
            return ''

        # Use the shared MathJax handler so we cover BOTH the post-render
        # MathJax 2.x form (span.mathjax-tex wrapping a MathJax_SVG span or a
        # <script type="math/tex"> source) AND the pre-render form (raw
        # <span class="mathjax-tex">\(D_t\)</span> — this is what we see now
        # that page-level MathJax is blocked). The old bespoke pass only
        # handled MathJax_SVG; on this paper the pre-render path applied to
        # every <td>, so every math cell got decomposed and the table body
        # collapsed to empty rows.
        prepared_html, math_formulas = prepare_mathjax_html_fragment(
            str(table), placeholder_prefix="MATHPLACEHOLDER"
        )

        # Convert <table> to markdown via pandoc
        import pypandoc
        md = pypandoc.convert_text(
            prepared_html, 'md', format='html', extra_args=['--wrap=none']
        )
        md = md.strip()

        # Restore LaTeX placeholders — prepare_mathjax_html_fragment already
        # wraps each formula in the placeholder text with $…$ / $$…$$.
        for idx, latex in enumerate(math_formulas):
            md = md.replace(f"MATHPLACEHOLDER{idx:03d}MATHEND", latex)

        # Collapse whitespace-only rows (pandoc often inserts empty table rows)
        md = re.sub(r'\|\s+\|\s+(\|\s+)*\n', '', md)

        # ---- Extract table footer / annotations ----
        footer_md = ''
        footer_div = soup.find('div', class_='c-article-table-footer')
        if footer_div:
            # Remove the class attribute so pandoc doesn't emit fenced div markers
            del footer_div['class']
            # Remove the wrapper <div> tags entirely — we only want the content
            footer_contents = ''.join(str(c) for c in footer_div.children)

            # Pre-process MathJax in footer the same way
            footer_placeholders = {}
            footer_soup = BeautifulSoup(footer_contents, 'html.parser')
            for math_span in footer_soup.find_all('span', class_='MathJax_SVG'):
                mathml = math_span.get('data-mathml', '')
                latex = mathml_to_latex_pandoc(mathml) if mathml else ''
                if latex:
                    placeholder = f"MATHPLACEHOLDER{len(footer_placeholders):03d}MATHEND"
                    footer_placeholders[placeholder] = latex
                    wrapper = math_span.find_parent('span', class_='mathjax-tex')
                    if wrapper:
                        wrapper.replace_with(BeautifulSoup(placeholder, 'html.parser'))
                    else:
                        math_span.replace_with(BeautifulSoup(placeholder, 'html.parser'))

            for tag in footer_soup.find_all('span', class_=['MathJax_Preview', 'mathjax-tex']):
                tag.decompose()

            footer_html = str(footer_soup)
            footer_md = pypandoc.convert_text(footer_html, 'md', format='html', extra_args=['--wrap=none'])
            footer_md = footer_md.strip()

            for placeholder, latex in footer_placeholders.items():
                footer_md = footer_md.replace(placeholder, latex)

            footer_md = re.sub(r'\s+', ' ', footer_md).strip()
            if footer_md:
                footer_md = '\n\n' + footer_md + '\n'

        return '\n' + md + '\n' + footer_md

    # ------------------------------------------------------------------
    # Paragraph conversion
    # ------------------------------------------------------------------

    def convert_paragraph(self, paragraph_html: str) -> str:
        """Convert one HTML paragraph/equation/heading block to cleaned Markdown."""
        try:
            # Ensure paragraph_html is not None
            if not paragraph_html:
                return ""

            stripped = paragraph_html.strip()

            # Box illustration (see extract_paragraphs_from_html_content): just
            # the image, no alt -- it has no caption or number of its own.
            if re.match(r'<div[^>]*class="[^"]*c-article-section__illustration', stripped):
                ill = BeautifulSoup(stripped, 'html.parser')
                src = ''
                source = ill.find('source')
                if source and source.get('srcset'):
                    src = source['srcset'].split(',')[0].strip().split()[0]
                elif ill.find('img'):
                    src = ill.find('img').get('src', '')
                if src.startswith('//'):
                    src = 'https:' + src
                return f"![]({src})" if src else ""

            # Handle headings: route through the shared MathJax pipeline so
            # inline math / italics / sup-sub inside a title survive
            # (get_text() would strip them, silently truncating headings like
            # "Effect of B on ne τ").
            h_match = re.match(r'<h([2-6])[^>]*>(.*?)</h\1>', stripped, re.DOTALL)
            if h_match:
                level = int(h_match.group(1))
                prefix = '#' * (level + 1)  # h2 → ###, h3 → ####
                inner_html = h_match.group(2).strip()
                heading_md = ''
                if inner_html:
                    try:
                        prepared, formulas = prepare_mathjax_html_fragment(
                            f"<p>{inner_html}</p>", "NATUREHDR"
                        )
                        heading_md = convert_html_to_markdown(prepared)
                        for _idx, _latex in enumerate(formulas):
                            heading_md = heading_md.replace(
                                f"NATUREHDR{_idx:03d}MATHEND", _latex
                            )
                        heading_md = cleanup_markdown(heading_md)
                        heading_md = re.sub(r'\s+', ' ', heading_md).strip()
                    except Exception:
                        heading_md = ''
                if not heading_md:
                    heading_md = BeautifulSoup(inner_html, 'html.parser').get_text(' ', strip=True)
                    heading_md = re.sub(r'\s+', ' ', heading_md).strip()
                if heading_md:
                    return f"{prefix} {heading_md}"
                return ""

            # Handle figure blocks — emit the figcaption text as a bold heading,
            # then a clean ![](url) image, then the description text.
            if 'c-article-section__figure' in paragraph_html and 'c-article-section__figure-description' in paragraph_html:
                fig_soup = BeautifulSoup(paragraph_html, 'html.parser')
                figcaption = fig_soup.find('figcaption')
                caption_text = ''
                if figcaption:
                    caption_text = figcaption.get_text(' ', strip=True)
                    caption_text = re.sub(r'\s+', ' ', caption_text).strip()

                # Extract image URL from <picture><source srcset> or <img src>
                image_url = ''
                picture = fig_soup.find('picture')
                if picture:
                    source = picture.find('source')
                    if source and source.get('srcset', ''):
                        image_url = source['srcset'].split(',')[0].strip().split()[0]
                    if not image_url:
                        img = picture.find('img')
                        if img:
                            image_url = img.get('src', '')
                if image_url:
                    if image_url.startswith('//'):
                        image_url = 'https:' + image_url
                    elif not image_url.startswith('http') and self.actual_base_url:
                        image_url = self.actual_base_url + image_url

                # Convert description paragraph(s) to markdown
                desc_div = fig_soup.find('div', class_='c-article-section__figure-description')
                desc_md = ''
                if desc_div:
                    desc_parts = []
                    for p in desc_div.find_all('p'):
                        p_md = convert_html_to_markdown(str(p))
                        p_md = cleanup_markdown(p_md)
                        p_md = re.sub(r'\s+', ' ', p_md).strip()
                        if p_md:
                            desc_parts.append(p_md)
                    desc_md = "\n\n".join(desc_parts)

                parts = []
                if caption_text:
                    parts.append(f"**{caption_text}**")
                if image_url:
                    alt = caption_text or 'Figure'
                    parts.append(f"![{alt}]({image_url})")
                if desc_md:
                    parts.append(desc_md)
                return "\n\n".join(parts)

            # Handle inline table placeholders — extract caption and link
            if 'c-article-table' in paragraph_html:
                table_soup = BeautifulSoup(paragraph_html, 'html.parser')
                figcaption = table_soup.find('figcaption')
                caption = figcaption.get_text(' ', strip=True) if figcaption else ''
                caption = re.sub(r'\s+', ' ', caption).strip()
                table_link = table_soup.find('a', href=re.compile(r'/tables?/\d+'))
                link_href = table_link.get('href', '') if table_link else ''
                if link_href and not link_href.startswith('http'):
                    # Only append actual_base_url if it exists and is not None
                    if hasattr(self, 'actual_base_url') and self.actual_base_url:
                        link_href = self.actual_base_url + link_href
                lines = [f"\n**{caption}**"]
                if link_href:
                    lines.append(f"[View full table]({link_href})")
                return "\n".join(lines) + "\n"

            is_equation = 'c-article-equation' in paragraph_html
            # Preprocess MathJax markup (3/4 mjx-container, 2.x mathjax-tex
            # wrappers with <script type="math/tex"> source) so pandoc never
            # sees the SVG rendering — otherwise inline formulas come out as
            # base64 data: URIs.
            prepared_html, _math_formulas = prepare_mathjax_html_fragment(
                paragraph_html, "NATUREMATH"
            )
            md = convert_html_to_markdown(prepared_html)
            for _idx, _latex in enumerate(_math_formulas):
                md = md.replace(f"NATUREMATH{_idx:03d}MATHEND", _latex)
            md = cleanup_markdown(md)

            if is_equation:
                md = re.sub(r'^:::\s*\{#Equ\d+[^}]*\}\s*', '', md.strip())
                md = re.sub(r'\s*:::\s*$', '', md)
                md = re.sub(r'\$\\\\\((\d+)\\\\\)\$', r'(\1)', md)

            md = re.sub(r'\s+', ' ', md)
            return md.strip()
        except Exception as e:
            print(f"  ⚠️  Paragraph conversion error: {str(e)[:50]}")
            return ""

    def extract_abstract_from_html_content(self, html_content: str) -> str:
        """Extract and convert Nature abstract paragraphs from article HTML.

        Falls back to generic selectors for non-Nature publishers (IOP, Springer, etc.).
        """
        soup = BeautifulSoup(html_content, 'html.parser')

        abstract_section = soup.find('section', {'data-title': 'Abstract'})
        if not abstract_section:
            abstract_section = soup.find('div', {'class': 'c-article-section__content'})
        if not abstract_section:
            # Try shared fallback
            return extract_abstract_with_fallbacks(
                soup,
                paragraph_converter=lambda html: convert_html_fragment_to_markdown(html, "NATUREMATH"),
            ) or ""

        abstract_content = abstract_section.find('div', {'class': 'c-article-section__content'})
        if not abstract_content:
            print("  ⚠️  Abstract content not found")
            return ""

        abstract_paragraphs = abstract_content.find_all('p')
        if not abstract_paragraphs:
            print("  ⚠️  Abstract paragraphs not found")
            return ""

        converted_paragraphs = []
        for idx, abstract_p in enumerate(abstract_paragraphs, 1):
            md = self.convert_paragraph(str(abstract_p))
            if md:
                converted_paragraphs.append(md)
                print(f"  ✓ Abstract paragraph {idx}: {len(md)} chars")

        abstract_md = "\n\n".join(converted_paragraphs).strip()
        if abstract_md:
            print(f"  ✅ Abstract converted from HTML: {len(abstract_md)} chars")

        return abstract_md

    def extract_section_paragraphs_from_html_content(self, html_content: str, section_title: str) -> str:
        """Extract a Nature section's paragraphs and convert them to Markdown."""
        soup = BeautifulSoup(html_content, 'html.parser')

        section = soup.find('section', {'data-title': section_title})
        if not section:
            print(f"  ⚠️  {section_title} section not found")
            return ""

        content_div = section.find('div', {'class': 'c-article-section__content'})
        if not content_div:
            print(f"  ⚠️  {section_title} content not found")
            return ""

        paragraphs = content_div.find_all('p')
        if not paragraphs:
            print(f"  ⚠️  {section_title} paragraphs not found")
            return ""

        converted_paragraphs = []
        for paragraph in paragraphs:
            md = self.convert_paragraph(str(paragraph))
            if md:
                converted_paragraphs.append(md)

        result = "\n\n".join(converted_paragraphs).strip()
        if result:
            print(f"  ✅ {section_title} converted: {len(converted_paragraphs)} paragraphs, {len(result)} chars")

        return result

    def _convert_section_block_html_to_markdown(self, container_html: str) -> str:
        """Convert a section's inner HTML to Markdown in document order.

        Handles paragraphs, equations, sub-headings (h3-h6), figures, and
        tables. The enclosing h2 is emitted by the caller — this routine
        intentionally skips h2 so we don't double-emit the section title.
        """
        figure_matches = list(re.finditer(
            r'<div[^>]*class="[^"]*c-article-section__figure[^"]*"[^>]*>(.*?)</figure>\s*</div>',
            container_html,
            re.DOTALL,
        ))
        figure_spans = [(m.start(), m.end()) for m in figure_matches]

        def _inside_figure(pos: int) -> bool:
            return any(s <= pos < e for s, e in figure_spans)

        paragraph_matches = [
            m for m in re.finditer(r'<p\b[^>]*>(.*?)</p>', container_html, re.DOTALL)
            if not _inside_figure(m.start())
        ]
        equation_matches = list(re.finditer(
            r'<div[^>]*class="c-article-equation"[^>]*>(.*?)</div>\s*</div>',
            container_html,
            re.DOTALL,
        ))
        heading_matches = list(re.finditer(r'<h([3-6])[^>]*>(.*?)</h\1>', container_html, re.DOTALL))
        table_matches = list(re.finditer(
            r'<div[^>]*class="c-article-table"[^>]*>(.*?)</figure>\s*</div>',
            container_html,
            re.DOTALL,
        ))

        ordered_items = []
        for match in paragraph_matches:
            ordered_items.append((match.start(), match.group(0)))
        for match in equation_matches:
            ordered_items.append((match.start(), match.group(0)))
        for match in heading_matches:
            ordered_items.append((match.start(), match.group(0)))
        for match in table_matches:
            ordered_items.append((match.start(), match.group(0)))
        for match in figure_matches:
            ordered_items.append((match.start(), match.group(0)))
        ordered_items.sort(key=lambda item: item[0])

        md_parts = []
        for _, block_html in ordered_items:
            # Emit sub-headings at their natural level — convert_paragraph
            # downshifts h3→#### for the main-content path (where ## is
            # already used for "Main"), which double-shifts here because the
            # caller emits the enclosing h2 as ## already.
            h_match = re.match(r'<h([3-6])[^>]*>(.*?)</h\1>', block_html.strip(), re.DOTALL)
            if h_match:
                level = int(h_match.group(1))
                text = BeautifulSoup(h_match.group(2), 'html.parser').get_text(' ', strip=True)
                text = re.sub(r'\s+', ' ', text).strip()
                if text:
                    md_parts.append(f"{'#' * level} {text}")
                continue
            md = self.convert_paragraph(block_html)
            if md:
                md_parts.append(md)

        return "\n\n".join(md_parts).strip()

    def extract_post_main_sections_from_html_content(
        self, html_content: str, skip_titles=None
    ) -> List[tuple]:
        """Walk every <h2> outside the main-content div and convert each
        section to Markdown.

        Returns a list of (heading_text, markdown_body) tuples in document
        order. Use this to emit Acknowledgements / Data availability / Notes /
        Appendices / etc. generically rather than hard-coding section names —
        sections whose <section> tag has no data-title attribute (e.g. the
        Appendices block on Springer/Nature reference works) are still picked
        up because we anchor on the <h2> element itself.

        Pass titles you handle through a different extractor in `skip_titles`
        to avoid duplicate emission (e.g. References, Extended data, Supp Info).
        """
        skip_set = {t.strip().lower() for t in (skip_titles or [])}
        soup = BeautifulSoup(html_content, 'html.parser')

        results = []
        for h2 in soup.find_all('h2'):
            # Already emitted by convert_main_content_by_paragraph.
            if h2.find_parent('div', class_='main-content'):
                continue
            # Restrict to the article body — skip nav/sidebar/footer h2s.
            if not h2.find_parent('div', class_='c-article-body'):
                continue

            title = self.clean_text(h2.get_text(' ', strip=True))
            if not title or title.lower() in skip_set:
                continue

            # Section content is normally the next sibling div, but on some
            # sections (e.g. Appendices) it sits inside the same wrapper.
            content_div = h2.find_next_sibling('div', class_='c-article-section__content')
            if content_div is None:
                wrapper = (h2.find_parent('section')
                           or h2.find_parent('div', class_='c-article-section'))
                if wrapper is not None:
                    content_div = wrapper.find('div', class_='c-article-section__content')
            if content_div is None:
                continue

            section_md = self._convert_section_block_html_to_markdown(str(content_div))
            if section_md:
                results.append((title, section_md))

        if results:
            print(f"  ✅ Post-main h2 sections converted: {len(results)} "
                  f"({', '.join(title for title, _ in results)})")
        return results

    def extract_supplementary_items_from_html_content(self, html_content: str, section_title: str) -> str:
        """Extract Nature supplementary-style item lists from a named section (exact match)."""
        soup = BeautifulSoup(html_content, 'html.parser')

        section = soup.find('section', {'data-title': section_title})
        if not section:
            print(f"  ⚠️  {section_title} section not found")
            return ""

        return self._process_supplementary_items_from_section(section, section_title)

    def extract_supplementary_items_by_keywords(self, html_content: str, keywords: list) -> str:
        """Extract supplementary items from sections matching any of the keywords (case-insensitive).

        Args:
            html_content: HTML content to search
            keywords: List of keywords to match (e.g., ['supplementary', 'supporting', 'supplemental'])

        Returns:
            Concatenated markdown from all matching sections
        """
        soup = BeautifulSoup(html_content, 'html.parser')
        keywords_lower = [kw.lower() for kw in keywords]

        matching_sections = []
        for section in soup.find_all('section'):
            data_title = (section.get('data-title') or '').lower()
            if any(kw in data_title for kw in keywords_lower):
                matching_sections.append((section.get('data-title', 'Unknown'), section))

        if not matching_sections:
            return ""

        all_results = []
        for section_title, section in matching_sections:
            result = self._process_supplementary_items_from_section(section, section_title)
            if result:
                all_results.append(result)

        return "\n\n".join(all_results) if all_results else ""

    def _process_supplementary_items_from_section(self, section, section_title: str) -> str:
        """Helper to process supplementary items from a section element."""
        items = section.find_all('div', {'class': 'c-article-supplementary__item'})
        if not items:
            print(f"  ⚠️  {section_title} items not found")
            return ""

        md_parts = []
        for idx, item in enumerate(items, 1):
            title_link = item.find('a', {'class': 'print-link'})
            if not title_link:
                continue

            title_text = self.clean_text(title_link.get_text(" ", strip=True))
            href = title_link.get('href', '')
            if not title_text:
                continue

            md_parts.append(f"{idx}. [{title_text}]({href})")

            # Embed inline image if this item carries a data-supp-info-image
            # (used by extended-data figures). replace_remote_figure_placeholders()
            # later swaps the remote URL for the local downloaded filename.
            supp_img = title_link.get('data-supp-info-image', '')
            if supp_img:
                if supp_img.startswith('//'):
                    supp_img = 'https:' + supp_img
                elif not supp_img.startswith('http'):
                    supp_img = self.actual_base_url + supp_img
                md_parts.append(f"   ![{title_text}]({supp_img})")

            desc_div = item.find('div', {'class': 'c-article-supplementary__description'})
            if desc_div:
                desc_paragraphs = []
                for paragraph in desc_div.find_all('p'):
                    md = self.convert_paragraph(str(paragraph))
                    if md:
                        desc_paragraphs.append(md)
                if desc_paragraphs:
                    desc_md = "\n\n".join(desc_paragraphs)
                    desc_md = desc_md.replace("\n\n", "\n\n   ")
                    md_parts.append(f"   {desc_md}")

        result = "\n\n".join(md_parts).strip()
        if result:
            print(f"  ✅ {section_title} converted: {len(md_parts)} blocks, {len(result)} chars")

        return result

    def extract_extended_data_from_html_content(self, html_content: str) -> str:
        """Extract Nature extended data figures and tables.

        Searches for sections matching 'extended' keyword (case-insensitive).
        Falls back to exact match if keyword search fails.
        """
        result = self.extract_supplementary_items_by_keywords(html_content, ['extended'])
        if result:
            return result
        # Fallback to exact match for compatibility
        return self.extract_supplementary_items_from_html_content(
            html_content,
            'Extended data figures and tables',
        )

    def extract_supplementary_information_from_html_content(self, html_content: str) -> str:
        """Extract Nature supplementary information item links.

        Searches for sections matching 'supplementary', 'supporting', 'supplemental',
        or 'electronic' keywords (case-insensitive). Falls back to exact match if
        keyword search fails.
        """
        result = self.extract_supplementary_items_by_keywords(
            html_content,
            ['supplementary', 'supporting', 'supplemental', 'electronic']
        )
        if result:
            return result
        # Fallback to exact match for compatibility
        return self.extract_supplementary_items_from_html_content(
            html_content,
            'Supplementary information',
        )

    def convert_main_content_by_paragraph(self, html_content: str) -> str:
        """Convert Nature main-content to Markdown one paragraph at a time."""
        paragraphs = self.extract_paragraphs_from_html_content(html_content)
        converted_paragraphs = []

        for idx, paragraph_html in enumerate(paragraphs, 1):
            md = self.convert_paragraph(paragraph_html)
            if md:
                converted_paragraphs.append(md)
                if idx <= 3 or idx % 10 == 0:
                    print(f"  ✓ Paragraph {idx}: {len(md)} chars")

        final_markdown = "\n\n".join(converted_paragraphs)
        final_markdown = re.sub(r'\n\n\n+', '\n\n', final_markdown)

        if final_markdown:
            final_markdown = "## Main\n\n" + final_markdown

        print(f"  ✅ Converted main paragraphs: {len(converted_paragraphs)}")
        return final_markdown

    def convert_by_paragraph(self, html_file: str, output_file: str) -> dict:
        """Convert a Nature HTML file's main content by paragraph and save Markdown."""
        with open(html_file, 'r', encoding='utf-8') as f:
            html_content = f.read()

        final_markdown = self.convert_main_content_by_paragraph(html_content)

        with open(output_file, 'w', encoding='utf-8') as f:
            f.write(final_markdown)

        return {
            'output_file': output_file,
            'size': len(final_markdown),
            'lines': len(final_markdown.splitlines()),
            'paragraphs': max((len(final_markdown.split("\n\n")) - 1), 0),
        }

    async def get_figures(self, page, metadata: dict = None) -> Dict[str, dict]:
        """Extract figure URLs from HTML structure first, then fallback to JSON-LD metadata."""
        print("  🔍 Extracting figures...")

        figures = {}

        # Try HTML structure first (more reliable for Springer books/chapters)
        try:
            fulltext_html = await self.get_page_html(page)
            figures = self._extract_figures_from_html(fulltext_html)
            if figures:
                print(f"  ✅ Figures found from HTML structure: {len(figures)}")
                return figures
        except Exception as e:
            print(f"  ⚠️  Failed to extract figures from HTML: {e}")

        # Fallback: use JSON-LD mainEntity.image
        json_ld_images = (metadata or {}).get('image') or []
        for idx, image_url in enumerate(json_ld_images, 1):
            figures[f'fig_{idx}'] = {
                'caption': '',
                'url': image_url,
            }

        if figures:
            print(f"  ✅ Figures found from JSON-LD images: {len(figures)}")
        else:
            print("  ⚠️  No figures found")

        return figures

    @staticmethod
    def _to_full_resolution_url(url: str) -> str:
        """Rewrite a media.springernature.com URL to its full-resolution form.

        Example: lw685/springer-static/image/.../Fig1.png?as=webp
              → full/springer-static/image/.../Fig1.png
        """
        if not url or 'media.springernature.com' not in url:
            return url
        new_url = re.sub(
            r'(media\.springernature\.com)/[^/]+/(springer-static)/',
            r'\1/full/\2/',
            url,
        )
        new_url = re.sub(r'[?&]as=webp\b', '', new_url)
        new_url = re.sub(r'\?$', '', new_url)
        return new_url

    def _extract_figures_from_html(self, html_content: str) -> Dict[str, dict]:
        """Extract figures from HTML structure with class='c-article-section__figure-link'.

        Also collects extended-data figures from data-supp-info-image attributes
        in <section data-title="Extended data figures and tables">.

        Each figure dict carries:
          - 'url': preferred high-resolution URL (lw685 → full, ?as=webp stripped)
          - 'original_url': the URL as it appeared in the HTML (fallback)
          - 'caption': figure title
        """
        figures = {}
        soup = BeautifulSoup(html_content, 'html.parser')

        fig_idx = 1
        for figure_div in soup.find_all('div', class_='c-article-section__figure'):
            # Get caption
            caption_elem = figure_div.find('figcaption')
            caption = caption_elem.get_text(' ', strip=True) if caption_elem else f'Figure {fig_idx}'
            caption = re.sub(r'\s+', ' ', caption).strip()

            # Try to get image URL from picture/source or img tag.
            # Newer Nature pages put <picture> directly under .c-article-section__figure-item;
            # older pages wrap it in <a class="c-article-section__figure-link">.
            image_url = None
            search_root = figure_div.find('a', class_='c-article-section__figure-link') or figure_div

            picture = search_root.find('picture')
            if picture:
                source = picture.find('source')
                if source:
                    srcset = source.get('srcset', '')
                    if srcset:
                        urls = srcset.split(',')
                        if urls:
                            image_url = urls[0].strip().split()[0]

            if not image_url:
                img = search_root.find('img')
                if img:
                    image_url = img.get('src')

            # Ensure URL is absolute
            if image_url:
                if image_url.startswith('//'):
                    image_url = 'https:' + image_url
                elif not image_url.startswith('http'):
                    image_url = self.actual_base_url + image_url

                full_url = self._to_full_resolution_url(image_url)
                figures[f'fig_{fig_idx}'] = {
                    'caption': caption,
                    'url': full_url,
                    'original_url': image_url,
                }
                fig_idx += 1

        # Extended-data figures: <a data-supp-info-image="//.../FigN_ESM.jpg">
        for section in soup.find_all('section'):
            data_title = (section.get('data-title') or '').lower()
            if 'extended' not in data_title:
                continue
            for item in section.find_all('div', class_='c-article-supplementary__item'):
                title_link = item.find('a', class_='print-link')
                if not title_link:
                    continue
                img_url = title_link.get('data-supp-info-image', '')
                if not img_url:
                    continue
                if img_url.startswith('//'):
                    img_url = 'https:' + img_url
                elif not img_url.startswith('http'):
                    img_url = self.actual_base_url + img_url

                caption = title_link.get_text(' ', strip=True)
                caption = re.sub(r'\s+', ' ', caption).strip()

                # Key by FigN from URL so figure_filenames mapping is preserved
                m = re.search(r'[Ff]ig(?:ure)?[\s_]?(\d+)', img_url)
                key = f'fig_{m.group(1)}' if m else f'fig_{fig_idx}'
                full_url = self._to_full_resolution_url(img_url)
                figures[key] = {
                    'caption': caption,
                    'url': full_url,
                    'original_url': img_url,
                }
                fig_idx += 1

        return figures

    def replace_remote_figure_placeholders(self, markdown: str, metadata: dict,
                                           figure_filenames: dict = None) -> str:
        """Replace remote image URLs with local downloaded filenames.

        Handles both JSON-LD images and HTML-extracted images.
        """
        if not markdown:
            return markdown

        figure_filenames = figure_filenames or {}
        if not figure_filenames:
            return markdown

        def replace_match(match):
            alt_text = match.group(1)
            image_url = match.group(2)

            # Extract figure number from URL (e.g., Fig1, Fig2, Fig10)
            fig_match = re.search(r'[Ff]ig(?:ure)?[\s_]?(\d+)', image_url)

            # ❌ The download slot is an index over *every* image, box
            # illustrations (Figa/Figb…) included, so "Fig3 in the URL → slot 3"
            # put Figb under Fig. 3 and Fig2 under Fig. 5 (10.1038/s41578-019-0124-1).
            # The saved file keeps the URL's basename, so match on that first,
            # and never accept a slot whose file names a different figure.
            base = image_url.split('?', 1)[0].rsplit('/', 1)[-1]
            if base in figure_filenames.values():
                return f"![{alt_text}]({base})"
            if not fig_match:
                return match.group(0)
            fig_num = fig_match.group(1)
            local_filename = figure_filenames.get(fig_num) or figure_filenames.get(str(int(fig_num)))
            other = re.search(r'Fig([0-9A-Za-z]+)_', local_filename or '')
            if other and other.group(1) != fig_num:
                local_filename = None

            if local_filename:
                return f"![{alt_text}]({local_filename})"
            return match.group(0)

        # Replace both Springer and other remote image URLs
        markdown = re.sub(
            r'!\[([^\]]*)\]\(((?:https?:)?//[^/]*media\.springernature\.com[^)]*)\)',
            replace_match,
            markdown,
        )

        # Also handle other remote URLs that might have been inserted
        markdown = re.sub(
            r'!\[([^\]]*)\]\(((?:https?:)?//[^/]*(?:springer|nature|sciencedirect)[^)]*)\)',
            replace_match,
            markdown,
        )

        return markdown

    def convert_to_markdown(self, metadata: dict, fulltext_data = None,
                          add_figure_refs: bool = False,
                          figure_filenames: dict = None, **kwargs) -> str:
        """Convert extracted data to Markdown

        Args:
            metadata: Paper metadata dict
            fulltext_data: HTML content of article (for Nature) or JSON (future)
            add_figure_refs: If True, add figure references in markdown
            figure_filenames: Mapping of figure number to downloaded local filename

        Returns:
            Markdown formatted text
        """
        md_content = ""

        # ===== Title =====
        title = metadata.get('title') or "Academic Paper"
        md_content += f"# {title}\n\n"

        # ===== Authors =====
        if metadata.get('author_with_affiliations'):
            md_content += "## Authors\n\n"
            for item in metadata['author_with_affiliations']:
                author = item['author']
                affiliations = item['affiliations']
                md_content += f"- **{author}**\n"
                if item.get('email'):
                    md_content += f"  Email: {item['email']}\n"
                for aff in affiliations:
                    md_content += f"  {aff}\n"
                md_content += "\n"
            md_content += "\n"
        elif metadata.get('authors'):
            md_content += "## Authors\n\n"
            for author in metadata['authors'][:30]:  # Limit display to first 30
                md_content += f"- {author}\n"
            if len(metadata['authors']) > 30:
                md_content += f"- ... and {len(metadata['authors']) - 30} more authors\n"
            md_content += "\n"

        # ===== Publication Info =====
        md_content += "## Publication\n\n"
        if metadata.get('journal'):
            md_content += f"**Journal:** {metadata['journal']}\n\n"
        if metadata.get('year'):
            md_content += f"**Year:** {metadata['year']}\n\n"
        if metadata.get('volume'):
            md_content += f"**Volume:** {metadata['volume']}"
            if metadata.get('issue'):
                md_content += f", Issue {metadata['issue']}"
            md_content += "\n\n"
        if metadata.get('pages'):
            md_content += f"**Pages:** {metadata['pages']}\n\n"
        if metadata.get('doi'):
            md_content += f"**DOI:** {metadata['doi']}\n\n"
        md_content += "---\n\n"

        # ===== Abstract =====
        if metadata.get('abstract'):
            md_content += "## Abstract\n\n"
            md_content += f"{metadata['abstract']}\n\n"
            md_content += "---\n\n"

        # ===== Main Content =====
        if fulltext_data:
            # For Nature, extract_all() keeps the unified contract by returning
            # the page HTML as fulltext_data. Convert only main-content here.
            if isinstance(fulltext_data, str) and fulltext_data.strip().startswith('<'):
                article_md = self.convert_main_content_by_paragraph(fulltext_data)
                if article_md:
                    # Replace table placeholders with actual table markdown.
                    # Process in reverse order so string positions remain valid.
                    table_data = kwargs.get('table_data', {})
                    if table_data:
                        # Sort by position in article (descending → replace from bottom up)
                        indexed = []
                        for caption, tinfo in table_data.items():
                            placeholder = f'\n**{caption}**\n[View full table]'
                            pos = article_md.find(placeholder)
                            if pos >= 0:
                                indexed.append((pos, caption, tinfo))
                        indexed.sort(key=lambda x: x[0], reverse=True)

                        for pos, caption, tinfo in indexed:
                            placeholder = f'\n**{caption}**\n[View full table]'
                            end = article_md.find('\n', pos + len(placeholder))
                            if end < 0:
                                end = len(article_md)
                            replacement = f'\n**{caption}**\n\n{tinfo["markdown"]}\n'
                            article_md = article_md[:pos] + replacement + article_md[end + 1:]
                    if add_figure_refs:
                        article_md = self.replace_remote_figure_placeholders(
                            article_md,
                            metadata,
                            figure_filenames,
                        )
                    md_content += f"{article_md}\n\n"
                else:
                    md_content += "## Main\n\n[Article main content not found]\n"

                # Emit every h2 section that lives outside main-content
                # (Acknowledgements, Code availability, Data availability, Notes,
                # Appendices, etc.) generically — sections handled by dedicated
                # extractors below or rendered elsewhere are listed in skip set.
                _h2_skip = {
                    'Abstract',
                    'References',
                    'Extended data figures and tables',
                    'Supplementary Information',
                    'Supplementary information',
                }
                for sec_title, sec_md in self.extract_post_main_sections_from_html_content(
                    fulltext_data, skip_titles=_h2_skip
                ):
                    md_content += f"## {sec_title}\n\n{sec_md}\n\n"

                extended_data_md = self.extract_extended_data_from_html_content(fulltext_data)
                if extended_data_md:
                    if add_figure_refs:
                        extended_data_md = self.replace_remote_figure_placeholders(
                            extended_data_md,
                            metadata,
                            figure_filenames,
                        )
                    md_content += f"## Extended data figures and tables\n\n{extended_data_md}\n\n"

                supplementary_info_md = self.extract_supplementary_information_from_html_content(fulltext_data)
                if supplementary_info_md:
                    if add_figure_refs:
                        supplementary_info_md = self.replace_remote_figure_placeholders(
                            supplementary_info_md,
                            metadata,
                            figure_filenames,
                        )
                    md_content += f"## Supplementary information\n\n{supplementary_info_md}\n\n"
            else:
                md_content += "## Main\n\n[Article content available but could not be converted]\n"

        md_content += "\n---\n\n"

        # ===== References =====
        # Prefer Crossref references if available (unified BibTeX generation)
        crossref_refs = metadata.get('_crossref_references', [])
        if crossref_refs:
            md_content += "## References\n\n"
            for idx, ref in enumerate(crossref_refs, 1):
                # Get original reference text if available
                ref_key = ref.get('key', f'ref{idx}')
                unstructured = ref.get('unstructured', '')

                if unstructured:
                    md_content += f"[{idx}] {unstructured}\n\n"
                else:
                    # Generate readable text from Crossref data
                    ref_text = generate_reference_text_from_crossref(ref, index=idx)
                    md_content += ref_text + "\n\n"

        elif metadata.get('references'):
            md_content += "## References\n\n"
            refs_raw = metadata.get('_refs_raw', [])
            references = metadata['references']
            for idx, ref in enumerate(references):
                idx1 = idx + 1
                # Numbered text
                raw_text = None
                if refs_raw and idx < len(refs_raw):
                    try:
                        raw = refs_raw[idx]
                        parts = {}
                        for segment in raw.split(';'):
                            if '=' not in segment:
                                continue
                            k, v = segment.split('=', 1)
                            k = k.strip()
                            v = re.sub(r'\s+', ' ', v).strip()
                            if k and v:
                                parts[k] = v
                        if parts:
                            md_content += format_citation_as_text(parts, index=idx1) + "\n\n"
                        else:
                            raw_text = re.sub(r'\s+', ' ', unescape(raw or '')).strip()
                            md_content += f"[{idx1}] {raw_text}\n\n"
                    except Exception:
                        if not raw_text:
                            raw_text = ref
                        md_content += f"[{idx1}] {raw_text}\n\n"
                else:
                    md_content += f"[{idx1}] {ref}\n\n"

        return self._link_downloaded_supplements(
            md_content, kwargs.get('supplemental_descriptions') or {})

    @staticmethod
    def _link_downloaded_supplements(md: str, descriptions: dict) -> str:
        """Turn a supplement's caption line into a link to the local file.

        An embedded video has no file link on the page, so the section came
        out as the bare caption ("ESM 1 (WMV 21177 kb)") while the mp4 sat in
        supplemental/ unreferenced. Only local paths count (URL keys are the
        remote form), and only a caption standing alone on a line.
        """
        for saved, label in descriptions.items():
            if (not saved or not label or '://' in saved
                    or not saved.startswith('supplemental/') or f'({saved})' in md):
                continue
            md = re.sub(rf'^{re.escape(label)}$', lambda _: f'[{label}](<{saved}>)',
                        md, count=1, flags=re.M)
        return md


# ============================================================================
# Nature-Specific Extraction Functions
# ============================================================================

def extract_doi_from_nature_url(url: str) -> Optional[str]:
    """Extract DOI from Nature article URL

    Example: https://www.nature.com/articles/s41586-026-10400-2
    Returns: 10.1038/s41586-026-10400-2
    """
    match = re.search(r'articles/(s\d+\-[\d\-]+)', url)
    if match:
        article_id = match.group(1)
        return f"10.1038/{article_id}"
    return None


def parse_nature_meta_tags(meta_dict: dict) -> dict:
    """Parse Nature-specific meta tags into standard format"""
    return {
        'title': meta_dict.get('citation_title'),
        'doi': meta_dict.get('citation_doi', '').replace('doi:', ''),
        'journal': meta_dict.get('citation_journal_title'),
        'author': meta_dict.get('citation_author'),
        'author_institution': meta_dict.get('citation_author_institution'),
        'date': meta_dict.get('citation_online_date'),
        'abstract': None,
    }


def detect_nature_journal(url: str) -> Optional[str]:
    """Detect Nature journal type from URL

    Returns: 'nature', 'nature_physics', 'nature_materials', etc.
    """
    if 'nature.com/articles' in url:
        # Extract journal from article ID pattern or URL
        if 's41567' in url:
            return 'nature_physics'
        elif 's41563' in url:
            return 'nature_materials'
        elif 's41586' in url:
            return 'nature'
        else:
            return 'nature'  # default
    return None


def generate_bibtex_from_unstructured(unstructured: str, key: str = 'ref') -> str:
    """Generate a basic BibTeX entry from unstructured reference text.

    Attempts to extract author, year, and other info from plain text citation.
    """
    import re

    # Try to extract year (4 digits in parentheses or standalone)
    year_match = re.search(r'\((\d{4})\)|\b(\d{4})\b', unstructured)
    year = year_match.group(1) or year_match.group(2) if year_match else ''

    # Extract first author (text before comma or "et al")
    author_match = re.match(r'^([A-Z][a-z\s\.]+?)(?:,|et\sal\.)', unstructured)
    author = author_match.group(1).strip() if author_match else 'Unknown'

    # Use the unstructured text as the title/note
    # Clean up the reference text
    title = re.sub(r'\s+', ' ', unstructured).strip()
    if len(title) > 200:
        title = title[:200] + '...'

    # Try to extract DOI from unstructured text
    doi_match = re.search(r'(10\.\d{4,}/[^\s"\'\]]+)', unstructured)
    doi = doi_match.group(1).rstrip('.') if doi_match else ''

    # Generate basic BibTeX entry — only title, year, doi
    doi_field = f",\n  doi = {{{doi}}}" if doi else ""
    bibtex = f"@misc{{{key},\n  title = {{{title}}},\n  year = {{{year}}}{doi_field}\n}}"

    return bibtex

