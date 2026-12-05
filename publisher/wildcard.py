"""
Shared extraction patterns reused across multiple publishers.

Functions placed here are publisher-agnostic building blocks that
Nature, IOP, Springer, Elsevier, and other publishers can compose
into their own handlers.
"""

from __future__ import annotations

import functools
import re
from html import unescape
from urllib.parse import urlparse

from bs4 import BeautifulSoup, NavigableString
from playwright.async_api import async_playwright

from html_to_md_converter import (
    cleanup_markdown,
    convert_html_to_markdown,
    mathml_to_latex_pandoc,
    remove_newlines_in_paragraph,
)
from config import CHROME_PATH
from core.utilities import (
    pick_raw_article_html,
)


# ------------------------------------------------------------------
# Math / HTML → Markdown helpers
# ------------------------------------------------------------------

def strip_inline_math_delimiters(latex: str) -> str:
    """Return the body of a single inline math expression."""
    latex = (latex or '').strip()
    if latex.startswith('$') and latex.endswith('$') and not latex.startswith('$$'):
        return latex[1:-1].strip()
    return latex


def convert_mathml(math_tag, display: bool = False) -> str:
    """Convert a <math> tag (MathML) to LaTeX via pandoc."""
    latex = mathml_to_latex_pandoc(str(math_tag))
    if not latex:
        return ''

    if display:
        latex_body = strip_inline_math_delimiters(latex)
        return f"$$\n{latex_body}\n$$"
    return latex


