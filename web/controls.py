"""The library, actor videos and Telegram share the same media controls."""
from html import escape


def search_field(field, wrapper, clear, label):
    label = escape(label)
    return f'''<div class="search-wrap" id="{wrapper}">
        <input class="search-input" id="{field}" type="search" enterkeyhint="search"
               aria-label="{label}" placeholder="{label}" autocomplete="off">
        <button type="button" class="search-clear" id="{clear}" aria-label="Clear search" hidden>×</button>
        <span class="search-spinner" aria-hidden="true"></span>
    </div>'''


def select_filter(key, label, options):
    items = ''.join(f'<option value="{escape(value)}">{escape(title)}</option>' for value, title in options)
    return f'<label class="media-select"><select name="{key}" aria-label="{label}">{items}</select></label>'


def pager(box, prefix=""):
    return f'''<nav class="pagination" id="{box}" aria-label="Results" style="display:none">
        <button class="pg-btn" id="{prefix}pBtn" onclick="prev()" disabled>Previous</button>
        <span class="pg-info" id="{prefix}pgInfo" aria-live="polite">Page 1</span>
        <button class="pg-btn" id="{prefix}nBtn" onclick="next()">Next</button>
    </nav>'''


VIEW_SWITCH = '''<div class="view-switch" role="group" aria-label="View mode">
            <button type="button" data-mode="none" title="Text" aria-label="Text view">
              <svg viewBox="0 0 24 24"><path d="M8 5h13M8 12h13M8 19h13M3 5h.5M3 12h.5M3 19h.5"/></svg>
            </button>
            <button type="button" data-mode="tg" title="Poster" aria-label="Poster view">
              <svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="3"/>
              <path d="m3 17 5-5 4 4 4-5 5 6"/><circle cx="9" cy="8" r="1"/></svg>
            </button>
        </div>'''
SOURCE_FILTER = select_filter("source", "Source", [
    ("all", "All sources"), ("primary", "Primary"), ("cloud", "Cloud"), ("archive", "Archive")])


def media_panel(view="home"):
    actor = view == "actor"
    mini = view == "mini"
    query = (search_field("actor_movie_q", "actMovieWrap", "actMovieClear", "Search this profile")
             if actor else search_field("q", "qWrap", "miniClear" if mini else "qClear", "Search titles, people or genres"))
    groups = "" if mini else select_filter("group", "Group filter", [
        ("all", "All files"), ("group", "Grouped"), ("single", "Ungrouped")])
    source = SOURCE_FILTER
    controls = f'''<div class="media-tools search-box" role="search" data-view="{view}">
        {query}{groups}{source}
        {VIEW_SWITCH}
    </div>'''
    if mini:
        return controls
    grid = "actor_video_results" if actor else "results"
    pages = pager("actor_page_box", "actor_") if actor else pager("pageBox")
    return controls + f'<div id="{grid}" class="res-grid" aria-label="Videos"></div>' + pages
