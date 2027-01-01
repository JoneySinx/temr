"""Shared actor and post directory pages and search results."""

from web.assets import tag
from web.catalog_cards import render_catalog_card
from web.catalog_search import CATALOG_PAGE_SIZE, catalog_filter, catalog_page
from web.controls import VIEW_SWITCH, search_field, select_filter
from web.http import api_error, fast_json_response
from web.identity import require_session
from web.ui import DEFAULT_CATALOG_MODE, NAV_MENU, _nav_icon, build_page, flash_message


def catalog_controls(prefix, categories, placeholder):
    profiles = prefix == 'dir'
    tab = 'actors' if profiles else 'posts'
    icon, title = next((icon, label) for key, _, icon, label in NAV_MENU if key == tab)
    actions = ('<a class="primary" href="/admin/create_actor">+ Create Profile</a>' if profiles else
               '<a href="/admin/bulk_posts">Group posts</a><a class="primary" href="/admin/create_post">+ Create</a>')
    category = select_filter('category', 'Category', categories)
    field = search_field(prefix + '_q', prefix + 'SearchRow', prefix + '_clear', placeholder)
    return f'''{tag("directory.css")}
    <header class="catalog-head {tab}">
        <h1>{_nav_icon(icon)}{title}</h1>
        <div class="catalog-actions">{actions}</div>
    </header>
    <div class="search-box media-tools" id="{prefix}_controls" role="search">
        {field}{category}{VIEW_SWITCH}
    </div>'''


def catalog_navigation(prefix, has_next):
    return f'''<div class="pg-bar" id="{prefix}_pg_box" style="display:none;">
        <button class="pg-btn" id="{prefix}_pBtn" disabled>Previous</button>
        <span class="pg-info" id="{prefix}_pgInfo">Page 1</span>
        <button class="pg-btn" id="{prefix}_nBtn">Next</button>
    </div>
    {_DIRECTORY_JS}<script>
    initCatalog('{prefix}',{CATALOG_PAGE_SIZE},{str(has_next).lower()},'{DEFAULT_CATALOG_MODE}');
    </script>'''


_DIRECTORY_JS = tag("directory.js")


def _cards(docs, kind):
    cards = "".join(render_catalog_card(doc, kind) for doc in docs)
    noun = "profiles" if kind == "actor" else "posts"
    return cards or f'<div class="empty">No {noun} found.</div>'


async def directory(req, collection, kind):
    role, _ = await require_session(req)
    profiles = kind == "actor"
    tab, prefix = ("actors", "dir") if profiles else ("posts", "post")
    if req.path.startswith("/api/"):
        category = req.query.get("cat" if profiles else "category", "").strip()
        query = catalog_filter(req.query.get("q", "").strip(), category, kind=kind, admin=True)
        try:
            docs, more = await catalog_page(collection, query, req.query.get("offset", 0), kind=kind)
        except Exception:
            return api_error("Search temporarily unavailable.", 503)
        return fast_json_response({"html": _cards(docs, kind), "has_next": more})

    docs, more = await catalog_page(collection, {}, kind=kind)
    categories = ([("all", "All categories"), ("actor", "Actor"), ("app", "App"), ("website", "Website")]
                  if profiles else [("All", "All categories"), ("Movies", "Movies"), ("Web Series", "Web Series"),
                                    ("App Video", "App Video"), ("Porn", "Porn"), ("Uncategorized", "Uncategorized"),
                                    ("__needs_details", "Needs details")])
    placeholder = "Search names or tags" if profiles else "Search posts or tags"
    body = f'''<main class="list-page">{catalog_controls(prefix, categories, placeholder)}
    <div id="{prefix}_grid_container" class="dir-grid"></div>
    <template id="{prefix}Initial">{_cards(docs, kind)}</template>
    {catalog_navigation(prefix, more)}</main>'''
    return build_page(tab.title() + " - YourX", flash_message(req) + body, "", tab, role)