def prepare_mathjax_html_fragment(html_fragment: str, placeholder_prefix: str = "MATH") -> tuple[str, list[str]]:
    """Collapse MathJax CHTML markup to placeholders before pandoc conversion.

    Returns (processed_html, formulas_list).
    The caller should convert the HTML to Markdown, then replace
    ``{prefix}NNNMATHEND`` with the stored LaTeX formulas.
    """
    soup = BeautifulSoup(html_fragment, 'html.parser')
    formulas = []

    def stash_formula(latex: str) -> str:
        formulas.append(latex)
        return f"{placeholder_prefix}{len(formulas) - 1:03d}MATHEND"

    # MathJax 2.x markup (Springer / link.springer.com etc.): a
    # ``span.mathjax-tex`` wrapper contains either
    #   (post-render) an SVG rendering + the original LaTeX in
    #     ``<script type="math/tex">``, or
    #   (pre-render)  the raw TeX still in ``\(...\)`` / ``\[...\]`` form
    #     because MathJax hasn't run yet.
    # Handle both shapes BEFORE the generic script-decompose pass below,
    # otherwise post-render leaves only the SVG (→ base64 data URI) and
    # pre-render leaves raw delimiters pandoc mangles into ``\\(...\\)``.
    for wrapper in soup.select('span.mathjax-tex'):
        latex = ''
        is_display = False
        # 1. Post-render: prefer the original LaTeX from <script type="math/tex">.
        script_tag = wrapper.find(
            'script',
            attrs={'type': lambda v: v and v.startswith('math/tex')},
        )
        if script_tag is not None:
            latex = (script_tag.string or script_tag.get_text() or '').strip()
            type_attr = (script_tag.get('type') or '').lower()
            if 'mode=display' in type_attr:
                is_display = True
        # 2. Post-render fallback: data-mathml attribute on MathJax_SVG span.
        if not latex:
            svg_span = wrapper.find('span', class_='MathJax_SVG')
            mathml = svg_span.get('data-mathml', '') if svg_span is not None else ''
            if mathml:
                latex = mathml_to_latex_pandoc(mathml).strip()
        # 3. Post-render fallback: MJX_Assistive_MathML's <math>.
        if not latex:
            assistive = wrapper.find('span', class_='MJX_Assistive_MathML')
            math_tag = assistive.find('math') if assistive is not None else None
            if math_tag is not None:
                latex = mathml_to_latex_pandoc(str(math_tag)).strip()
        # 4. Pre-render: wrapper text is just ``\(...\)`` or ``\[...\]``.
        #    No script/SVG/MathML markup is present yet.
        if not latex:
            raw_text = wrapper.get_text('', strip=True)
            if raw_text:
                inline_match = re.fullmatch(r'\\\((.*)\\\)', raw_text, re.DOTALL)
                display_match = re.fullmatch(r'\\\[(.*)\\\]', raw_text, re.DOTALL)
                if inline_match:
                    latex = inline_match.group(1).strip()
                elif display_match:
                    latex = display_match.group(1).strip()
                    is_display = True
        if latex:
            latex = strip_inline_math_delimiters(latex)
            rendered = (f" $$\n{latex}\n$$ " if is_display
                        else f" ${latex}$ ")
            wrapper.replace_with(NavigableString(f" {stash_formula(rendered)} "))

    for tag in soup(['script', 'style', 'noscript']):
        tag.decompose()

    # Collapse xref-bibr links to plain [number] brackets.
    for a_tag in soup.select('a.xref-bibr'):
        sup_tag = a_tag.find('sup')
        ref_text = sup_tag.get_text(' ', strip=True) if sup_tag else a_tag.get_text(' ', strip=True)
        if ref_text:
            a_tag.replace_with(NavigableString(f"[{ref_text}]"))

    # Collapse xref-fig / xref-table links to plain text.
    for a_tag in soup.select('a.xref-fig, a.xref-table'):
        a_tag.replace_with(NavigableString(a_tag.get_text(' ', strip=True)))

    # Inline formulas rendered as MathJax CHTML with assistive MathML.
    for formula in soup.select('span.inline-formula'):
        math_tag = formula.find('math')
        latex = convert_mathml(math_tag) if math_tag else ''
        if latex:
            formula.replace_with(NavigableString(f" {stash_formula(latex)} "))

    for container in soup.find_all('mjx-container'):
        math_tag = container.find('math')
        latex = convert_mathml(math_tag) if math_tag else ''
        if latex:
            container.replace_with(NavigableString(f" {stash_formula(latex)} "))
        elif container.get('jax') == 'SVG':
            # MathJax 4 SVG-only output: no MathML is embedded.
            # Use the accessible speech text as a readable fallback so the
            # SVG is not passed to pandoc (which would emit a base64 data URI).
            speech = (container.get('data-semantic-speech-none') or '').strip()
            if speech:
                container.replace_with(NavigableString(f" [{speech}] "))
            else:
                container.decompose()

    # MathJax 2.x rendered images: <img role="math" alt="$a$" src="data:image/png;base64,..." />
    for img in soup.find_all('img', {'role': 'math'}):
        alt = img.get('alt', '').strip()
        if alt:
            # Alt text already contains LaTeX with delimiters (e.g. "$a$"); pass as-is.
            img.replace_with(NavigableString(f" {stash_formula(alt)} "))
        else:
            img.decompose()

    # MathJax 2.x rendered images wrapped in links: <a xmlns:xlink ...><img role="math" .../></a>
    for a_tag in soup.find_all('a', {'xmlns:xlink': True}):
        a_tag.unwrap()

    # ⚠️ Namespace declarations are never content, but pandoc keeps every
    # attribute it does not understand and writes it as a brace suffix --
    # measured on IOP, whose JATS-derived markup leaves `xmlns:xlink` on
    # elements that survive the unwrap above, giving
    # `{xmlns:xlink="http://www.w3.org/1999/xlink"}` in the Markdown.
    # ⚠️ Must run *after* that unwrap, which keys on this very attribute.
    for tag in soup.find_all(lambda t: any(a == 'xmlns' or a.startswith('xmlns:')
                                           for a in t.attrs)):
        for attr in [a for a in tag.attrs
                     if a == 'xmlns' or a.startswith('xmlns:')]:
            del tag[attr]

    return str(soup), formulas


