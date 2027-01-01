from temr.web.resources import read_template
import asyncio
from aiohttp import web
from temr.web.web_assets import build_page, get_auth
from temr.database.ia_filterdb import (
    db_count_documents,
    get_directory_counts,
    get_post_category_counts,
    get_saved_group_counts,
    recycle_file_count,
)
from temr.database.users_chats_db import db as user_db

stats_routes = web.RouteTableDef()

_STATS_CSS = read_template("stats.html")

_STATS_JS = read_template("stats_routes-stats_js.js")

_ICON = {
    "refresh": '<path d="M20 7v5h-5"/><path d="M4 17v-5h5"/><path d="M5.5 9a7 7 0 0 1 12-2L20 12M4 12l2.5 5a7 7 0 0 0 12-2"/>',
    "database": '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v7c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12v7c0 1.7 3.6 3 8 3s8-1.3 8-3v-7"/>',
    "groups": '<rect x="3" y="4" width="8" height="7" rx="1"/><rect x="13" y="4" width="8" height="7" rx="1"/><rect x="3" y="13" width="8" height="7" rx="1"/><rect x="13" y="13" width="8" height="7" rx="1"/>',
    "people": '<circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2"/><path d="M16 5a3 3 0 0 1 0 6M17 14a5 5 0 0 1 4 5v1"/>',
    "directory": '<rect x="4" y="3" width="16" height="18" rx="2"/><circle cx="12" cy="9" r="2.5"/><path d="M7.5 17c.8-2.7 8.2-2.7 9 0"/>',
    "posts": '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
    "storage": '<path d="M5 4h14l2 7v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-8z"/><path d="M3 11h18M7 16h.01M11 16h.01"/>',
    "play": '<circle cx="12" cy="12" r="9"/><path d="M10 8l6 4-6 4z"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/>',
}


def _icon(name):
    return f'<svg viewBox="0 0 24 24" aria-hidden="true">{_ICON[name]}</svg>'


def _stat_card(
    name, icon, colour, total, caption, pct, rows, *, card_id="", total_id=""
):
    def ident(value):
        return f' id="{value}"' if value else ""

    def number(value):
        return f"{value:,}" if isinstance(value, int) else value

    details = "".join(
        f'<div class="collection-meta"><span>{label}</span><strong{ident(key)}>{number(value)}</strong></div>'
        for label, value, key in rows
    )
    return f'''<article class="stats-card collection-card {colour}"{ident(card_id)}>
      <div class="card-top"><div class="card-title"><span class="stat-icon">{_icon(icon)}</span><h3>{name}</h3></div></div>
      <div class="collection-number"{ident(total_id)}>{number(total)}</div><div class="card-caption">{caption}</div>
      <div class="meter" aria-hidden="true"><span style="width:{max(0, min(100, pct))}%"></span></div>
      {details}
    </article>'''


def _collection_card(name, count, thumbs, pct, colour, badge=None):
    return _stat_card(
        name,
        "database",
        colour,
        count,
        badge or f"{pct:g}% of files",
        pct,
        [("Thumbnails", thumbs, "")],
    )


async def _get_total_plays():
    stats_doc = await user_db.settings.find_one(
        {"id": "global_stream_stats"}, {"total_web_plays": 1}
    )
    return stats_doc.get("total_web_plays", 0) if stats_doc else 0


