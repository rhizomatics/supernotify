"""Mark each link that leaves the site with the `external` class, which shared.css shows with an icon before it.

Absolute links back to the site itself (under `site_url`) aren't marked: README.md is written with them so its links
work on GitHub too, and on the site they go nowhere else. Links around an image only, such as shields, aren't marked.

Shared by every properdocs site (policies/docs.md): kept in rhizomatics/hq admin/templates/properdocs/ and copied
into each repo by sync-admin, so change it there, not here.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from properdocs.config.defaults import ProperDocsConfig
    from properdocs.structure.files import Files
    from properdocs.structure.pages import Page

LINK = re.compile(r"<a\s([^>]*)>(.*?)</a>", re.DOTALL)
HREF = re.compile(r'\bhref="([^"]*)"')
CLASS = re.compile(r'\bclass="([^"]*)"')
TAG = re.compile(r"<[^>]+>")


def _leaves(href: str, site_host: str, site_path: str) -> bool:
    url = urlsplit(href)
    if url.scheme not in ("http", "https"):
        return False  # relative, an anchor, mailto: and the like
    if site_host and (url.hostname or "") == site_host:
        return not (url.path or "/").startswith(site_path)
    return True


def on_page_content(html: str, page: Page, config: ProperDocsConfig, files: Files) -> str:
    site = urlsplit(config.site_url or "")
    site_host = site.hostname or ""
    site_path = site.path or "/"

    def mark(link: re.Match[str]) -> str:
        attrs, inner = link.group(1), link.group(2)
        href = HREF.search(attrs)
        if not href or not _leaves(href.group(1), site_host, site_path) or not TAG.sub("", inner).strip():
            return link.group(0)
        if CLASS.search(attrs):
            attrs = CLASS.sub(lambda c: f'class="{c.group(1)} external"', attrs, count=1)
        else:
            attrs += ' class="external"'
        return f"<a {attrs}>{inner}</a>"

    return LINK.sub(mark, html)