@functools.lru_cache(maxsize=4096)
def _convert_fragment_cached(html_fragment: str, placeholder_prefix: str) -> str:
    """Memoised body of :func:`convert_html_fragment_to_markdown`.

    ⚠️ Exact-input memoisation, not an approximation: the same fragment always
    converts to the same Markdown, and this function has no side effects.
    Table cells repeat heavily -- measured on IOP 10.1088/2515-7647/ac9e2f,
    2,276 pandoc-bound fragments but only 1,803 distinct ones, with the most
    common citation cell appearing 24 times.
    """
    prepared_html, formulas = prepare_mathjax_html_fragment(html_fragment,
                                                            placeholder_prefix)

    # ❌ No "skip pandoc for plain text" fast path. It was tried and
    # reverted: pandoc's Markdown writer normalises punctuation and escapes
    # markup characters, so bypassing it changes bytes without changing
    # meaning. Measured on IOP 10.1088/2515-7647/ac9e2f: an en dash in
    # "100–150 ps" comes back from pandoc as "100--150 ps", and "&lt;38 MHz"
    # as "\\<38 MHz". Reproducing that escaping by hand is guesswork, and a
    # representation that drifts silently makes two runs impossible to
    # compare. The speed comes from the cache above and from not handing
    # pandoc the surrounding <td> (see IOPHandler._process_table_cell).
    md = convert_html_to_markdown(prepared_html)
    for index, latex in enumerate(formulas):
        md = md.replace(f"{placeholder_prefix}{index:03d}MATHEND", latex)
    md = cleanup_markdown(md)
    md = remove_newlines_in_paragraph(md, "", "p")
    return re.sub(r'\s+', ' ', md).strip()


def convert_html_fragment_to_markdown(html_fragment: str, placeholder_prefix: str = "MATH") -> str:
    """Convert an HTML fragment to Markdown, restoring MathJax formulas.

    Args:
        html_fragment: Raw HTML string.
        placeholder_prefix: Prefix used in ``{prefix}NNNMATHEND`` placeholders.

    Returns:
        Cleaned Markdown string (single line / collapsed whitespace).
    """
    return _convert_fragment_cached(html_fragment or '', placeholder_prefix)


def _strip_decorative_svg(fragment: str) -> str:
    """Drop icon ``<svg>`` elements from a heading fragment before conversion.

    Publishers wrap section titles in UI chrome. IOP's is::

        <h2><button class="reveal-trigger">
              <span class="reveal-trigger-label">Introduction</span>
              <svg aria-hidden="true" class="fa-icon">…</svg>
            </button></h2>

    and pandoc inlines any surviving ``<svg>`` as a base64 ``data:`` image, so
    the heading comes out as ``### ![](data:image/svg+xml;base64,…)Introduction``.
    Measured on 8 of 11 archived IOP papers; the defect predates the raw-HTML
    switch, so it is not specific to how the page was read.

    ``aria-hidden="true"`` is the page author's own statement that the element
    is decoration rather than content, which makes it the right predicate --
    and it generalises past IOP's FontAwesome class to any publisher's icons.

    ⚠️ Safe for math, and that was measured rather than assumed: the worry is
    that MathJax's SVG output *also* carries ``aria-hidden="true"``. It does,
    but :func:`prepare_mathjax_html_fragment` collapses MathJax to a
    placeholder **before** pandoc, taking the LaTeX from
    ``<mjx-assistive-mml>`` / ``<script type="math/tex">`` and never from the
    rendered ``<svg>``. Feeding a MathJax-SVG heading through the pipeline with
    and without this strip yields ``$\\tau$`` either way.
    """
    if not fragment or '<svg' not in fragment.lower():
        return fragment
    try:
        soup = BeautifulSoup(fragment, 'html.parser')
    except Exception:
        return fragment
    for svg in soup.find_all('svg'):
        classes = ' '.join(svg.get('class') or [])
        if (svg.get('aria-hidden') or '').lower() == 'true' or 'fa-icon' in classes:
            svg.decompose()
    return str(soup)


