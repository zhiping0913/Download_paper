#!/usr/bin/env python3
"""
Multi-Publisher Extraction Orchestrator
Routes to appropriate publisher handler based on DOI/URL
"""

import re

from publisher.base import PublisherHandler
from publisher import APSHandler, AIPHandler, CambridgeHandler
from publisher.nature import NatureHandler
from publisher.iop import IOPHandler
from publisher.jstage import JStageHandler
from publisher.iphy import IPhyHandler
from publisher.pnas import PNASHandler
from publisher.tandf import TandFHandler
from publisher.ufn import UFNHandler
from publisher.rcsi import RCSIHandler
from publisher.springer_book import SpringerBookHandler
from publisher.optica import OpticaHandler
from publisher.science import ScienceHandler
from publisher.sciencedirect import ScienceDirectHandler
from publisher.oup import OupHandler
from publisher.oup_book import OupBookHandler
from publisher.mdpi import MDPIHandler
from publisher.acm import ACMHandler
from publisher.ieee import IEEEHandler
from publisher.acs import ACSHandler
from publisher.wiley import WileyHandler
from publisher.spie import SPIEHandler
from publisher.opticsjournal import OpticsJournalHandler
from publisher.researching import ResearchingHandler
from publisher.uchicago import UChicagoHandler
from publisher.worldscientific import WorldScientificHandler
from publisher.edp import EDPHandler


