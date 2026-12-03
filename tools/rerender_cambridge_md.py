#!/usr/bin/env python3
"""Re-render the Abstract and Article Text of Cambridge paper.md files from
the html/page_raw.html already on disk -- no network.

Only those two sections are rebuilt; everything else in the md (title block,
supplemental list, the Crossref references the live run merged in) is kept
byte for byte, because the local HTML cannot reproduce it.

Body images that the live run downloaded are pointed at the local file, as
the live run does: Cambridge figure files are named after the URL's last path
segment with ':' turned into '-'.

Usage::

    python tools/rerender_cambridge_md.py DIR [DIR ...]      # paper dirs, or
    python tools/rerender_cambridge_md.py --root ROOT        # every dir under ROOT
    add --dry-run to report without writing
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

with contextlib.redirect_stdout(io.StringIO()):
    from publisher.cambridge import CambridgeHandler  # noqa: E402

_IMG_RE = re.compile(r'(!\[[^\]]*\]\()([^)\s]+)(\))')


def _section(md: str, heading: str) -> str:
    """The text under '## heading' up to the next '---' rule (or the end)."""
    m = re.search(rf'^## {re.escape(heading)}\n\n(.*?)(?=\n---\n|\Z)', md, re.S | re.M)
    return m.group(1).rstrip('\n') if m else ''


def _localise(text: str, paper_dir: Path) -> str:
    def repl(m):
        url = m.group(2)
        name = unquote(urlsplit(url).path).rsplit('/', 1)[-1].replace(':', '-')
        return m.group(1) + name + m.group(3) if name and (paper_dir / name).is_file() else m.group(0)
    return _IMG_RE.sub(repl, text)


def _replace(md: str, heading: str, new: str) -> str:
    """Replace, insert (before Article Text) or drop the section *heading*."""
    pat = re.compile(rf'---\n\n## {re.escape(heading)}\n\n.*?(?=\n---\n|\Z)', re.S)
    block = f'---\n\n## {heading}\n\n{new}\n' if new else ''
    if pat.search(md):
        if block:
            return pat.sub(lambda _: block, md, count=1)
        return re.sub(rf'---\n\n## {re.escape(heading)}\n\n.*?\n(?=---\n)', '', md, count=1, flags=re.S)
    if block and heading == 'Abstract' and '---\n\n## Article Text' in md:
        return md.replace('---\n\n## Article Text', block + '\n---\n\n## Article Text', 1)
    return md


async def rerender(paper_dir: Path) -> tuple[str, str, str]:
    md_path = paper_dir / 'paper.md'
    raw = paper_dir / 'html' / 'page_raw.html'
    if not (md_path.is_file() and raw.is_file()):
        return 'skip', '', ''
    old = md_path.read_text(encoding='utf-8')
    html = raw.read_text(encoding='utf-8', errors='replace')
    # ⚠️ An ingest bucket named "cambridge" can hold another publisher's page
    # (a T&F Mathematical Gazette review was in one); its md was not written
    # by this handler, and rewriting its sections would damage it.
    if 'www.cambridge.org/core' not in html and 'content="Cambridge' not in html:
        return 'skip', '', ''

    handler = CambridgeHandler()
    handler._raw_server_html = html
    with contextlib.redirect_stdout(io.StringIO()):
        metadata = await handler.extract_metadata(None)
        fresh = handler.convert_to_markdown(metadata, html)

    new = old
    for heading in ('Abstract', 'Article Text'):
        new = _replace(new, heading, _localise(_section(fresh, heading), paper_dir))
    return ('same' if new == old else 'changed'), old, new


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('dirs', nargs='*', type=Path)
    ap.add_argument('--root', type=Path)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()
    dirs = list(args.dirs)
    if args.root:
        dirs += sorted(p for p in args.root.iterdir() if p.is_dir())
    counts = {'skip': 0, 'same': 0, 'changed': 0}
    for d in dirs:
        status, old, new = asyncio.run(rerender(d))
        counts[status] += 1
        if status == 'changed':
            print(f"✎ {len(old.splitlines())} → {len(new.splitlines())} 行  {d.name}")
            if not args.dry_run:
                (d / 'paper.md').write_text(new, encoding='utf-8')
    print(f"改动 {counts['changed']}，不变 {counts['same']}，跳过 {counts['skip']}"
          + ('（dry-run，未写盘）' if args.dry_run else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