def render_heading_md(heading_el, level_hashes: str,
                      converter=None,
                      placeholder_prefix: str = "MATH") -> str:
    """Render an <hN> BeautifulSoup element to a markdown heading line.

    Rationale: many publisher pages embed MathJax / <math> markup inside
    section titles (e.g. AIP's h3 "Dependence of fuel energy gain on T
    and n τ" wraps τ in an <mjx-container>). Calling ``get_text()``
    strips the math outright, silently truncating the heading at the
    first non-text child. Routing the heading's INNER HTML through the
    same paragraph → MathJax-placeholder → pandoc pipeline used for
    body text preserves formulas, italics, sup/sub, and inline refs.

    Args:
        heading_el: BeautifulSoup Tag for the <h2>/<h3>/... element.
        level_hashes: markdown level string, e.g. "###" for h2 -> ###.
        converter: optional callable(html_fragment) -> markdown. If not
            supplied, defaults to convert_html_fragment_to_markdown.
        placeholder_prefix: forwarded to the default converter.

    Returns:
        A "``{level_hashes}`` ``<rendered>``" string, or "" if the
        heading is empty. Never returns a trailing blank line — the
        caller is expected to add spacing.
    """
    if heading_el is None:
        return ''
    if converter is None:
        def _default_conv(frag):
            return convert_html_fragment_to_markdown(frag, placeholder_prefix)
        converter = _default_conv

    inner = ''
    try:
        inner = heading_el.decode_contents().strip()
    except Exception:
        inner = ''

    # Works on the serialised fragment, not the live element, so the caller's
    # soup is never mutated -- later passes (figure scans, body walks) read the
    # same tree and must still see it intact.
    inner = _strip_decorative_svg(inner)

    rendered = ''
    if inner:
        try:
            rendered = converter(f"<p>{inner}</p>") or ''
        except Exception:
            rendered = ''
    if not rendered:
        # Fallback to plain text — better a truncated heading than none.
        rendered = heading_el.get_text(' ', strip=True)
    rendered = re.sub(r'\s+', ' ', rendered or '').strip()
    if not rendered:
        return ''
    return f"{level_hashes} {rendered}"


# ------------------------------------------------------------------
# Generic article body / abstract extraction
# ------------------------------------------------------------------

def find_generic_article_body(soup) -> BeautifulSoup | None:
    """Try to locate article body content using selectors common across publishers.

    Supports IOP Science, Nature, Elsevier, Springer, and other publishers.
    """
    selectors = [
        # IOP Science full-text wrapper
        'div.wd-jnl-art-full-text',
        'div.wd-jnl-art-full-text.article-text',
        # IOP Science / general
        'div.article-text',
        'div.article-body', 'div.article-content',
        'div#article-body', 'section.article-body',
        # Nature
        'div.main-content',
        # Springer / shared
        'div.c-article-body', 'article.c-article',
        'div[itemprop="articleBody"]',
        # Generic
        'article', 'div.content', 'div#content',
    ]
    for selector in selectors:
        match = soup.select_one(selector)
        if match:
            return match
    return None


def extract_abstract_with_fallbacks(soup, paragraph_converter=None) -> str:
    """Extract an abstract from HTML, trying multiple publisher selectors.

    Args:
        soup: Parsed BeautifulSoup document.
        paragraph_converter: Optional callable(str) -> str that converts
            a raw HTML paragraph to Markdown.  If *None*, the paragraph
            text is returned as-is (no formula conversion).

    Returns:
        Abstract string (Markdown if *paragraph_converter* is provided).
    """
    # Nature-style: <section data-title="Abstract">
    abstract_section = soup.find('section', {'data-title': 'Abstract'})
    # IOP/Springer fallback
    if not abstract_section:
        abstract_section = soup.find('div', {'class': 'c-article-section__content'})
    # Cambridge-style
    if not abstract_section:
        abstract_section = soup.find('div', class_='article-abstract')

    if abstract_section:
        content_div = abstract_section.find('div', {'class': 'c-article-section__content'}) or abstract_section
        paragraphs = content_div.find_all('p')
        converted = []
        for p in paragraphs:
            if paragraph_converter:
                md = paragraph_converter(str(p))
                if md:
                    converted.append(md)
            else:
                text = p.get_text(' ', strip=True)
                if text:
                    converted.append(text)
        if converted:
            return "\n\n".join(converted)

    # Meta description last resort
    for meta_name in ('dc.description', 'description', 'citation_abstract'):
        meta_tag = soup.find('meta', {'name': meta_name})
        if meta_tag and meta_tag.get('content', '').strip():
            return meta_tag['content'].strip()

    return ''


# ------------------------------------------------------------------
# BibTeX reference formatting
# ------------------------------------------------------------------

_STOP_WORDS = {'a', 'an', 'the', 'on', 'in', 'of', 'for', 'to', 'and',
               'with', 'from', 'by', 'at', 'or', 'as', 'is', 'its', 'not'}


def _pick(parts: dict, *keys: str) -> str:
    """Return the first non-empty value from *keys* in *parts*."""
    for k in keys:
        v = parts.get(k, '')
        if v:
            return v
    return ''


