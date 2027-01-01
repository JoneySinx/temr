from temr.web.resources import read_template

"""Shared profile and post directory controls. Card markup stays in catalog_cards."""
from html import escape

from temr.web.catalog_search import CATALOG_PAGE_SIZE
from temr.web.web_assets import DEFAULT_CATALOG_MODE, DIRECTORY_CSS, NAV_MENU, _nav_icon


def _menu(prefix, kind, choices):
    name = f"{prefix}_{kind}"
    label = "Category" if kind == "cat" else "View"
    items = "".join(
        f'<button type="button" class="cdd-item" data-val="{escape(key)}">{escape(label)}</button>'
        for key, label in choices
    )
    return (
        f'<div class="cdd-wrap" data-filter="{kind}">'
        f'<button type="button" class="catalog-toggle" aria-expanded="false" aria-controls="{name}_menu">'
        f'<span class="filter-label">{label}:</span><span class="filter-value" id="{name}_lbl"></span> <span class="cdd-arrow" aria-hidden="true">▼</span></button>'
        f'<div class="cdd-menu" id="{name}_menu">{items}</div></div>'
    )


def catalog_controls(prefix, categories, placeholder, admin):
    profiles = prefix == "dir"
    tab = "actors" if profiles else "posts"
    icon, title = next((icon, label) for key, _, icon, label in NAV_MENU if key == tab)
    actions = ""
    if admin:
        if profiles:
            actions = (
                '<a class="primary" href="/admin/create_actor">+ Create Profile</a>'
            )
        else:
            actions = (
                '<a href="/admin/bulk_posts">Group posts</a>'
                '<a class="primary" href="/admin/create_post">+ Create</a>'
            )
    category = _menu(prefix, "cat", categories)
    mode = _menu(
        prefix,
        "mode" if prefix == "dir" else "view",
        [("poster", "🖼️ Poster"), ("text", "📄 Text")],
    )
    return f'''{DIRECTORY_CSS}
    <header class="catalog-head {tab}">
        <h1>{_nav_icon(icon)}{title}</h1>
        <div class="catalog-actions">{actions}</div>
    </header>
    <div class="search-box list-search catalog-search" id="{prefix}_controls">
        <div class="search-wrap" id="{prefix}SearchRow">
            <input type="search" id="{prefix}_q" aria-label="{escape(placeholder)}" class="search-input" placeholder="{escape(placeholder)}">
            <button type="button" class="search-clear" id="{prefix}_clear" aria-label="Clear search" hidden>×</button>
            <span class="search-spinner" id="{prefix}Spinner"></span>
        </div>
        <div class="s-row-2">{category}{mode}</div>
    </div>'''


def catalog_navigation(prefix, has_next):
    return f'''<div class="pg-bar" id="{prefix}_pg_box" style="display:none;">
        <button class="pg-btn" id="{prefix}_pBtn" disabled>Previous</button>
        <span class="pg-info" id="{prefix}_pgInfo">Page 1</span>
        <button class="pg-btn" id="{prefix}_nBtn">Next</button>
    </div>
    <script>{_DIRECTORY_JS}
    initCatalog('{prefix}',{CATALOG_PAGE_SIZE},{str(has_next).lower()},'{DEFAULT_CATALOG_MODE}');
    </script>'''


_DIRECTORY_JS = read_template("directory.js")
