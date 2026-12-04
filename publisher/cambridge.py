"""
Cambridge University Press handler.

Extracts metadata, body, figures, references, and supplemental materials
from Cambridge Core article pages (cambridge.org).
"""

import re
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString
from playwright.async_api import async_playwright

from html_to_md_converter import (
    cleanup_markdown,
    convert_html_to_markdown,
    mathml_to_latex_pandoc,
    remove_newlines_in_paragraph,
)
from core.utilities import env_seconds
from publisher.base import PublisherHandler
from publisher.wildcard import set_actual_base_url, init_extract_all_page, generate_reference_text_from_crossref, render_heading_md


class CambridgeHandler(PublisherHandler):


    """Handler for Cambridge University Press articles (cambridge.org)."""

    PUBLISHER = 'cambridge'

    def __init__(self, page=None, captured_data_dir=None, doi: str = None):
        super().__init__(page=page, captured_data_dir=captured_data_dir, doi=doi)

    # ------------------------------------------------------------------
    # Metadata extraction
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_metadata_from_html_meta(html_content: str) -> dict:
        """Extract Cambridge metadata from citation_* <meta> tags."""
        if not html_content:
            return {}

        soup = BeautifulSoup(html_content, 'html.parser')
        meta = {}
        authors = []
        author_orcids = {}

        for tag in soup.find_all('meta'):
            name = tag.get('name', '')
            content = tag.get('content', '')
            if not name or not content:
                continue

            if name == 'citation_author':
                authors.append(content.strip())
            elif name == 'citation_author_orcid':
                orcid = content.strip()
                orcid_id = orcid.rsplit('/', 1)[-1] if '/' in orcid else orcid
                author_orcids[len(authors) - 1 if authors else 0] = orcid_id
            elif name == 'citation_title':
                meta['title'] = CambridgeHandler._clean_html_entities(content)
            elif name == 'citation_doi':
                meta['doi'] = content.strip()
            elif name == 'citation_journal_title':
                meta['journal'] = content.strip()
            elif name == 'citation_volume':
                meta['volume'] = content.strip()
            elif name == 'citation_firstpage':
                meta['pages'] = content.strip()
            elif name == 'citation_publication_date':
                date_str = content.strip()
                meta['publication_date'] = date_str
                if date_str and '/' in date_str:
                    meta['year'] = date_str.split('/')[0]
            elif name == 'citation_pdf_url':
                meta['pdf_url'] = content.strip()
            elif name == 'citation_abstract':
                meta['abstract'] = content.strip()
            elif name == 'citation_keywords':
                meta['keywords'] = [k.strip() for k in content.split(';') if k.strip()]

        if authors:
            meta['authors'] = authors

        return meta

    @staticmethod
    def _clean_html_entities(text: str) -> str:
        """Replace HTML entities like &nbsp; with their plain equivalents."""
        if not text:
            return text
        return text.replace('\xa0', ' ').replace('&nbsp;', ' ').strip()

    @staticmethod
    def _extract_authors_from_html(html_content: str) -> list:
        """Extract author names and affiliations from DOM."""
        if not html_content:
            return []

        soup = BeautifulSoup(html_content, 'html.parser')
        author_entries = []

        for author_div in soup.find_all('div', class_='row', attrs={'data-test-author': True}):
            name_el = author_div.find('dt', class_='title')
            if not name_el:
                continue
            name = name_el.get_text(' ', strip=True)
            # Remove trailing * (corresponding author marker)
            name = name.rstrip('*').strip()

            affiliations = []
            for dd in author_div.find_all('dd'):
                # Skip any non-affiliation content
                content_title = dd.find('span', class_='content__title')
                if content_title and 'affiliation' in content_title.get_text('', '').lower():
                    for span in dd.find_all('span', recursive=True):
                        text = span.get_text(' ', strip=True)
                        if text and text != content_title.get_text(' ', strip=True):
                            affiliations.append(text)
                            break

            # Deduplicate while preserving order
            seen = set()
            unique_affs = []
            for aff in affiliations:
                if aff not in seen:
                    seen.add(aff)
                    unique_affs.append(aff)

            author_entries.append({
                'author': name,
                'affiliations': unique_affs,
            })

        return author_entries

    @staticmethod
    def _extract_corresponding_emails(html_content: str) -> list:
        """Extract corresponding author emails from DOM."""
        if not html_content:
            return []

        soup = BeautifulSoup(html_content, 'html.parser')
        emails = []

        corresp_div = soup.find('div', class_='corresp')
        if corresp_div:
            for a in corresp_div.find_all('a', href=True):
                href = a['href']
                if href.startswith('mailto:'):
                    emails.append(href.replace('mailto:', '').strip())

        return emails

    # ------------------------------------------------------------------
    # Math / HTML → Markdown helpers (reuse AIP pipeline)
    # ------------------------------------------------------------------

    @staticmethod
    def _strip_inline_math_delimiters(latex: str) -> str:
        latex = (latex or '').strip()
        if latex.startswith('$') and latex.endswith('$') and not latex.startswith('$$'):
            return latex[1:-1].strip()
        return latex

    @classmethod
    def _convert_mathml(cls, math_tag, display: bool = False) -> str:
        latex = mathml_to_latex_pandoc(str(math_tag))
        if not latex:
            return ''

        if display:
            latex_body = cls._strip_inline_math_delimiters(latex)
            return f"$$\n{latex_body}\n$$"
        return latex

    @classmethod
    def _prepare_html_fragment(cls, html_fragment: str) -> tuple[str, list[str]]:
        """Collapse MathJax markup to placeholders before pandoc conversion."""
        soup = BeautifulSoup(html_fragment, 'html.parser')
        formulas = []

        def stash_formula(latex: str) -> str:
            formulas.append(latex)
            return f"CAMBMATH{len(formulas) - 1:03d}MATHEND"

        for tag in soup(['script', 'style', 'noscript']):
            tag.decompose()

        # Collapse xref-bibr links to plain [number] brackets
        for a_tag in soup.select('a.xref-bibr'):
            sup_tag = a_tag.find('sup')
            ref_text = sup_tag.get_text(' ', strip=True) if sup_tag else a_tag.get_text(' ', strip=True)
            if ref_text:
                a_tag.replace_with(NavigableString(f"[{ref_text}]"))

        # Collapse xref-fig links to plain text
        for a_tag in soup.select('a.xref-fig, a.xref-table'):
            a_tag.replace_with(NavigableString(a_tag.get_text(' ', strip=True)))

        # Footnote refs (<a class="xref fn" href="#fnN">) → pandoc ``[^N]``
        # markers, stashed via the placeholder mechanism so pandoc doesn't
        # escape the special characters.  The visible Roman/Arabic label
        # inside the anchor is discarded; the link target number is what
        # pairs the ref with the definition.
        for a_tag in soup.find_all('a', href=re.compile(r'^#fn\d+$')):
            m_fn = re.match(r'^#fn(\d+)$', a_tag.get('href', ''))
            if not m_fn:
                continue
            formulas.append(f"[^{m_fn.group(1)}]")
            a_tag.replace_with(
                NavigableString(f"CAMBMATH{len(formulas) - 1:03d}MATHEND")
            )

        # Inline formulas rendered as MathJax CHTML with assistive MathML.
        # Cambridge has at least three flavours:
        #   1) <math>…</math>                        — MathML (e.g. 10.1155 hosted papers)
        #   2) <mjx-math data-latex="…">             — MathJax 3 CHTML output
        #   3) <span class="tex-math">$…$</span>     — raw TeX text inside an
        #                                              <span class="alternatives">
        #                                              that also has the
        #                                              <img mathjax-alternative>
        #                                              GIF placeholder (10.1017
        #                                              and many other CUP DOIs).
        # All three sit inside <span class="inline-formula">. Try each in turn;
        # whichever yields LaTeX wins, and the whole inline-formula span (image
        # and all) gets replaced with the LaTeX placeholder.
        for formula in soup.select('span.inline-formula'):
            latex = ''
            math_tag = formula.find('math')
            if math_tag:
                latex = cls._convert_mathml(math_tag)
            if not latex:
                mjx_math_el = formula.find('mjx-math')
                data_latex = mjx_math_el.get('data-latex', '') if mjx_math_el else ''
                if data_latex:
                    latex = f"${data_latex}$"
            if not latex:
                # Raw TeX inside <span class="tex-math"> — already wrapped in $…$
                tex_el = formula.find('span', class_='tex-math')
                if tex_el:
                    tex_text = tex_el.get_text(strip=True)
                    if tex_text:
                        # Already has $ delimiters; if missing, add them.
                        if not (tex_text.startswith('$') and tex_text.endswith('$')):
                            tex_text = f"${tex_text}$"
                        latex = tex_text
            if not latex:
                # Old CUP papers (10.1017/...) only ship the GIF rendering of
                # the formula with the LaTeX in the <img>'s alt attribute.
                img_el = formula.find('img', alt=True)
                if img_el:
                    alt_text = (img_el.get('alt') or '').strip()
                    if alt_text:
                        if not (alt_text.startswith('$') and alt_text.endswith('$')):
                            alt_text = f"${alt_text}$"
                        latex = alt_text
            if latex:
                formula.replace_with(NavigableString(f" {stash_formula(latex)} "))

        # Display equations: <div class="disp-formula" id="eqnN">
        #   <span class="label">(N)</span>
        #   <span class="alternatives">
        #     <img class="mathjax-alternative" src="data:image/gif;base64,...">
        #     <span class="mathjax-tex-wrapper">
        #       <span class="tex-math">$$\begin{align}…\end{align}$$</span>
        #     </span>
        #   </span>
        # </div>
        # Same three-flavour fallback as inline-formula, plus a label suffix.
        for formula in soup.select('div.disp-formula'):
            label_el = formula.find('span', class_='label')
            label = label_el.get_text(' ', strip=True) if label_el else ''

            latex = ''
            math_tag = formula.find('math')
            if math_tag:
                latex = cls._convert_mathml(math_tag, display=True)
            if not latex:
                mjx_math_el = formula.find('mjx-math')
                data_latex = mjx_math_el.get('data-latex', '') if mjx_math_el else ''
                if data_latex:
                    latex = f"$$\n{data_latex}\n$$"
            if not latex:
                tex_el = formula.find('span', class_='tex-math')
                if tex_el:
                    tex_text = tex_el.get_text(strip=True)
                    if tex_text:
                        # Some JPP articles wrap it in \[ … \] instead; left
                        # alone that became "$$ \[ … \] $$" (10.1017/S0022377820000811).
                        m = re.fullmatch(r'\\\[(.*)\\\]', tex_text, re.S)
                        if m:
                            tex_text = m.group(1).strip()
                        # Source is typically already wrapped in $$…$$
                        if not (tex_text.startswith('$$') and tex_text.endswith('$$')):
                            tex_text = f"$$\n{tex_text}\n$$"
                        latex = tex_text
            if not latex:
                # Old CUP papers (10.1017/...) only ship the GIF rendering of
                # the formula with the LaTeX in the <img>'s alt attribute.
                img_el = formula.find('img', alt=True)
                if img_el:
                    alt_text = (img_el.get('alt') or '').strip()
                    if alt_text:
                        if alt_text.startswith('$$') and alt_text.endswith('$$'):
                            latex = alt_text
                        else:
                            latex = f"$$\n{alt_text}\n$$"
            if latex:
                if label:
                    latex = f"{latex} {label}"
                # Use a block-level placeholder with surrounding blank lines so
                # the equation becomes its own paragraph in the markdown.
                formula.replace_with(NavigableString(f"\n\n{stash_formula(latex)}\n\n"))

        for container in soup.find_all('mjx-container'):
            math_tag = container.find('math')
            if math_tag:
                latex = cls._convert_mathml(math_tag) if math_tag else ''
            else:
                # Fallback: extract data-latex attribute (Cambridge CHTML mode has no <math> tag)
                mjx_math_el = container.find('mjx-math')
                data_latex = mjx_math_el.get('data-latex', '') if mjx_math_el else ''
                latex = f"${data_latex}$" if data_latex else ''
            if latex:
                container.replace_with(NavigableString(f" {stash_formula(latex)} "))

        return str(soup), formulas

    @classmethod
    def _convert_html_fragment_to_markdown(cls, html_fragment: str) -> str:
        prepared_html, formulas = cls._prepare_html_fragment(html_fragment)
        md = convert_html_to_markdown(prepared_html)
        for index, latex in enumerate(formulas):
            md = md.replace(f"CAMBMATH{index:03d}MATHEND", latex)
        md = cleanup_markdown(md)
        md = remove_newlines_in_paragraph(md, "", "p")
        md = re.sub(r'\s+', ' ', md).strip()
        return md

    # ------------------------------------------------------------------
    # Body text extraction
    # ------------------------------------------------------------------

    @classmethod
    def extract_article_text_from_html(cls, html_content: str):
        """Extract article body, returning (abstract_md, body_md)."""
        if not html_content:
            return '', ''

        soup = BeautifulSoup(html_content, 'html.parser')
        body_parts = []

        # Find the main body container
        body_div = soup.find('div', class_='body')
        if not body_div:
            return '', ''

        # Collect section-like blocks from both <div class="body"> (main body)
        # and <div class="back"> (back matter: Data Availability, Conflicts of
        # Interest, Acknowledgments, Appendices, Notes, Supplementary Materials).
        #
        # Direct children of <div class="back"> seen across Cambridge journals:
        #   <div class="sec other"             id="seN">  generic back section
        #   <div class="sec data-availability" id="seN">  Data Availability
        #   <div class="ack">                              Acknowledgments
        #                                                  (h2 + <p class="p">
        #                                                  directly, no sec)
        #   <div class="app-group" id="appgN">             wrapper around one
        #                                                  or more
        #                                                  <div class="app">
        #                                                  appendices
        #   <div class="notes supplementary-material">    Supplementary Material
        #
        # We treat each terminal section-like div as a section (so the per-section
        # loop emits its heading + paragraphs + display equations) and descend
        # into <div class="app-group"> to expose each <div class="app"> as its
        # own appendix section.
        # ❌ The body itself goes first: an editorial or short introduction has
        # no <div class="sec"> at all, just <p>s (and floats) directly under
        # div.body -- 10.1017/s0022377825000297 lost its whole text, the md
        # kept only the acknowledgement. The loop below reads direct children
        # only, so the nested secs are not seen twice; its heading is skipped
        # (a recursive find would return the first section's).
        section_nodes = [body_div] + list(
            body_div.find_all('div', class_=re.compile(r'^sec\b')))
        _BACK_SECTION_CLASSES = ('ack', 'app', 'notes', 'supplementary-material')
        back_div = soup.find('div', class_='back')

        def _add_back(node):
            # ❌ An appendix can hold its text in nested <div class="sec">s
            # (Appendix A of 10.1017/s0022377824000345: app1 > sec6a > h3 + p),
            # and the per-section loop reads direct children only -- the md got
            # the heading "Appendix A. Precession frequency" and nothing under
            # it. Nested secs are queued as their own sections, as in the body.
            section_nodes.append(node)
            section_nodes.extend(node.find_all('div', class_=re.compile(r'^sec\b')))

        if back_div:
            for child in back_div.children:
                if not hasattr(child, 'name') or child.name != 'div':
                    continue
                classes = child.get('class') or []
                # Descend into appendix-group wrapper
                if 'app-group' in classes:
                    for app in child.find_all('div', class_='app', recursive=False):
                        _add_back(app)
                    continue
                # Section if it's a sec wrapper or any known back-matter class
                if (any(re.match(r'^sec\b', c) for c in classes)
                        or any(c in classes for c in _BACK_SECTION_CLASSES)):
                    _add_back(child)
                    continue
                # Fallback: include any direct-child div with an h2/h3 heading
                if child.find(['h2', 'h3', 'h4', 'h5', 'h6'], recursive=False):
                    _add_back(child)

        for sec in section_nodes:
            sec_id = sec.get('id', '')

            # Skip abstract section (sec0)
            if sec_id == 'sec0' or 'abstract' in sec.get('class', []):
                continue

            # Section heading — route through the same fragment converter as
            # body paragraphs so <math> / MathJax / italics survive in
            # titles like "Effect of B on n_e τ".
            heading_tag = (None if sec is body_div
                           else sec.find(['h2', 'h3', 'h4', 'h5', 'h6']))
            if heading_tag:
                # h2 → ###, h3 → ####, h4 → #####, h5/h6 → ######
                level_map = {
                    'h2': '###', 'h3': '####', 'h4': '#####',
                    'h5': '######', 'h6': '######',
                }
                level = level_map.get(heading_tag.name, '####')
                heading_md = render_heading_md(
                    heading_tag, level, converter=cls._convert_html_fragment_to_markdown
                )
                if heading_md:
                    body_parts.extend([heading_md, ""])

            # Process child elements: paragraphs, figure sections
            for child in sec.children:
                if not hasattr(child, 'name') or child.name is None:
                    continue

                if child.name == 'p' and 'p' in child.get('class', []):
                    para_md = cls._convert_html_fragment_to_markdown(str(child))
                    if para_md:
                        body_parts.extend([para_md, ""])

                elif child.name in ('ol', 'ul'):
                    list_md = cls._convert_cambridge_list(child)
                    if list_md:
                        body_parts.extend([list_md, ""])

                elif child.name == 'div' and 'disp-formula' in (child.get('class') or []):
                    # Top-level display equation. _prepare_html_fragment will
                    # extract the TeX, append the (N) label, and stash it as
                    # a placeholder; pandoc passes the placeholder through.
                    eq_md = cls._convert_html_fragment_to_markdown(str(child))
                    if eq_md:
                        body_parts.extend([eq_md, ""])

                elif child.name == 'section':
                    # Table rendered as an image:
                    # <section><div class="table-wrap-ada" id="tabN">
                    #   <div class="caption">…<div class="figure-thumb"><img>
                    #   <div class="table-wrap-foot">Note: …
                    #
                    # ⚠️ Handled before the figure branch: such a section has a
                    # figure-thumb but no fig-ada, so the figure branch fell
                    # through to a data-img-name that is absent here and emitted
                    # nothing at all. Measured on 10.1017/hpl.2022.24: three
                    # tables, each with a caption and a Note, none of which
                    # reached the Markdown.
                    table_wrap = child.find(
                        'div', class_=lambda c: bool(c) and (
                            'table-wrap-ada' in c or 'table-wrap' in c))
                    if table_wrap is not None:
                        label, caption = cls._table_caption_parts(table_wrap)
                        head = ' '.join(
                            p for p in (f"**{label}**" if label else '',
                                        caption) if p).strip()
                        if head:
                            body_parts.extend([head, ""])
                        thumb = table_wrap.find(
                            'div', class_=['figure-thumb', 'table-thumb'])
                        img = (thumb.find('img', class_='aop-lazy-load-image')
                               if thumb else None)
                        img_url = cls._cambridge_img_url(img) if img else ''
                        if img_url:
                            alt = label or 'Table'
                            body_parts.extend([f"![{alt}]({img_url})", ""])
                        note = cls._table_note(table_wrap)
                        if note:
                            # The note defines the symbols used in the table --
                            # dropping it leaves the numbers unreadable.
                            body_parts.extend([note, ""])
                        continue

                    # Figure block: <section> containing fig-ada + figure-thumb
                    fig_ada = child.find('div', class_='fig-ada')
                    fig_thumb = child.find('div', class_='figure-thumb')

                    if fig_ada:
                        caption_div = fig_ada.find('div', class_='caption')
                        if caption_div:
                            label = caption_div.find('span', class_='label')
                            caption_p = caption_div.find('p', class_='p')

                            parts = []
                            if label:
                                label_text = label.get_text(' ', strip=True)
                                if label_text:
                                    parts.append(f"**{label_text}**")
                            if caption_p:
                                caption_md = cls._convert_html_fragment_to_markdown(str(caption_p))
                                if caption_md:
                                    parts.append(caption_md)
                            if parts:
                                body_parts.extend([" ".join(parts), ""])

                    if fig_thumb:
                        img = fig_thumb.find('img', class_='aop-lazy-load-image')
                        if img:
                            # ⚠️ data-img-name is absent on some articles
                            # (10.1017/S0022377826102499): the caption's own
                            # label names it then, in the "Figure N." form
                            # convert_to_markdown swaps for the local file.
                            img_name = img.get('data-img-name', '')
                            if not img_name and fig_ada:
                                lab = fig_ada.find('span', class_='label')
                                img_name = lab.get_text(' ', strip=True) if lab else ''
                            img_src = cls._cambridge_img_url(img)
                            if img_src and img_name:
                                body_parts.extend([f"![{img_name}]({img_src})", ""])

                elif (child.name == 'div'
                      and 'fig' in (child.get('class') or [])
                      and 'disp-formula' not in (child.get('class') or [])
                      and 'formula' not in (child.get('class') or [])):
                    # Old-style Cambridge inline figure (10.1017/S026303460...
                    # era): <div class="fig fig" id="figNNN"> containing
                    # <div class="figure-thumb"><img class="aop-lazy-load-image fig">
                    # and <div class="caption figcapt"><p>...</p></div>.
                    # The newer <section><fig-ada>... layout above misses these.
                    fig_id = child.get('id', '')
                    fig_num_str = ''
                    if fig_id.startswith('fig'):
                        num_raw = fig_id[len('fig'):].lstrip('0') or '0'
                        if num_raw.isdigit():
                            fig_num_str = num_raw
                    img_name = f"Figure {fig_num_str}." if fig_num_str else 'Figure'

                    caption_div = child.find('div', class_='caption')
                    if caption_div:
                        cap_p = caption_div.find('p')
                        label_el = caption_div.find('span', class_='label')
                        label_text = label_el.get_text(' ', strip=True) if label_el else ''
                        if not label_text and fig_num_str:
                            label_text = f"Figure {fig_num_str}."
                        parts = []
                        if label_text:
                            parts.append(f"**{label_text}**")
                        if cap_p:
                            # The <span class="label"> sits inside <p> — strip
                            # it so we don't duplicate the label text.
                            cap_copy = BeautifulSoup(str(cap_p), 'html.parser')
                            for ls in cap_copy.find_all('span', class_='label'):
                                ls.decompose()
                            caption_md = cls._convert_html_fragment_to_markdown(
                                str(cap_copy)
                            )
                            if caption_md:
                                parts.append(caption_md)
                        if parts:
                            body_parts.extend([" ".join(parts), ""])

                    fig_thumb = child.find('div', class_='figure-thumb')
                    if fig_thumb:
                        img = fig_thumb.find('img')
                        if img is not None:
                            img_url = cls._cambridge_img_url(img)
                            if img_url:
                                body_parts.extend([f"![{img_name}]({img_url})", ""])

                elif child.name == 'div' and 'disp-formula' in child.get('class', []):
                    latex_str = ''
                    mjx_container = child.find('mjx-container')
                    if mjx_container:
                        mjx_math_el = mjx_container.find('mjx-math')
                        if mjx_math_el:
                            latex_str = mjx_math_el.get('data-latex', '')
                    if latex_str:
                        label_el = child.find('span', class_='label')
                        label_text = label_el.get_text(' ', strip=True) if label_el else ''
                        if label_text:
                            formula_md = f"$$\n{latex_str}\\tag{{{label_text}}}\n$$"
                        else:
                            formula_md = f"$$\n{latex_str}\n$$"
                        body_parts.extend([formula_md, ""])
                    else:
                        math_tag = child.find('math')
                        if math_tag:
                            formula_md = cls._convert_mathml(math_tag, display=True)
                            if formula_md:
                                body_parts.extend([formula_md, ""])

        # Append footnote definitions so the [^N] markers in the body resolve.
        # Cambridge stores them in <div id="footnotes-list" class="circle-list">
        # which sits OUTSIDE <div class="body"> / <div class="back">, so the
        # section walker above never sees it.
        footnotes = cls._extract_cambridge_footnotes(soup)
        if footnotes:
            body_parts.append('')
            for n, text in footnotes:
                indented = text.replace('\n', '\n    ')
                body_parts.append(f"[^{n}]: {indented}")
                body_parts.append('')

        body_md = "\n".join(body_parts).strip()
        return '', body_md

    @classmethod
    def _extract_cambridge_footnotes(cls, soup) -> list:
        """Return ``[(n, markdown), ...]`` for footnotes in #footnotes-list.

        Cambridge structure (newer Vue layout):
            <div id="footnotes-list" class="circle-list">
              <h2>Footnotes</h2>
              <div id="fnN" class="circle-list__item" data-type="fulltextNote">
                <div class="circle-list__item__grouped">
                  <div class="circle-list__item__grouped__content">
                    <p class="p">
                      <span class="label"><sup>N</sup></span> ...text...
                    </p>
                  </div>
                </div>
              </div>
            </div>
        """
        results = []
        fn_root = soup.find('div', id='footnotes-list')
        if not fn_root:
            return results

        for fn_div in fn_root.find_all('div', id=re.compile(r'^fn\d+$')):
            m = re.match(r'^fn(\d+)$', fn_div.get('id', ''))
            if not m:
                continue
            n = m.group(1)

            content_div = fn_div.find(
                'div', class_='circle-list__item__grouped__content'
            ) or fn_div
            p_tag = content_div.find('p')
            if not p_tag:
                continue

            # Strip the leading <span class="label"><sup>N</sup></span> so we
            # don't duplicate the footnote number in the rendered text.
            cap_copy = BeautifulSoup(str(p_tag), 'html.parser').find('p')
            if cap_copy is not None:
                for ls in cap_copy.find_all('span', class_='label'):
                    ls.decompose()
                text_md = cls._convert_html_fragment_to_markdown(str(cap_copy))
            else:
                text_md = cls._convert_html_fragment_to_markdown(str(p_tag))

            if not text_md:
                continue
            results.append((n, text_md))

        return results

    # ------------------------------------------------------------------
    # Figure extraction
    # ------------------------------------------------------------------

    @staticmethod
    def _cambridge_img_url(img) -> str:
        """Resolve the real CDN URL for a Cambridge lazy-load <img>.

        Cambridge's lazy-load <img> has three URL-ish attributes:
          - src:                  data:image/gif placeholder
          - data-src:             often a TEMPLATE with empty URN segment,
                                  e.g. "https://static.cambridge.org/binary/version/id/?pub-status=live"
                                  — JS fills in the URN at runtime.
          - data-original-image:  the URN (no host, no querystring),
                                  e.g. "urn:cambridge.org:id:binary:…/foo_fig1g.gif"
          - data-optimised-image: optimized JPG URN (alternative)

        Preference order:
          1) data-src — but only if it actually contains a URN
          2) data-original-image + the standard static.cambridge.org template
          3) data-optimised-image + the standard template
          4) src as last resort
        """
        if img is None:
            return ''
        TEMPLATE = "https://static.cambridge.org/binary/version/id/{urn}?pub-status=live"

        data_src = (img.get('data-src') or '').strip()
        # A valid data-src has the URN between /id/ and ?pub-status — if that
        # segment is empty the JS-injected URN never made it into the DOM.
        if data_src and 'urn:' in data_src:
            return data_src

        for attr in ('data-original-image', 'data-optimised-image'):
            urn = (img.get(attr) or '').strip()
            if urn:
                if urn.startswith('http'):
                    return urn
                if urn.startswith('urn:'):
                    return TEMPLATE.format(urn=urn)

        src = (img.get('src') or '').strip()
        if src and not src.startswith('data:'):
            return src
        return ''

    @classmethod
    def _convert_cambridge_list(cls, list_tag, level: int = 0) -> str:
        """Convert Cambridge ``<ol>``/``<ul class="list ...">`` to markdown.

        Each ``<li class="list-item">`` typically contains a ``<p>`` whose
        first child is a ``<span class="label">(i)</span>`` carrying the
        custom marker.  We use that marker as the bullet (falling back to
        a plain ``-`` / ``N.``) and run the rest of the item through the
        existing fragment pipeline so inline-formula markup is preserved.
        Nested ``<ol>``/``<ul>`` recurse with an indent.
        """
        is_ordered = list_tag.name == 'ol'
        indent = '    ' * level
        lines = []
        counter = 0
        for li in list_tag.find_all('li', recursive=False):
            counter += 1

            nested_lists = [
                c for c in li.children
                if hasattr(c, 'name') and c.name in ('ol', 'ul')
            ]

            # Pull the explicit (i)/(ii) label from the first <p>, if any.
            marker = f"{counter}." if is_ordered else "-"
            li_copy = BeautifulSoup(str(li), 'html.parser').find('li')
            if li_copy is not None:
                label_el = li_copy.find('span', class_='label')
                if label_el:
                    label_text = label_el.get_text(' ', strip=True)
                    if label_text:
                        marker = label_text
                    label_el.decompose()
                # Drop nested lists from the copy; we render them separately.
                for nl in li_copy.find_all(['ol', 'ul'], recursive=False):
                    nl.decompose()

            inner_html = ''.join(str(c) for c in li_copy.children) if li_copy else ''
            inner_html = inner_html.strip()

            text_md = ''
            if inner_html:
                text_md = cls._convert_html_fragment_to_markdown(
                    f"<div>{inner_html}</div>"
                ).strip()

            if text_md:
                first_line, *rest = text_md.split('\n')
                lines.append(f"{indent}{marker} {first_line}")
                cont_indent = indent + '  '
                for rl in rest:
                    lines.append(f"{cont_indent}{rl}" if rl.strip() else '')
            else:
                lines.append(f"{indent}{marker}")

            for nl in nested_lists:
                nested_md = cls._convert_cambridge_list(nl, level=level + 1)
                if nested_md:
                    lines.append(nested_md)

        return '\n'.join(lines).strip()

    @staticmethod
    def _table_caption_parts(wrap) -> tuple:
        """``(label, caption)`` for a table-image wrapper.

        The label is what the body uses as alt text ("Table 1."), so it has to
        come out the same in both passes.
        """
        cap = wrap.find('div', class_='caption')
        if cap is None:
            return '', ''
        label_el = cap.find('span', class_='label')
        label = label_el.get_text(' ', strip=True) if label_el is not None else ''
        text = ''
        cap_p = cap.find('p')
        if cap_p is not None:
            text = cap_p.get_text(' ', strip=True)
        if not label:
            # No <span class="label">: the caption itself starts with
            # "Table N ...", so take that prefix.
            match = re.match(r'(Table\s*\d+\.?)\s*(.*)', text)
            if match:
                label, text = match.group(1), match.group(2)
        if label and not label.endswith('.'):
            label += '.'
        return label, text

    @staticmethod
    def _table_note(wrap) -> str:
        """The ``Note:`` line printed under a table image, or ''."""
        foot = wrap.find('div', class_='table-wrap-foot')
        if foot is None:
            return ''
        return foot.get_text(' ', strip=True)

    @classmethod
    def extract_figures_from_html(cls, html_content: str) -> dict:
        """Extract figure and table-image URLs and captions from HTML."""
        if not html_content:
            return {}

        soup = BeautifulSoup(html_content, 'html.parser')
        figures = {}
        seen_ids = set()

        for fig_ada in soup.find_all('div', class_='fig-ada'):
            fig_id = fig_ada.get('id', '')
            if not fig_id or fig_id in seen_ids:
                continue
            seen_ids.add(fig_id)

            # Extract figure number from id like "fig1"
            fig_num = fig_id.replace('fig', '')
            key = f"fig_{fig_num}"

            # Find the image in the sibling or parent section
            section = fig_ada.find_parent('section')
            img = None
            if section:
                fig_thumb = section.find('div', class_='figure-thumb')
                if fig_thumb:
                    img = fig_thumb.find('img', class_='aop-lazy-load-image')
            if not img:
                continue

            img_url = cls._cambridge_img_url(img)
            if not img_url:
                continue

            # Build caption
            caption_div = fig_ada.find('div', class_='caption')
            caption = ''
            if caption_div:
                label = caption_div.find('span', class_='label')
                cap_p = caption_div.find('p', class_='p')
                parts = []
                if label:
                    parts.append(label.get_text(' ', strip=True))
                if cap_p:
                    parts.append(cap_p.get_text(' ', strip=True))
                caption = ' '.join(parts).strip()

            figures[key] = {
                'url': img_url.strip(),
                'caption': caption,
            }

        # Old-style Cambridge inline figures: <div class="fig fig" id="figNNN">
        # containing <div class="figure-thumb"><img class="aop-lazy-load-image fig">
        # — the newer <section>/<fig-ada> layout above misses these.
        for fig_div in soup.find_all('div', class_='fig'):
            classes = fig_div.get('class') or []
            # Skip display equations (class="fig formula") and any disp-formula.
            if 'formula' in classes or 'disp-formula' in classes:
                continue
            fig_id = fig_div.get('id', '')
            if not fig_id or fig_id in seen_ids:
                continue
            if not fig_id.startswith('fig'):
                continue
            seen_ids.add(fig_id)

            num_raw = fig_id[len('fig'):].lstrip('0') or '0'
            fig_num = num_raw if num_raw.isdigit() else fig_id.replace('fig', '')
            key = f"fig_{fig_num}"

            fig_thumb = fig_div.find('div', class_='figure-thumb')
            if not fig_thumb:
                continue
            img = fig_thumb.find('img')
            if img is None:
                continue
            img_url = cls._cambridge_img_url(img)
            if not img_url:
                continue

            caption = ''
            caption_div = fig_div.find('div', class_='caption')
            if caption_div:
                label = caption_div.find('span', class_='label')
                cap_p = caption_div.find('p')
                parts = []
                if label:
                    label_text = label.get_text(' ', strip=True)
                    if label_text:
                        parts.append(label_text)
                if cap_p:
                    cap_copy = BeautifulSoup(str(cap_p), 'html.parser')
                    for ls in cap_copy.find_all('span', class_='label'):
                        ls.decompose()
                    parts.append(cap_copy.get_text(' ', strip=True))
                caption = ' '.join(p for p in parts if p).strip()

            figures[key] = {
                'url': img_url.strip(),
                'caption': caption,
            }

        # Tables rendered as images, the <div class="table-wrap-ada" id="tabN">
        # layout. ⚠️ This is a separate pass from the data-img-name one below
        # because that attribute is simply absent on some articles: measured on
        # 10.1017/hpl.2022.24, every <img> has data-img-name=None, so all three
        # tables were skipped -- no table in the Markdown and no image
        # downloaded, even though the page shows "Table 1 Design structures of
        # the coatings." and its note. The container is what identifies them.
        #
        # ⚠️ Numbering continues after the figures rather than using the id
        # (tab1 → 1): the workflow keys downloaded files by the trailing digits
        # of the key, so tab_1 and fig_1 would fight over the same slot.
        tab_num = len(figures)
        for wrap in soup.select('div.table-wrap-ada, div.table-wrap'):
            # ⚠️ 'table-thumb' as well: 10.1017/S0022377826102499 wraps the
            # table image in it, and only 'figure-thumb' was looked for -- the
            # table was neither downloaded nor shown.
            thumb = wrap.find('div', class_=['figure-thumb', 'table-thumb'])
            img = thumb.find('img', class_='aop-lazy-load-image') if thumb else None
            if img is None:
                continue
            img_url = cls._cambridge_img_url(img)
            if not img_url or img_url in {v['url'] for v in figures.values()}:
                continue
            label, caption = cls._table_caption_parts(wrap)
            tab_num += 1
            figures[f"tab_{tab_num}"] = {
                'url': img_url.strip(),
                'caption': ' '.join(p for p in (label, caption) if p).strip(),
                # What the body walk writes as the alt text, so
                # convert_to_markdown can swap the URL for the local file.
                'img_name': label or f"Table {tab_num}.",
            }

        for thumb in soup.find_all('div', class_='figure-thumb'):
            img = thumb.find('img', class_='aop-lazy-load-image')
            if not img:
                continue
            img_name = img.get('data-img-name', '')
            if not img_name.startswith('Table'):
                continue
            img_url = cls._cambridge_img_url(img)
            if not img_url:
                continue
            if img_url in {v['url'] for v in figures.values()}:
                continue  # already captured
            tab_num += 1
            key = f"tab_{tab_num}"
            figures[key] = {
                'url': img_url.strip(),
                'caption': img_name,
                'img_name': img_name,
            }

        return figures

    # ------------------------------------------------------------------
    # Reference extraction
    # ------------------------------------------------------------------

    @classmethod
    def extract_references_from_html(cls, html_content: str) -> list:
        """Extract references from the references-list section."""
        if not html_content:
            return []

        soup = BeautifulSoup(html_content, 'html.parser')
        references = []

        refs_div = soup.find('div', id='references-list')
        if not refs_div:
            return []

        for ref_content in refs_div.find_all('div', id=re.compile(r'^reference-\d+-content')):
            ref_num_match = re.search(r'reference-(\d+)-content', ref_content.get('id', ''))
            ref_num = ref_num_match.group(1) if ref_num_match else ''

            # Get all text, preserving DOI links
            for a in ref_content.find_all('a', href=True):
                href = a['href']
                if 'doi.org' in href:
                    a.replace_with(NavigableString(f" [{href}] "))

            text = ref_content.get_text(' ', strip=True)
            text = re.sub(r'\s+', ' ', text).strip()
            if text:
                references.append(f"[{ref_num}] {text}")

        return references

    # ------------------------------------------------------------------
    # Supplemental material extraction
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_supplemental_links_from_html(html_content: str) -> list:
        """Extract supplemental material download links.

        Primary source: #supplementary-materials-tab (Vue-rendered
        materials table with direct file download URLs).  Falls back to
        .notes.supplementary-material in the article body.
        """
        if not html_content:
            return []

        soup = BeautifulSoup(html_content, 'html.parser')

        links = []

        # Primary: the tabbed supplementary-materials pane with real download URLs
        materials_tab = soup.find('div', id='supplementary-materials-tab')
        if materials_tab:
            for a_tag in materials_tab.find_all('a', href=True):
                href = a_tag['href'].strip()
                if href and 'static.cambridge.org' in href:
                    links.append(href)

        # Fallback: inline .notes.supplementary-material (usually just DOI links,
        # only used when the materials table is absent)
        if not links:
            supp_div = soup.find('div', class_='supplementary-material')
            if supp_div:
                for a_tag in supp_div.find_all('a', href=True):
                    href = a_tag['href'].strip()
                    if href and not href.startswith('#'):
                        links.append(href)

        return links

    @staticmethod
    def _extract_supplemental_descriptions(html_content: str) -> dict:
        """Extract supplemental material file names, descriptions and sizes."""
        if not html_content:
            return {}

        soup = BeautifulSoup(html_content, 'html.parser')
        descriptions = {}

        materials_tab = soup.find('div', id='supplementary-materials-tab')
        if materials_tab:
            for item in materials_tab.find_all('div', class_='materials-table__item'):
                # Get title, description and download link from the first row
                row = item.find('div', class_='materials-table__row')
                if not row:
                    continue

                main_elem = row.find('div', class_='materials-table__row__main-elem')
                title_el = main_elem.find('h3', class_='materials-table__row__title') if main_elem else None
                desc_el = main_elem.find('div', class_='materials-table__row__description') if main_elem else None

                download_a = row.find('a', href=True, attrs={'download': True})
                if not download_a:
                    continue

                url = download_a['href'].strip()
                title = title_el.get_text(' ', strip=True) if title_el else ''
                desc = desc_el.get_text(' ', strip=True) if desc_el else ''

                # File size is in a separate row within the same item
                size_info = ''
                for size_row in item.find_all('div', class_='materials-table__row'):
                    size_el = size_row.find('div', class_='materials-table__row__size-type')
                    if size_el:
                        size_info = size_el.get_text(' ', strip=True)
                        size_info = re.sub(r'\s+', ' ', size_info).strip()
                        break

                descriptions[url] = {
                    'title': title,
                    'description': desc,
                    'file_info': size_info,
                }

        if not descriptions:
            supp_div = soup.find('div', class_='supplementary-material')
            if supp_div:
                for p in supp_div.find_all('p', class_='p'):
                    text = p.get_text(' ', strip=True)
                    text = re.sub(r'\s+', ' ', text).strip()
                    if text:
                        key = text[:80]
                        descriptions[key] = {'title': '', 'description': text, 'file_info': ''}

        return descriptions

    # ------------------------------------------------------------------
    # Publisher contract methods
    # ------------------------------------------------------------------

    async def extract_metadata(self, page) -> dict:
        """Return metadata from HTML meta tags and DOM."""
        # The captured server response, not the rendered DOM: Cambridge is
        # in RAW_HTML_PUBLISHERS and everything read here is server rendered.
        html_content = await self.get_page_html(page)

        meta = self._extract_metadata_from_html_meta(html_content)
        author_entries = self._extract_authors_from_html(html_content)
        emails = self._extract_corresponding_emails(html_content)

        # The rendered abstract first, the meta second. ⚠️ citation_abstract is
        # plain text, so a formula in it is lost (the 1971 JPP corrigendum
        # kept "Equation (72) should be as follows:" and dropped the equation
        # image); on old items with no abstract at all it is not even text but
        # the URL of the first-page preview image, which the md then printed
        # as the abstract (772 of 858 archived JPP items). Same priority MDPI
        # had reversed.
        abstract = self.extract_main_abstract_from_html(html_content)
        meta_abstract = (meta.get('abstract') or '').strip()
        if not abstract and meta_abstract and not self._is_bare_url(meta_abstract):
            abstract = meta_abstract
        if not abstract and html_content:
            try:
                abstract_md, _ = self.extract_article_text_from_html(html_content)
                abstract = abstract_md
            except Exception:
                pass

        return {
            'title': meta.get('title') or 'Cambridge Article',
            'authors': meta.get('authors', []),
            'author_with_affiliations': author_entries,
            'corresponding_author_emails': emails,
            'abstract': abstract,
            'journal': meta.get('journal') or 'Cambridge University Press',
            'publication_date': meta.get('publication_date'),
            'doi': meta.get('doi') or self.doi,
            'volume': meta.get('volume'),
            'issue': meta.get('issue'),
            'pages': meta.get('pages'),
            'year': meta.get('year'),
            'references': [],
            '_pdf_url': meta.get('pdf_url'),
            '_keywords': meta.get('keywords', []),
        }

    async def get_fulltext_url(self, page) -> str:
        if page is not None:
            try:
                return page.url
            except Exception:
                pass
        return f"https://doi.org/{self.doi}" if self.doi else None

    async def get_pdf_url(self, doi: str) -> str:
        return None

    async def get_supplemental_url(self, doi: str) -> str:
        return None

    async def extract_references(self, html: str) -> list:
        return []

    async def get_figures(self, json_data: dict) -> dict:
        return {}

    #: A full Cambridge article page carries exactly one ``<div class="body">``.
    #: The shell described in _refetch_if_shell has none.
    _BODY_MARKER_RE = re.compile(r'<div[^>]+class="[^"]*\bbody\b[^"]*"', re.I)

    @classmethod
    def _looks_like_full_article(cls, html: str) -> bool:
        return bool(html) and bool(cls._BODY_MARKER_RE.search(html))

    def _save_capture_html(self, html: str, name: str) -> None:
        """Land one of the retry ladder's documents beside the other captures.

        Both are worth keeping whatever the outcome. The shell is the only
        artefact that can answer *why* it was served -- its response headers
        are gone by the time we notice -- and it would otherwise be
        overwritten by the good response. The Français document is what the
        click rung actually received, which is the evidence for whether that
        rung did anything on a machine where the shell is deterministic.
        """
        if not html or not self.captured_data_dir:
            return
        try:
            out = Path(self.captured_data_dir) / name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(html, encoding='utf-8')
            print(f"  ✓ {name} 已保存 ({out.stat().st_size:,} bytes)")
        except Exception as exc:
            print(f"  ⚠️  {name} 保存失败: {str(exc)[:80]}")

    async def _capture_one_document(self, page, action, label: str) -> str:
        """Run *action* with a document listener attached; return the biggest body."""
        docs: list = []

        async def _capture(response):
            try:
                if (response.request.resource_type == 'document'
                        and response.ok
                        and 'text/html' in response.headers.get('content-type', '')):
                    docs.append(await response.text())
            except Exception:
                pass

        page.on('response', _capture)
        try:
            await action()
        except Exception as exc:
            print(f"  ⚠️  {label}失败: {type(exc).__name__}: {str(exc)[:80]}")
        finally:
            try:
                page.remove_listener('response', _capture)
            except Exception:
                pass
        return max(docs, key=len) if docs else ''

    async def _click_language_switch(self, page) -> bool:
        """Click Cambridge's Français toggle. False when it is not on the page."""
        try:
            el = await page.query_selector('span[lang="fr"], li[aria-label="Français"] span')
        except Exception:
            el = None
        if el is None:
            return False
        # ⚠️ Wait for the navigation the click starts, not just for the network
        # to go quiet. Measured: with only a wait_for_load_state('networkidle')
        # the helper returned before the new document arrived and captured
        # nothing at all (0 bytes), while the same click observed with a fixed
        # settle produced 2,259,529 bytes. networkidle can be satisfied by the
        # page as it stands, because the click navigates asynchronously.
        timeout_ms = int(env_seconds('DP_PAGE_LOAD_TIMEOUT', 60) * 1000)
        try:
            async with page.expect_navigation(wait_until='domcontentloaded',
                                              timeout=timeout_ms):
                await el.click()
        except Exception:
            # Not every build navigates on this click; the listener may still
            # have caught a document, so do not treat it as a failure.
            pass
        try:
            await page.wait_for_load_state('networkidle', timeout=timeout_ms)
        except Exception:
            pass
        # The document response can land a moment after the load state
        # settles; this is the window that measured as the difference between
        # capturing 0 bytes and capturing the article.
        try:
            await page.wait_for_timeout(3000)
        except Exception:
            pass
        return True

    async def _ensure_raw_article_html(self, page, raw_html: str) -> str:
        r"""Return a *raw server response* carrying the article, if one can be had.

        Two failures used to be handled differently although they cost the
        same thing. A body-less shell triggered the retry ladder, but a
        *missing* raw capture silently fell through to ``page.content()`` --
        and the rendered DOM always has ``<div class="body">``, so the ladder
        never fired for it either. That fallback is where MathJax has already
        turned every \(...\) into SVG whose only text is the speech string.

        Both take the same route: ask again (reload with max-age=0, then the
        Français click) and keep the raw document that comes back. There is no
        rendered-DOM fallback: an md built from the post-JS copy looks
        complete while MathJax has replaced its formulas, and a silent
        downgrade is the one outcome worth ruling out.

        Winning HTML is pinned back on ``_raw_server_html`` so page_raw.html
        records what the extraction actually used.
        """
        if self._looks_like_full_article(raw_html):
            return raw_html

        if raw_html:
            print(f"  ⚠️  Cambridge 原始响应里没有正文容器（{len(raw_html):,} 字符）"
                  f" —— 重新请求")
            self._save_capture_html(raw_html, 'page_shell.html')
        else:
            print("  ⚠️  Cambridge 未捕获到原始响应 —— 重新请求以取得原始响应")

        better = await self._refetch_for_raw(page)
        if better:
            self._raw_server_html = better
            return better

        print("  ⚠️  仍未取到原始响应 —— 保留空正文以便溯源，"
              "不从渲染后 DOM 重建")
        return ''

    async def _refetch_for_raw(self, page, tries: int = 2) -> str:
        """Ask Cambridge again and return a raw document that has the body.

        ⚠️ Cambridge answers the *same* URL with two different documents.
        Measured on 10.1017/hpl.2019.36, same code, same profile, minutes
        apart: 813,314 bytes with no ``<div class="body">`` (0 figures, 913
        markdown lines) and 2,259,335 bytes with it (43 figures, 1,683 lines).
        Nothing in the request differs -- not the URL, not the method, not a
        single header; a diff shows only referer, cache-control and the
        session cookies.

        A user sees it deterministically on Windows: the English view has no
        body, clicking *Français* shows it, switching back hides it again.
        Four Accept-Language values (en/fr/zh/none) all return the full
        document from here, so the language is not the variable -- what the
        switch does is issue a *second* GET, and that request carries
        ``cache-control: max-age=0``.

        📌 That header is the whole point, and it is why the rungs are in this
        order. Measured on the live site:

            goto(same url)    no cache-control     ← may be served from cache
            reload()          cache-control: max-age=0
            click Français    cache-control: max-age=0

        ``reload()`` reproduces the click's cache semantics exactly without
        depending on that button existing, so it goes first. The click stays
        as the second rung because it is the one a user has actually watched
        work on an affected machine, and because it is a real user gesture
        rather than a programmatic navigation.

        Returns the good HTML, or '' when every attempt was still a shell.
        """
        async def _reload():
            await page.reload(wait_until='domcontentloaded',
                              timeout=int(env_seconds('DP_PAGE_LOAD_TIMEOUT', 60) * 1000))
            try:
                await page.wait_for_load_state('networkidle',
                                               timeout=int(env_seconds('DP_PAGE_LOAD_TIMEOUT', 60) * 1000))
            except Exception:
                pass

        for attempt in range(1, tries + 1):
            best = await self._capture_one_document(page, _reload, f"第 {attempt} 次重新加载")
            if self._looks_like_full_article(best):
                print(f"  ✓ 第 {attempt} 次重新加载拿到正文（{len(best):,} 字符）")
                return best
            print(f"  ⚠️  第 {attempt} 次重新加载仍无正文（{len(best):,} 字符）")

        clicked = [False]

        async def _click():
            clicked[0] = await self._click_language_switch(page)

        best = await self._capture_one_document(page, _click, "点击语言切换")
        if not clicked[0]:
            print("  ⚠️  页面上没有语言切换按钮")
            return ''
        # Land it whether or not it turned out to carry the body: this is the
        # rung the user watched work, and its document is the evidence for
        # what it returned. The header says lang="fr" but the article text is
        # the English original -- Cambridge translates the chrome, not the
        # paper -- so this file is comparable to page_raw.html directly.
        self._save_capture_html(best, 'page_fr.html')
        if self._looks_like_full_article(best):
            print(f"  ✓ 点击语言切换后拿到正文（{len(best):,} 字符）")
            return best
        print(f"  ⚠️  点击语言切换后仍无正文（{len(best):,} 字符）")
        return ''

    async def extract_all(self, page=None, doi: str = None, captured: dict = None) -> dict:
        """Run the Cambridge handler through the unified publisher contract."""
        # Initialize page and managed resources using shared function
        page, managed_playwright, managed_browser, managed_context = await init_extract_all_page(
            self, page, doi, 'CambridgeHandler'
        )
        doi = self.doi  # resolve doi from handler after init (may have been None)

        # Get the actual page URL for correct base_url resolution
        set_actual_base_url(self, page)

        try:
            metadata = await self.extract_metadata(page)
            metadata['doi'] = doi

            pdf_url = metadata.pop('_pdf_url', None)
            keywords = metadata.pop('_keywords', [])

            # Prefer the raw server HTML (captured pre-JS by the navigation
            # helpers in wildcard.init_extract_all_page or by the headed /
            # headless response listener in complete_paper_extraction.py).
            # When MathJax runs in the browser it rewrites \(...\) and \[...\]
            # into SVG, which destroys the LaTeX. The raw response still has
            # the original TeX delimiters.
            raw_html = getattr(self, '_raw_server_html', None) or ''
            # ⚠️ No rendered-DOM fallback. If the retry ladder cannot produce
            # a raw response, the body stays empty and says so: an md built
            # from the post-JS DOM looks complete while its formulas have been
            # replaced by MathJax, and a missing body is the failure that can
            # be traced later.
            fulltext_html = await self._ensure_raw_article_html(page, raw_html)

            if fulltext_html and not metadata.get('abstract'):
                metadata['abstract'] = self.extract_main_abstract_from_html(fulltext_html)
            if fulltext_html:
                metadata['references'] = self.extract_references_from_html(fulltext_html)

            figure_urls = {}
            supp_urls = []
            supp_descriptions = {}
            if fulltext_html:
                figure_urls = self.extract_figures_from_html(fulltext_html)
                supp_urls = self._extract_supplemental_links_from_html(fulltext_html)
                supp_descriptions = self._extract_supplemental_descriptions(fulltext_html)

            return {
                'metadata': metadata,
                'links': {
                    'pdf_url': pdf_url,
                    'figure_urls': figure_urls,
                    'supplemental_urls': supp_urls,
                    'supplemental_descriptions': supp_descriptions,
                },
                # Save the rendered DOM as fulltext_data → page.html so the
                # capture directory keeps both views (page_raw.html is the
                # raw response, written separately by the orchestrator).
                'fulltext_data': fulltext_html,
                'journal_name': 'cambridge',
            }
        finally:
            if managed_context is not None:
                try:
                    await managed_context.close()
                except Exception:
                    pass
            if managed_browser is not None:
                try:
                    await managed_browser.close()
                except Exception:
                    pass
            if managed_playwright is not None:
                try:
                    await managed_playwright.stop()
                except Exception:
                    pass
            if managed_context is not None:
                self.page = None

    @staticmethod
    def _is_bare_url(text: str) -> bool:
        return bool(re.fullmatch(r'(?:https?:)?//\S+', text.strip()))

    #: Old items (book reviews, covers, indexes, pre-1990s articles) have no
    #: HTML text at all: the page shows a scan of the first page, and the
    #: text exists only in the PDF.
    FIRST_PAGE_ONLY_MARK = '/resource/name/firstPage-'

    @classmethod
    def extract_main_abstract_from_html(cls, html_content: str) -> str:
        """Extract the main abstract as Markdown."""
        if not html_content:
            return ''

        soup = BeautifulSoup(html_content, 'html.parser')
        abstract_div = soup.find('div', class_='article-abstract')
        if not abstract_div:
            return ''

        abstract_content = abstract_div.find('div', class_='abstract-content')
        if not abstract_content:
            return ''

        paragraphs = []
        for p in abstract_content.find_all('p'):
            para_md = cls._convert_html_fragment_to_markdown(str(p))
            if para_md:
                paragraphs.append(para_md)

        return "\n\n".join(paragraphs).strip()

    def convert_to_markdown(self, metadata: dict, article_text, **kwargs) -> str:
        """Generate complete Markdown for a Cambridge article."""
        title = metadata.get('title') or 'Cambridge Article'
        md_parts = [
            f"# {title}",
            "",
        ]

        # Authors and affiliations
        author_with_affiliations = metadata.get('author_with_affiliations', [])
        authors = metadata.get('authors', [])
        if author_with_affiliations:
            md_parts.append("**Authors:**")
            md_parts.append("")
            for entry in author_with_affiliations:
                name = entry.get('author', '')
                md_parts.append(name)
                for aff in entry.get('affiliations', []):
                    md_parts.append(aff)
                md_parts.append("")
        elif authors:
            md_parts.append("**Authors:**")
            md_parts.append("")
            for author in authors:
                md_parts.append(author)
                md_parts.append("")

        # Corresponding author email
        emails = metadata.get('corresponding_author_emails', [])
        if emails:
            md_parts.append(f"**Email:** {', '.join(emails)}")
            md_parts.append("")

        if metadata.get('doi'):
            md_parts.extend([f"**DOI:** {metadata['doi']}", ""])

        md_parts.extend([
            "## Publication",
            "",
            f"**Journal:** {metadata.get('journal') or 'Cambridge University Press'}",
            "",
        ])

        if metadata.get('volume'):
            md_parts.append(f"**Volume:** {metadata['volume']}")
            md_parts.append("")
        if metadata.get('pages'):
            md_parts.append(f"**Pages:** {metadata['pages']}")
            md_parts.append("")
        if metadata.get('publication_date'):
            md_parts.append(f"**Published:** {metadata['publication_date']}")
            md_parts.append("")

        # Abstract
        abstract = metadata.get('abstract', '')
        if abstract:
            md_parts.extend([
                "---",
                "",
                "## Abstract",
                "",
                abstract,
                "",
            ])

        # Body text — prefer the raw server HTML (pre-JS) over the rendered DOM
        # that's passed in as article_text. The rendered DOM has MathJax-injected
        # SVG/PNG fallback images (cambridge.org renders inline math as PNG with
        # base64 GIF placeholders, then MathJax swaps in tex math); the raw HTML
        # still carries the original <math> MathML alongside the image fallback,
        # so extract_article_text_from_html can produce real LaTeX from it.
        body_source = getattr(self, '_raw_server_html', None) or article_text
        body_md = ''
        if isinstance(body_source, str) and body_source.strip():
            if body_source.lstrip().startswith('<'):
                _, body_md = self.extract_article_text_from_html(body_source)
            else:
                body_md = body_source.strip()

        # Replace CDN image URLs with local filenames for downloaded figures and tables
        if kwargs.get('add_figure_refs') and kwargs.get('figure_filenames'):
            figure_filenames = kwargs['figure_filenames']
            figure_urls = kwargs.get('figure_urls', {})
            for fig_id, fig_info in figure_urls.items():
                fig_match = re.search(r'(\d+)$', str(fig_id))
                if not fig_match:
                    continue
                fig_num_str = fig_match.group(1)
                local_filename = figure_filenames.get(fig_num_str)
                if not local_filename:
                    continue
                if fig_id.startswith('tab_'):
                    img_name = re.escape(fig_info.get('img_name', '').rstrip('.')) if isinstance(fig_info, dict) else ''
                    if img_name:
                        body_md = re.sub(
                            rf'(!\[{img_name}\.?\]\()([^)]+)(\))',
                            rf'\g<1>{local_filename}\3',
                            body_md,
                        )
                else:
                    body_md = re.sub(
                        rf'(!\[Figure\s*{re.escape(fig_num_str)}\.\]\()([^)]+)(\))',
                        rf'\g<1>{local_filename}\3',
                        body_md,
                    )

        md_parts.extend([
            "---",
            "",
            "## Article Text",
            "",
            body_md or (
                "[No HTML full text: Cambridge shows only a scan of the first page "
                "for this item; the text is in paper.pdf.]"
                if isinstance(body_source, str) and self.FIRST_PAGE_ONLY_MARK in body_source
                else "[Article text not found.]"),
            "",
        ])

        # Supplemental materials
        supplemental_urls = kwargs.get('supplemental_urls', [])
        supplemental_descriptions = kwargs.get('supplemental_descriptions', {})
        supplemental_downloads = kwargs.get('supplemental_downloads', [])

        if supplemental_urls or supplemental_downloads:
            md_parts.extend([
                "---",
                "",
                "## Supplemental Material",
                "",
            ])
            if supplemental_downloads:
                for dl in supplemental_downloads:
                    md_parts.append(f"- {dl}")
            elif supplemental_urls:
                for url in supplemental_urls:
                    info = supplemental_descriptions.get(url, {})
                    if isinstance(info, dict):
                        title = info.get('title', '')
                        desc = info.get('description', '')
                        file_info = info.get('file_info', '')
                        if title:
                            md_parts.append(f"**{title}**")
                            md_parts.append("")
                        parts = []
                        if desc:
                            parts.append(desc)
                        if file_info:
                            parts.append(f"({file_info})")
                        if parts:
                            md_parts.append(" ".join(parts))
                            md_parts.append("")
                        md_parts.append(f"[{url}]({url})")
                    else:
                        md_parts.append(f"- [{url}]({url}){f' — {info}' if info else ''}")
                    md_parts.append("")
            md_parts.append("")

        # References
        references = metadata.get('references', [])
        crossref_refs = metadata.get('_crossref_references', [])

        if crossref_refs:
            # Use Crossref references if available (unified BibTeX generation)
            # Sort by the numeric suffix in the key (e.g., S..._r13 → 13)
            def _ref_sort_key(r):
                m = re.search(r'_r(\d+)$', r.get('key', ''))
                return int(m.group(1)) if m else 9999

            crossref_refs = sorted(crossref_refs, key=_ref_sort_key)

            md_parts.extend([
                "---",
                "",
                "## References",
                "",
            ])
            for ref in crossref_refs:
                m = re.search(r'_r(\d+)$', ref.get('key', ''))
                idx = int(m.group(1)) if m else 0
                # Get original unstructured reference if available
                unstructured = ref.get('unstructured', '')
                if unstructured:
                    md_parts.extend([f"[{idx}] {unstructured}", ""])
                else:
                    # Generate readable text from Crossref data
                    ref_text = generate_reference_text_from_crossref(ref, index=idx)
                    md_parts.extend([ref_text, ""])
        elif references:
            md_parts.extend([
                "---",
                "",
                "## References",
                "",
            ])
            for ref in references:
                md_parts.extend([ref, ""])

        return "\n".join(md_parts)