def format_citation_as_text(parts: dict, *, index: int = None) -> str:
    """Format parsed citation parts as a readable numbered reference string.

    Example: ``[1] Author1, Author2. Title. Journal Volume, Pages (Year). doi:10.xxx``

    Uses the same fallback key logic as ``format_as_bibtex``.
    """
    authors_raw = _pick(parts, 'citation_author', 'author')
    title = _pick(parts, 'citation_title', 'title')
    journal = _pick(parts, 'citation_journal_title', 'journal', 'journal_title')
    volume = _pick(parts, 'citation_volume', 'volume')
    pages = _pick(parts, 'citation_firstpage', 'firstpage',
                  'citation_pages', 'pages') or ''
    lastpage = _pick(parts, 'citation_lastpage', 'lastpage') or ''
    year = _pick(parts, 'citation_publication_date', 'publication_date', 'date', 'year')
    doi = _pick(parts, 'citation_doi', 'doi')

    year_match = re.search(r'(\d{4})', str(year))
    year_str = year_match.group(1) if year_match else year

    # Format authors as "First Last, First2 Last2"
    author_list = [a.strip() for a in authors_raw.split(';') if a.strip()]
    if author_list and author_list[0].lower() == 'others':
        author_list = author_list[1:] + ['others']
    author_str = ', '.join(author_list)

    # Build components
    parts_list = []
    if title:
        parts_list.append(title.rstrip('.'))
    if journal:
        jpart = journal
        if volume:
            jpart += f" {volume}"
        if pages:
            if lastpage:
                jpart += f", {pages}--{lastpage}"
            else:
                jpart += f", {pages}"
        parts_list.append(jpart)
    if year_str:
        parts_list.append(f"({year_str})")
    if doi:
        parts_list.append(f"doi:{doi}")

    ref_text = f"{author_str}. " if author_str else ""
    ref_text += ". ".join(parts_list)

    prefix = f"[{index}] " if index is not None else ""
    return f"{prefix}{ref_text}"

def generate_reference_text_from_crossref(ref: dict, *, index: int = None) -> str:
    """Generate readable reference text from Crossref reference dict.

    Args:
        ref: Single reference entry from Crossref API
        index: Optional index for numbered output (e.g., [1])

    Returns:
        Formatted reference text
    """
    author = ref.get('author', '')
    title = ref.get('article-title', '')
    journal = ref.get('journal-title', '')
    volume = ref.get('volume', '')
    first_page = ref.get('first-page', '')
    last_page = ref.get('last-page', '')
    year = ref.get('year', '')
    doi = ref.get('DOI', '')

    # Use unstructured if available as fallback
    if not all([author, title, journal]):
        unstructured = ref.get('unstructured', '')
        if unstructured:
            prefix = f"[{index}] " if index is not None else ""
            return prefix + unstructured

    # Build formatted text
    parts = []
    if author:
        parts.append(author)
    if title:
        parts.append(title.rstrip('.'))
    if journal:
        jpart = journal
        if volume:
            jpart += f" {volume}"
        if first_page:
            if last_page:
                jpart += f", {first_page}--{last_page}"
            else:
                jpart += f", {first_page}"
        if year:
            jpart += f" ({year})"
        parts.append(jpart)
    if doi:
        parts.append(f"https://doi.org/{doi}")

    ref_text = ". ".join(parts)
    prefix = f"[{index}] " if index is not None else ""
    return prefix + ref_text

def set_actual_base_url(handler, page) -> None:
    """Extract and set actual base_url from page.url for correct domain resolution.

    This function determines the actual domain of the loaded page by parsing page.url,
    ensuring correct resolution of relative URLs regardless of DOI redirects or
    publisher domains. Sets handler.actual_base_url.

    Args:
        handler: PublisherHandler instance to update
        page: Playwright page object with url property
    """
    page_url = page.url if hasattr(page, 'url') else str(page)
    handler.actual_base_url = ''
    if page_url and not page_url.startswith('about:'):
        parsed = urlparse(page_url)
        handler.actual_base_url = f"{parsed.scheme}://{parsed.netloc}"


# ------------------------------------------------------------------
# Handler initialization helpers
# ------------------------------------------------------------------