def detect_publisher_from_url(url: str) -> str:
    """
    Detect publisher from URL or DOI pattern

    Returns: 'aps' | 'nature' | 'aip' | 'unknown'

    Detection order is important: more specific matches first to avoid false positives.
    For example, AIP's DOI (10.1063) must be checked before APS's loose substring matches.
    """
    url_lower = url.lower()

    # ⚠️ Where the article lives outranks whose DOI it carries. A journal that
    # moves keeps its old prefix: 10.1093/bjps/axy060 (an OUP prefix) lands on
    # journals.uchicago.edu/doi/10.1093/bjps/axy060. So judge the URL without
    # its DOI first; doi.org links and bare DOIs say nothing there and fall
    # through to the prefixes below.
    doi_at = re.search(r'/10\.\d{4,9}/', url_lower)
    if doi_at:
        by_host = detect_publisher_from_url(url_lower[:doi_at.start()])
        # 'aps' can come from the loose 'prl'/'pra' substrings at the bottom.
        if by_host != 'unknown' and (by_host != 'aps' or 'aps.org' in url_lower):
            return by_host

    # J-STAGE (Japanese society journals). ⚠️ Domain only, never by DOI
    # prefix: J-STAGE hosts hundreds of societies, each with its own prefix
    # (10.2184 for Rev. Laser Eng., others elsewhere), so a prefix list would
    # be endless and wrong the moment a new society joins.
    if 'jstage.jst.go.jp' in url_lower:
        return 'jstage'

    # RCSI (Russian Center for Scientific Information). Domain only, for the
    # same reason as J-STAGE: it hosts the Academy's journals under many DOI
    # prefixes.
    if 'journals.rcsi.science' in url_lower:
        return 'rcsi'

    # PNAS. Atypon, same markup as ACM -- see publisher/pnas.py. Matched by
    # domain first so a doi.org link that has already landed is recognised,
    # and by the 10.1073 prefix below for the pre-navigation guess.
    # iphy (Institute of Physics, CAS): one platform, several journals
    # (wulixb, cpb, …), so match the shared domain, and the 10.7498 prefix for
    # the pre-navigation guess.
    # UFN / Physics-Uspekhi. ⚠️ Domain only. The English edition's DOI is an
    # IOP one (10.1070/PU…) because IOP publishes it, and that prefix also
    # belongs to other IOP journals -- so it must not be routed here; the
    # landed domain is what settles it. 10.3367 is UFN's own prefix and is
    # safe as the pre-navigation guess.
    if 'ufn.ru' in url_lower:
        return 'ufn'
    if '10.3367' in url_lower:
        return 'ufn'

    # Taylor & Francis. ⚠️ abstract-only by design -- see publisher/tandf.py.
    if 'tandfonline.com' in url_lower:
        return 'tandf'
    if '10.1080' in url_lower:
        return 'tandf'

    if 'iphy.ac.cn' in url_lower:
        return 'iphy'
    if '10.7498' in url_lower:
        return 'iphy'

    if 'pnas.org' in url_lower:
        return 'pnas'
    if '10.1073' in url_lower:
        return 'pnas'

    # Springer Book/Chapter detection (BEFORE general Springer/Nature detection)
    # Springer book paths include /book/, /chapter/, /referencework/, /referenceworkentry/
    if ('springer.com/book' in url_lower
            or 'springer.com/chapter' in url_lower
            or 'springer.com/referencework' in url_lower):
        return 'springer_book'

    # Nature/Springer detection (most specific first)
    if 'nature.com' in url_lower:
        return 'nature'
    elif 'springer.com' in url_lower:
        return 'nature'
    elif '10.1038' in url_lower:  # Nature DOI
        return 'nature'
    elif 's41' in url_lower:  # Nature journal ID pattern
        return 'nature'

    # IOP Publishing detection (very specific)
    elif 'iopscience.iop.org' in url_lower:
        return 'iop'
    elif '10.1088' in url_lower:
        return 'iop'
    # EPL (Europhysics Letters) is published by IOP and resolves to
    # iopscience.iop.org, so the handler was already right -- but only *after*
    # navigation, because the prefix is not 10.1088. Decisions taken before the
    # first goto() see the bare DOI and answered 'unknown', which is how an EPL
    # paper kept the MathJax interception IOP no longer needs.
    elif '10.1209' in url_lower:
        return 'iop'

    # Optica Publishing detection
    elif 'opg.optica.org' in url_lower or 'opticapublishing' in url_lower:
        return 'optica'
    elif '10.1364' in url_lower:
        return 'optica'

    # AIP Publishing detection (BEFORE APS loose matching!)
    # Must check specific URLs and DOI prefix before APS patterns
    elif 'pubs.aip.org' in url_lower:
        return 'aip'
    elif 'aip.scitation.org' in url_lower:
        return 'aip'
    elif 'physicstoday.aip.org' in url_lower:
        return 'aip'
    elif '10.1063' in url_lower:  # AIP DOI - check BEFORE APS loose patterns
        return 'aip'

    # Cambridge University Press detection
    elif 'cambridge.org' in url_lower:
        return 'cambridge'
    elif '10.1017' in url_lower:
        return 'cambridge'

    # Oxford University Press detection
    elif 'academic.oup.com' in url_lower:
        return 'oup'
    elif '10.1093' in url_lower:
        return 'oup'

    # MDPI detection
    elif 'mdpi.com' in url_lower:
        return 'mdpi'
    elif '10.3390' in url_lower:
        return 'mdpi'

    # ACM Digital Library — abstract-only support, headed access required
    elif 'dl.acm.org' in url_lower:
        return 'acm'
    elif '10.1145' in url_lower:
        return 'acm'

    # Chinese Laser Press's Chinese-language site. Same publisher as
    # researching.cn but a different platform, and 10.3788 does not resolve
    # here -- the host is the only signal, so it is tested before the DOI.
    elif 'opticsjournal.net' in url_lower:
        return 'opticsjournal'

    # Chinese Laser Press (researching.cn) -- where 10.3788 actually resolves.
    # The host test must come before the DOI one below, since a co-published
    # article's SPIE URL contains the 10.3788 DOI in its path.
    elif 'researching.cn' in url_lower:
        return 'researching'

    # SPIE Digital Library.
    #
    # Routed by host first. 10.1117 is SPIE's own prefix and resolves here;
    # 10.3788 is Chinese Laser Press, and doi.org sends it to researching.cn
    # even for titles SPIE co-publishes (Photonics Insights), so it is NOT
    # claimed by DOI — pass the SPIE URL as "link" in --json input to use this
    # handler for those.
    elif 'spiedigitallibrary.org' in url_lower:
        return 'spie'
    elif '10.1117' in url_lower:
        return 'spie'

    # 10.3788 by DOI, checked after both hosts above so a SPIE URL carrying
    # the DOI in its path is not claimed here.
    elif '10.3788' in url_lower:
        return 'researching'

    # University of Chicago Press. Atypon, same markup family as ACM/PNAS --
    # see publisher/uchicago.py. ⚠️ Headed only (Cloudflare).
    elif 'journals.uchicago.edu' in url_lower:
        return 'uchicago'
    elif '10.1086' in url_lower:
        return 'uchicago'

    # World Scientific. Atypon's *older* skin -- same platform as ACM/PNAS,
    # different markup. See publisher/worldscientific.py. ⚠️ Headed only
    # (Cloudflare).
    elif 'worldscientific.com' in url_lower:
        return 'worldscientific'
    elif '10.1142' in url_lower:
        return 'worldscientific'

    # Wiley Online Library
    elif 'onlinelibrary.wiley.com' in url_lower:
        return 'wiley'
    elif '10.1002' in url_lower:
        return 'wiley'

    # ACS Publications
    elif 'pubs.acs.org' in url_lower:
        return 'acs'
    elif '10.1021' in url_lower:
        return 'acs'

    # IEEE Xplore
    elif 'ieeexplore.ieee.org' in url_lower:
        return 'ieee'
    elif '10.1109' in url_lower:
        return 'ieee'

    # Science / AAAS vs ScienceDirect / Elsevier
    # -----------------------------------------
    # Both publishers contain the string "science", so we MUST match on the
    # full discriminating substrings — not just "science":
    #   * Science (AAAS):       DOI prefix 10.1126, domain science.org
    #   * ScienceDirect (RELX): DOI prefix 10.1016, domain sciencedirect.com
    #                                              (+ linkinghub.elsevier.com redirect)
    # "science.org" and "sciencedirect.com" are non-overlapping (no ".org" in
    # sciencedirect.com), so the two branches cannot misclassify each other
    # regardless of order. We test ScienceDirect first because its primary
    # redirect host (linkinghub.elsevier.com) also has a 10.1016 DOI.
    elif 'sciencedirect.com' in url_lower:
        return 'sciencedirect'
    elif 'linkinghub.elsevier.com' in url_lower:
        return 'sciencedirect'
    # ⚠️ **The host must be tested before the 10.1016 prefix.** AAAS runs the
    # *Science Partner Journals* on spj.science.org, and those journals keep
    # their own publisher's DOI prefix: 10.1016/j.csbj.2024.11.030 lands on
    #   https://spj.science.org/doi/10.1016/j.csbj.2024.11.030
    # so a URL carrying **both** signals exists. With '10.1016' first, the
    # landed URL was still routed to ScienceDirect -- whose selectors match
    # nothing on an AAAS page, and whose PDF link does not exist there, so
    # the run produced no PDF and said nothing about why. Same lesson as the
    # SPIE/researching 10.3788 pair above: when one URL carries two signals,
    # the host is the one that says where the article actually lives.
    elif 'science.org' in url_lower:
        return 'science'
    elif '10.1016' in url_lower:
        return 'sciencedirect'
    elif '10.1126' in url_lower:
        return 'science'

    # APS detection (least specific - loose substring matching)
    # WARNING: These patterns are vague and may match other content.
    # Must be checked AFTER more specific publishers.
    elif 'journals.aps.org' in url_lower:
        return 'aps'
    elif '10.1103' in url_lower:  # APS DOI
        return 'aps'
    elif 'prl' in url_lower or 'pra' in url_lower:
        # Note: removed 'pre' check as it matches too many words (e.g., "Compressing")
        # Only check well-defined APS journal abbreviations
        return 'aps'

    # EDP Sciences. ⚠️ **One platform, many journal domains** (A&A on
    # aanda.org, the EPJ family on epj*.org, …), so both the prefix and the
    # domains route here -- and the handler builds every URL it needs from
    # the page's own citation_fulltext_html_url rather than from a host.
    # ❌ Until now 10.1051 was mapped to 'nature', which is how
    # 10.1051/0004-6361/202346508 came out as a title-less article with 0
    # figures and no PDF: NatureHandler's selectors match nothing here, and
    # nothing in the log says so.
    #
    # ⚠️ **No domain list for EDP.** It runs one journal per domain and there
    # are dozens of them -- aanda.org, epjap.org, epj-conferences.org,
    # edp-open.org, e3s-conferences.org … -- so any list is wrong by the next
    # journal launch, and the two that got added first (epjap/epjconf) did
    # not cover edp-open.org or e3s-conferences.org at all. The prefix is the
    # real identifier (Crossref assigned 10.1051 to EDP Sciences), and when
    # only a landed URL is in hand -- which carries no DOI on this platform
    # -- the page says who published it: see detect_publisher_from_html.
    elif '10.1051' in url_lower:
        return 'edp'

    # Pleiades Publishing — delivered via link.springer.com, handled by NatureHandler
    elif '10.1134' in url_lower:
        return 'nature'

    # ArXiv (treat as generic, default to APS-like handling)
    elif 'arxiv.org' in url_lower:
        return 'arxiv'

    return 'unknown'