@stats_routes.get("/stats")
async def stats(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.HTTPFound("/dashboard")

    default_s = {
        "total": 0,
        "primary": 0,
        "cloud": 0,
        "archive": 0,
        "master": 0,
        "primary_thumb": 0,
        "cloud_thumb": 0,
        "archive_thumb": 0,
        "master_thumb": 0,
        "total_thumb": 0,
    }

    async def _safe(coro, default):
        try:
            return await coro
        except Exception:
            return default

    (
        s,
        users,
        total_plays,
        logged_in_today,
        (tot_dir, act_dir, app_dir, web_dir),
        post_stats,
        group_stats,
        deleted,
    ) = await asyncio.gather(
        _safe(db_count_documents(), default_s),
        _safe(user_db.total_users_count(), 0),
        _safe(_get_total_plays(), 0),
        _safe(user_db.get_today_logged_in_users_count(), 0),
        _safe(get_directory_counts(), (0, 0, 0, 0)),
        _safe(get_post_category_counts(), (0, 0, 0, 0, 0)),
        _safe(get_saved_group_counts(), None),
        _safe(recycle_file_count(), None),
    )
    if not isinstance(s, dict):
        s = default_s
    post_total, post_movies, post_webseries, post_appvid, post_porn = post_stats
    post_other = post_total - post_movies - post_webseries - post_appvid - post_porn
    p_tot, c_tot, a_tot = s.get("primary", 0), s.get("cloud", 0), s.get("archive", 0)
    grand_total = s.get("total", 0)
    divisor = grand_total or 1
    p_pct, c_pct, a_pct = (round(n / divisor * 100, 1) for n in (p_tot, c_tot, a_tot))
    m_tot = s.get("master", 0)
    m_pct = int(m_tot / divisor * 100) if grand_total else 0

    def group_count_markup(key, delay):
        if group_stats is None:
            return "—" if key != "total" else "Unavailable"
        count = group_stats[key]
        return f'<span data-count="{count}" data-delay="{delay}">{count:,}</span>'

    bin_count = f"{deleted:,}" if deleted is not None else "Unavailable"

    def share(part, total):
        return round(100 * part / total, 1) if total else 0

    quality_pct = (
        share(group_stats["quality"], group_stats["total"]) if group_stats else 0
    )
    thumb_pct = share(s.get("total_thumb", 0), grand_total)
    active_pct = share(logged_in_today, users)
    actor_pct = share(act_dir, tot_dir)
    categorized_pct = share(post_total - post_other, post_total)
    post_rows = [
        ("Movies", post_movies, ""),
        ("Web Series", post_webseries, ""),
        ("App Video", post_appvid, ""),
        ("Porn", post_porn, ""),
    ]
    if post_other > 0:
        post_rows.append(("Other / Uncategorized", post_other, ""))
    community = "".join(
        [
            _stat_card(
                "Saved Groups · Total",
                "groups",
                "dist-master",
                group_count_markup("total", 0),
                f"{quality_pct:g}% quality groups"
                if group_stats
                else "Counts unavailable",
                quality_pct,
                [
                    (
                        "Quality Groups",
                        group_count_markup("quality", 0),
                        "saved-quality-count",
                    ),
                    (
                        "Series Groups",
                        group_count_markup("series", 0),
                        "saved-series-count",
                    ),
                ],
                card_id="saved-group-stats",
                total_id="saved-group-total",
            ),
            _stat_card(
                "System subscribers",
                "people",
                "dist-primary",
                users,
                f"{active_pct:g}% logged in today",
                active_pct,
                [("Logged in today", logged_in_today, "")],
            ),
            _stat_card(
                "Directory profiles",
                "directory",
                "dist-cloud",
                tot_dir,
                f"{actor_pct:g}% actors",
                actor_pct,
                [
                    ("Actors", act_dir, ""),
                    ("Apps", app_dir, ""),
                    ("Websites", web_dir, ""),
                ],
            ),
            _stat_card(
                "Content posts",
                "posts",
                "dist-archive",
                post_total,
                f"{categorized_pct:g}% categorized",
                categorized_pct,
                post_rows,
            ),
        ]
    )
    body = f"""{_STATS_CSS}<main class="stats-page">
  <header class="stats-head">
    <div><div class="stats-eyebrow">Admin workspace</div><h1>Database overview</h1></div>
    <a href="/stats" aria-label="Refresh" class="stats-refresh">{
        _icon("refresh")
    } Refresh</a>
  </header>

  <section class="overview-panel" aria-label="File overview">
    <div class="overview-main"><div class="overview-label">Total Files</div><div class="overview-value">{
        grand_total:,}</div><div class="overview-note">Source copies · Master counted separately</div></div>
    <div class="overview-side">
      <div class="distribution-ring{
        " is-empty" if not grand_total else ""
    }" aria-hidden="true" style="--p:{100 * p_tot / divisor:.3f}%;--pc:{
        100 * (p_tot + c_tot) / divisor:.3f}%"><span>{_icon("database")}</span></div>
      <div class="distribution-legend"><div class="legend-item"><div class="legend-label"><span class="legend-dot dist-primary"></span>Primary</div><div class="legend-value">{
        p_pct:g}%</div></div><div class="legend-item"><div class="legend-label"><span class="legend-dot dist-cloud"></span>Cloud</div><div class="legend-value">{
        c_pct:g}%</div></div><div class="legend-item"><div class="legend-label"><span class="legend-dot dist-archive"></span>Archive</div><div class="legend-value">{
        a_pct:g}%</div></div></div>
    </div>
  </section>

  <section aria-labelledby="collections-title"><div class="section-heading"><h2 id="collections-title">File collections</h2></div>
    <div class="collection-grid">{
        _collection_card(
            "Master",
            m_tot,
            s.get("master_thumb", 0),
            m_pct,
            "dist-master",
            "Unique files",
        )
    }{
        _collection_card(
            "Primary", p_tot, s.get("primary_thumb", 0), p_pct, "dist-primary"
        )
    }{_collection_card("Cloud", c_tot, s.get("cloud_thumb", 0), c_pct, "dist-cloud")}{
        _collection_card(
            "Archive", a_tot, s.get("archive_thumb", 0), a_pct, "dist-archive"
        )
    }</div>
    <aside class="stats-card bin-summary" aria-label="Recycle Bin">
      <div><b>🗑️ Recycle Bin</b><small>Deleted files · Excluded from Total Files</small></div>
      <strong id="recycle-bin-count">{bin_count}</strong>
      <a class="stats-refresh" href="/admin/recycle">Open bin →</a>
    </aside>
  </section>

  <section aria-labelledby="content-title"><div class="section-heading"><h2 id="content-title">Content &amp; community</h2></div>
    <div class="collection-grid community-grid">{community}</div>
    <aside class="stats-card group-scan" aria-labelledby="auto-group-title">
      <h3 id="auto-group-title">Automatic grouping</h3>
      <p class="detail-description">Scan Master for matching titles. Quality groups match episode and duration. Series groups combine distinct episodes. Existing groups stay intact. Large scans may take several minutes.</p>
      <button class="cache-btn" id="group-rescan" type="button" disabled>Checking scan…</button>
      <div class="cache-status" id="group-scan-status" role="status" aria-live="polite">Checking scan status…</div>
    </aside>
  </section>

  <section aria-labelledby="tools-title"><div class="section-heading"><h2 id="tools-title">Storage &amp; maintenance</h2></div>
    <div class="collection-grid operations-grid">
      <article class="stats-card collection-card operation-card dist-primary">
        <div class="card-title"><span class="stat-icon">{
        _icon("storage")
    }</span><h3>Database storage</h3></div>
        <div class="collection-number" id="db-used-val" aria-live="polite">Loading…</div>
        <div class="operation-line"><span>Used storage</span><strong id="db-pct-val">—</strong></div>
        <div class="meter" aria-hidden="true"><div class="meter-fill" id="db-prog-bar"></div></div>
        <div class="operation-line"><span>Free tier reference</span><strong id="db-limit-val">512.0 MB</strong></div>
        <button type="button" class="storage-retry" id="storage-retry">Retry storage check</button>
      </article>
      {
        _stat_card(
            "Thumbnail records",
            "image",
            "dist-master",
            s.get("total_thumb", 0),
            f"{thumb_pct:g}% of source files",
            thumb_pct,
            [("Source files", grand_total, "")],
        )
    }
      <article class="stats-card collection-card operation-card dist-cloud">
        <div class="card-title"><span class="stat-icon">{
        _icon("play")
    }</span><h3>Video stream plays</h3></div>
        <div class="collection-number">{
        total_plays:,}</div><div class="card-caption">All-time web plays</div>
      </article>
      <article class="stats-card collection-card operation-card dist-archive">
        <div class="card-title"><span class="stat-icon">{
        _icon("refresh")
    }</span><h3>RAM cache</h3></div>
        <p class="detail-description">Clear cached thumbnails and search results from memory.</p>
        <button class="cache-btn" id="flushBtn" type="button" onclick="triggerCacheFlush()">Clear RAM cache</button>
        <div class="cache-status" id="flush-status" role="status" aria-live="polite"></div>
      </article>
    </div>
  </section>
  <p class="stats-footnote">File and thumbnail counts may be cached for up to a minute. Group counts include legacy records.</p>
</main>{_STATS_JS}"""
    return build_page("Stats - YourX", body, "", "stats", role)