async def init_extract_all_page(handler, page=None, doi: str = None, handler_name: str = 'Handler') -> tuple:
    """Initialize page for extract_all across all handlers.

    Handles common setup: DOI validation, page creation if needed, browser launch,
    DOI navigation, and page configuration.

    Args:
        handler: PublisherHandler instance
        page: Optional Playwright page object
        doi: DOI string (uses handler.doi if not provided)
        handler_name: Handler name for logging (e.g., 'IOPHandler')

    Returns:
        tuple: (page, managed_playwright, managed_browser, managed_context)
            - page: Active Playwright page object
            - managed_playwright: Playwright instance (None if page was provided)
            - managed_browser: Browser instance (None if page was provided)
            - managed_context: Browser context (None if page was provided)

    Raises:
        ValueError: If DOI is None
    """
    # Validate DOI
    doi = doi or handler.doi
    if doi is None:
        raise ValueError(f"{handler_name}.extract_all() requires a DOI")

    # Use provided page or create new one
    page = page or handler.page
    managed_playwright = None
    managed_browser = None
    managed_context = None

    if page is None:
        print(f"  ✓ {handler_name}未收到page，使用无头浏览器访问")
        managed_playwright = await async_playwright().start()
        # ⚠️ Launch the detected Chrome, not Playwright's bundled Chromium: a
        # machine that installed Chrome but never ran `playwright install`
        # has no ~/.cache/ms-playwright, and this call then fails with
        # "Executable doesn't exist at …/chrome-headless-shell" -- which
        # reads as a publisher failure and is not one.
        from chrome_session import chrome_common_args
        _launch_kwargs = {'headless': True, 'args': chrome_common_args()}
        if CHROME_PATH:
            _launch_kwargs['executable_path'] = CHROME_PATH
        managed_browser = await managed_playwright.chromium.launch(**_launch_kwargs)
        managed_context = await managed_browser.new_context(accept_downloads=True)
        page = await managed_context.new_page()
        handler.configure(page=page, doi=doi)

        # Intercept the main-document HTTP response to capture the raw server
        # HTML *before* JavaScript (e.g. MathJax) rewrites the DOM.
        _raw_html: list = []

        async def _on_response(response):
            try:
                if (response.request.resource_type == 'document'
                        and response.ok
                        and 'text/html' in response.headers.get('content-type', '')):
                    _raw_html.append(await response.text())
            except Exception:
                pass

        page.on('response', _on_response)
        await page.goto(f"https://doi.org/{doi}", wait_until='domcontentloaded', timeout=60000)
        # Not [-1]: the listener also records the doi.org redirect hop and any
        # interstitial, so "last document seen" is not necessarily the article.
        _picked = pick_raw_article_html(_raw_html, doi)
        if _picked:
            handler._raw_server_html = _picked
        try:
            await page.wait_for_load_state('networkidle', timeout=15000)
        except Exception:
            pass
    else:
        handler.configure(page=page, doi=doi)

    return page, managed_playwright, managed_browser, managed_context