#: Publisher names, as the page itself declares them, that identify a
#: handler. ⚠️ Matched on the **publisher's own meta tag**, not on a host, so
#: it keeps working when a platform launches another journal domain.
#: Compared case-insensitively against the whole value.
PUBLISHER_NAME_TOKENS = {
    'edp sciences': 'edp',
}

_PUBLISHER_META_RE = re.compile(
    r'<meta\b[^>]*\bname\s*=\s*["\']?(?:citation_publisher|dc\.publisher)["\']?'
    r'[^>]*>', re.I)
_META_CONTENT_RE = re.compile(r'\bcontent\s*=\s*"([^"]*)"|\bcontent\s*=\s*\'([^\']*)\'',
                              re.I)


def detect_publisher_from_html(html: str) -> str:
    """Who published this page, according to the page itself.

    📌 **Why this exists.** ``detect_publisher_from_url`` is all a URL can
    give, and for some platforms a URL is not enough: EDP Sciences serves one
    journal per domain (aanda.org, epjap.org, edp-open.org,
    e3s-conferences.org, …) and its article URLs **do not contain the DOI**
    (``/articles/epjam/2023/01/ea220038/ea220038.html``). Routing by DOI
    prefix works before navigation; after it, the landed URL matched nothing
    and the paper was handed to the fallback handler -- which is how a
    maintained-by-hand domain list came about in the first place.

    So this reads what the publisher declares about itself:
    ``<meta name="citation_publisher">`` (or ``dc.publisher``). The mapping is
    a *name* table, and only names that would otherwise be unrecognised need
    to be in it -- this is a last resort, not a replacement for the URL
    detector.

    Returns '' when nothing is declared or the name is not in the table, so
    the caller keeps whatever answer it already had.
    """
    if not html:
        return ''
    # Bounded: these tags are in <head>, and the body can be megabytes.
    head = html[:300000]
    for tag in _PUBLISHER_META_RE.findall(head):
        match = _META_CONTENT_RE.search(tag)
        if not match:
            continue
        token = detect_publisher_from_name(match.group(1) or match.group(2) or '')
        if token:
            return token
    return ''


