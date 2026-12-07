"""Replace a `{{ child_pills }}` marker with a pill per first-level child page, showing its icon, title and description.

Shared by every properdocs site (policies/docs.md): kept in rhizomatics/hq admin/templates/properdocs/ and copied
into each repo by sync-admin, so change it there, not here.
"""

from __future__ import annotations

import re
from html import escape
from typing import TYPE_CHECKING

from properdocs.structure.nav import Section
from properdocs.structure.pages import Page
from properdocs.utils.meta import get_data

if TYPE_CHECKING:
    from properdocs.config.defaults import ProperDocsConfig

MARKER = re.compile(r"(<p>)?\{\{\s*child_pills\s*\}\}(</p>)?")


def _icon(name: str, config: ProperDocsConfig) -> str:
    # same `icon` front matter and .icons lookup the theme uses for nav icons
    env = config.theme.get_env()
    return env.get_template(f".icons/{name}.svg").render() if name and env.loader else ""


def _pill(child: Page, page: Page, config: ProperDocsConfig) -> str:
    # the page's own front matter, whole: the meta-descriptions plugin fills page.meta from the first paragraph
    # of pages without a description
    description = str(get_data(child.file.content_string)[1].get("description") or "")
    return (
        f'<a class="child-pill" href="{escape(child.file.url_relative_to(page.file))}">'
        f"{_icon(child.meta.get('icon', ''), config)}"
        f"<div><strong>{escape(child.title or '')}</strong>"
        f"{f'<span>{escape(description)}</span>' if description else ''}</div></a>"
    )


def on_post_page(output: str, page: Page, config: ProperDocsConfig) -> str:
    # runs after every page is read, so the children's front matter is available
    if not page.parent or not MARKER.search(output):
        return output
    children: list[Page] = []
    for item in page.parent.children:
        # a subsection is represented by its index page
        child = (
            next((c for c in item.children if isinstance(c, Page) and c.is_index), None) if isinstance(item, Section) else item
        )
        if isinstance(child, Page) and child is not page:
            children.append(child)
    pills = "".join(_pill(child, page, config) for child in children)
    return MARKER.sub(f'<div class="child-pills">{pills}</div>', output, count=1)