async def goto_and_capture_document(page, url: str, *, tries: int = 3,
                                    timeout_ms: int = 30000,
                                    label: str = '') -> str:
    """Navigate to *url* and return the document the server sent, or ''.

    For the pages a handler must open beyond the article itself -- Nature's
    inline tables, a Springer book's chapters. They are navigations, which is
    allowed; what is not allowed is reading them back with ``page.content()``,
    because MathJax has rewritten any formula in them by then exactly as it
    does in the article.

    Why a capture can come back empty, which is what the retries are for:

    * the navigation raised (timeout, transient network error);
    * the response was not a 200 ``text/html`` document -- a redirect into a
      bot check, a 403, an unexpected content type;
    * nothing was served at all because the page came from the back/forward
      cache, which fires no document response.

    The listener is attached before each goto and removed after it, so it sees
    that navigation and nothing else. Each attempt is a fresh goto rather than
    a reload, since the first one may have landed somewhere else entirely.
    Returns the largest document seen, matching pick_raw_article_html's
    reasoning: a challenge or error page is short, a real one is not.
    """
    what = label or url
    for attempt in range(1, max(1, tries) + 1):
        docs = []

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
            await page.goto(url, wait_until='domcontentloaded', timeout=timeout_ms)
            try:
                await page.wait_for_load_state('networkidle', timeout=timeout_ms // 3)
            except Exception:
                pass
        except Exception as exc:
            print(f"  \u26a0\ufe0f  \u7b2c {attempt} \u6b21\u6253\u5f00 {what} \u5931\u8d25: "
                  f"{type(exc).__name__}: {str(exc)[:80]}")
        finally:
            try:
                page.remove_listener('response', _capture)
            except Exception:
                pass

        if docs:
            best = max(docs, key=len)
            if attempt > 1:
                print(f"  \u2713 \u7b2c {attempt} \u6b21\u624d\u6355\u83b7\u5230 {what} "
                      f"\u7684\u539f\u59cb\u54cd\u5e94\uff08{len(best):,} \u5b57\u7b26\uff09")
            return best
        if attempt < tries:
            print(f"  \u26a0\ufe0f  {what} \u672a\u6355\u83b7\u5230\u6587\u6863\u54cd\u5e94"
                  f"\uff0c\u91cd\u8bd5 {attempt + 1}/{tries}")
    return ''


def html_table_to_markdown(table_el, cell_to_md) -> str:
    """One HTML ``<table>`` as a GitHub-style pipe table.

    *cell_to_md* renders a cell's inner HTML (it is the caller's own formula
    pipeline, so the math in a cell survives).

    Two things this does that a plain pandoc call does not:

    ⚠️ **Each cell becomes an opaque token before pandoc sees the table.**
    The cell's markdown is produced first; handing that markdown back to
    pandoc as table input gets it escaped a second time -- measured on ACM:
    ``**FP64**`` came out as ``\\*\\*FP64\\*\\*`` and ``^*^`` as
    ``\\^\\\\\\*\\^``.

    ⚠️ **The writer is ``gfm``.** pandoc's markdown writer prefers
    simple/multiline tables, whose alignment depends on column widths and
    breaks as soon as a cell is long; a pipe table survives any cell content.
    Cell markdown is flattened to one line for the same reason -- a newline
    inside a pipe row ends the table.
    """
    import pypandoc

    fragment = BeautifulSoup(str(table_el), 'html.parser')
    # Presentational attributes produce nothing in markdown and bloat every
    # cell; the alignment hints are not markdown either.
    for el in fragment.find_all(True):
        for attr in ('style', 'class', 'width', 'height', 'valign', 'align',
                     'data-xml-align', 'data-xml-valign'):
            if attr in el.attrs:
                del el[attr]

    # ⚠️ A <br> inside a cell becomes pandoc's hard line break ("\\" plus a
    # newline), and a newline inside a pipe row ends the table -- flattened to
    # a space here, since a pipe cell is one line by construction.
    for br in fragment.find_all('br'):
        br.replace_with(NavigableString(' '))

    cells = []
    for cell in fragment.find_all(['td', 'th']):
        md = re.sub(r'\s+', ' ', cell_to_md(cell.decode_contents())).strip()
        cells.append(md)
        cell.clear()
        cell.append(NavigableString(f"DPCELL{len(cells) - 1:04d}ZZ"))

    try:
        md = pypandoc.convert_text(str(fragment), 'gfm', format='html',
                                   extra_args=['--wrap=none'])
    except Exception as exc:
        print(f"  ⚠️  表格转换失败: {type(exc).__name__}: {exc}")
        return ''
    for index, text in enumerate(cells):
        md = md.replace(f"DPCELL{index:04d}ZZ", text)
    return md.strip()


def parse_article_html(html: str) -> BeautifulSoup:
    """Parse *html* the way a browser would, falling back when lxml is absent.

    ⚠️ Publishers emit invalid markup that browsers silently repair, and
    ``html.parser`` does not. OUP writes

        <p class="chapter-para">The main results: <ul class="roman-lower">…

    -- a list inside a paragraph. HTML5 says an open ``<p>`` is closed by a
    ``<ul>``, so the rendered DOM has them as siblings and the list converts
    normally; ``html.parser`` keeps the ``<ul>`` inside the ``<p>`` and the
    paragraph walker flattens it into "points: - item - item" on one line.
    Measured on 10.1093/mnras/stz656, where that is the whole of a 392 -> 379
    line difference.

    lxml applies the same auto-closing rule. When it is not installed the
    fallback is the old behaviour rather than a crash -- a flattened list is
    worse than a correct one and better than no extraction at all.
    """
    try:
        return BeautifulSoup(html, 'lxml')
    except Exception:
        return BeautifulSoup(html, 'html.parser')