def detect_publisher_from_name(name: str) -> str:
    """Handler token for a publisher *name* (same table as the page meta).

    Also used with Crossref's ``publisher`` field, the last resort when neither
    the landed URL nor the page names a known publisher: the Journal de
    Physique archive (``jphys.journaldephysique.org``, prefix 10.1051) is EDP's
    platform, but its pages declare "Société Française de Physique".
    """
    return PUBLISHER_NAME_TOKENS.get((name or '').strip().lower(), '')


def get_publisher_handler(publisher: str, **kwargs) -> PublisherHandler:
    """
    Factory function to instantiate appropriate publisher handler

    Args:
        publisher: Publisher name ('aps', 'nature', 'springer_book', etc.)
        **kwargs: Additional arguments for handler initialization

    Returns:
        PublisherHandler instance
    """
    if publisher == 'nature':
        return NatureHandler(**kwargs)
    elif publisher == 'springer_book':
        return SpringerBookHandler(**kwargs)
    elif publisher == 'iop':
        return IOPHandler(**kwargs)
    elif publisher == 'optica':
        return OpticaHandler(**kwargs)
    elif publisher == 'aip':
        return AIPHandler(**kwargs)
    elif publisher == 'cambridge':
        return CambridgeHandler(**kwargs)
    elif publisher == 'oup':
        return OupHandler(**kwargs)
    elif publisher == 'oup_book':
        return OupBookHandler(**kwargs)
    elif publisher == 'mdpi':
        return MDPIHandler(**kwargs)
    elif publisher == 'acm':
        return ACMHandler(**kwargs)
    elif publisher == 'ieee':
        return IEEEHandler(**kwargs)
    elif publisher == 'acs':
        return ACSHandler(**kwargs)
    elif publisher == 'wiley':
        return WileyHandler(**kwargs)
    elif publisher == 'spie':
        return SPIEHandler(**kwargs)
    elif publisher == 'opticsjournal':
        return OpticsJournalHandler(**kwargs)
    elif publisher == 'researching':
        return ResearchingHandler(**kwargs)
    elif publisher == 'uchicago':
        return UChicagoHandler(**kwargs)
    elif publisher == 'edp':
        return EDPHandler(**kwargs)
    elif publisher == 'worldscientific':
        return WorldScientificHandler(**kwargs)
    elif publisher == 'science':
        return ScienceHandler(**kwargs)
    elif publisher == 'sciencedirect':
        return ScienceDirectHandler(**kwargs)
    elif publisher == 'aps':
        return APSHandler(**kwargs)
    elif publisher == 'jstage':
        return JStageHandler(**kwargs)
    elif publisher == 'rcsi':
        return RCSIHandler(**kwargs)
    elif publisher == 'pnas':
        return PNASHandler(**kwargs)
    elif publisher == 'iphy':
        return IPhyHandler(**kwargs)
    elif publisher == 'tandf':
        return TandFHandler(**kwargs)
    elif publisher == 'ufn':
        return UFNHandler(**kwargs)
    elif publisher == 'arxiv':
        # ArXiv uses APS-like handler
        kwargs.setdefault('journal_prefix', 'arxiv')
        return APSHandler(**kwargs)
    else:
        # Default to oup handler for unknown
        return OupHandler(**kwargs)


async def extract_metadata_multi_publisher(page, publisher: str = None) -> dict:
    """
    Extract metadata using appropriate publisher handler

    Automatically detects publisher if not specified

    Args:
        page: Playwright page object
        publisher: Publisher name (auto-detect if None)

    Returns:
        Dictionary with extracted metadata
    """
    # Auto-detect if not specified
    if not publisher:
        publisher = detect_publisher_from_url(page.url)

    # Get appropriate handler
    handler = get_publisher_handler(publisher)

    # Extract metadata using handler
    metadata = await handler.extract_metadata(page)

    return metadata, handler, publisher


__all__ = [
    'detect_publisher_from_url',
    'get_publisher_handler',
    'extract_metadata_multi_publisher'
]
