import asyncio
from aiohttp import web
from web.web_assets import build_page, get_auth
from database.ia_filterdb import (
    db_count_documents, get_directory_counts, get_post_category_counts,
    get_saved_group_counts, recycle_file_count,
)
from database.users_chats_db import db as user_db

stats_routes = web.RouteTableDef()

_STATS_CSS = """<style>
 
.stats-page{margin:auto;padding:26px clamp(12px,4vw,40px) 52px;color:var(--text);font-variant-numeric:tabular-nums}
.stats-page *{box-sizing:border-box;min-width:0}
.stats-page :is(h1,h2,h3,h4,p){margin:0;line-height:1.25;letter-spacing:-.02em}
.stats-page svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.stats-head,.card-top,.card-title,.operation-line,.collection-meta,.legend-item,.legend-label,.bin-summary{display:flex;align-items:center;justify-content:space-between;gap:8px}
.stats-head{margin-bottom:18px}.stats-head h1{font-size:clamp(21px,4vw,32px)}
.stats-eyebrow{color:var(--brand-ink);font-size:11px;font-weight:800;letter-spacing:.14em;text-transform:uppercase;margin-bottom:5px}
.stats-page :is(button,.stats-refresh){display:inline-flex;align-items:center;justify-content:center;gap:7px;min-height:42px;padding:9px 14px;font-family:inherit;font-size:13px;font-weight:700;border:1px solid var(--border);border-radius:12px;text-decoration:none;background:var(--card);color:var(--text);cursor:pointer;flex-shrink:0}
.stats-page :is(button,a):hover{border-color:var(--brand-ink)}
.stats-page :focus-visible{outline:3px solid var(--brand-ink);outline-offset:2px}
.overview-panel{display:grid;grid-template-columns:1fr 1fr;align-items:center;gap:24px;padding:clamp(18px,3vw,32px);border-radius:22px;background:radial-gradient(ellipse at top left,var(--brand-soft),transparent 65%),var(--card);color:var(--text);border:1px solid var(--border);box-shadow:var(--surface-shadow)}
.overview-label{font-size:14px;font-weight:700}
.overview-value{font-size:clamp(36px,6vw,58px);letter-spacing:-.05em;font-weight:800;line-height:1.2;overflow-wrap:anywhere}
.overview-note{color:var(--muted);font-size:13px;margin-top:5px}
.overview-side{display:flex;align-items:center;gap:clamp(16px,3vw,32px)}
.distribution-ring{--diameter:clamp(94px,12vw,142px);width:var(--diameter);height:var(--diameter);border-radius:50%;display:grid;place-items:center;flex:none;background:conic-gradient(var(--source-primary) var(--p),var(--source-cloud) var(--p) var(--pc),var(--source-archive) var(--pc))}
.distribution-ring.is-empty{background:var(--border)}
.distribution-ring span{width:78%;height:78%;border-radius:50%;background:var(--bg2);display:grid;place-items:center;color:var(--brand-ink)}
.distribution-ring svg{width:34%;height:34%}
.distribution-legend{flex:1;display:grid;gap:10px;font-size:13px}
.legend-label{justify-content:start;color:var(--text)}.legend-value{font-weight:800}
.legend-dot{width:9px;height:9px;border-radius:50%;background:var(--tone)}
.dist-primary{--tone:var(--source-primary)}.dist-cloud{--tone:var(--source-cloud)}.dist-archive{--tone:var(--source-archive)}.dist-master{--tone:var(--brand-ink)}
.section-heading{margin:26px 0 12px}.section-heading h2{font-size:20px}
.collection-grid{display:grid;gap:14px;grid-template-columns:repeat(4,minmax(0,1fr))}
.stats-card{border:1px solid var(--border);background:var(--card);padding:18px;border-radius:18px;box-shadow:0 4px 14px #090d1806;overflow-wrap:anywhere}
.collection-card{background:linear-gradient(140deg,color-mix(in srgb,var(--tone) 10%,transparent),transparent 60%),var(--card)}
.card-title{justify-content:start}.card-title h3{font-size:15px}
.stat-icon{width:34px;height:34px;border-radius:11px;display:grid;place-items:center;background:color-mix(in srgb,var(--tone,var(--accent)) 20%,transparent);flex:none}
.collection-number{font-size:clamp(24px,3vw,32px);line-height:1.2;font-weight:800;letter-spacing:-.04em;margin:13px 0 3px}
.card-caption,.collection-meta,.bin-summary small,.detail-description,.cache-status,.operation-line,.stats-footnote{font-size:12px;line-height:1.5;color:var(--muted)}
.collection-meta strong,.operation-line strong{color:var(--text)}
.meter{height:6px;background:var(--bg3);overflow:hidden;border-radius:8px;margin:13px 0}
.meter span,.meter-fill{display:block;height:100%;border-radius:inherit;background:var(--tone,var(--accent))}
.bin-summary{margin-top:12px;padding:14px 18px;flex-wrap:wrap}.bin-summary small{display:block}.bin-summary strong{font-size:21px;margin-left:auto}
.stats-page .bin-summary a{background:var(--bg3);margin-left:8px}
.community-grid .collection-meta+.collection-meta{margin-top:6px}
.community-grid .card-title{min-height:38px}
.community-grid .collection-meta{gap:3px 8px;flex-wrap:wrap}
.group-scan{margin-top:14px;display:grid;grid-template-columns:1fr auto;gap:6px 20px;align-items:center}
.group-scan button{grid-area:1/2/4/3}
.group-scan .cache-status{font-weight:700;color:var(--text)}
.operations-grid .card-title{min-height:38px}
.operation-card{display:flex;flex-direction:column}
.operation-card .card-caption{margin-bottom:6px}
.operation-card .meter{margin:10px 0}
.operation-card .cache-status{margin-top:8px}
.operation-card .storage-retry{margin-top:12px}
.operation-card .detail-description{margin:14px 0}
.meter-fill{width:0;background:var(--source-primary)}.storage-warning{color:var(--brand-ink)}
.operation-card:has(.storage-warning) .meter-fill{background:var(--accent)}
.stats-page .storage-retry:not(.visible),.cache-status:empty{display:none}
.stats-page #group-rescan{background:var(--accent);color:white;border:none}
.stats-page #flushBtn{margin-top:auto;background:var(--bg3);color:var(--text)}.stats-page #flushBtn:hover{border-color:var(--tone)}.stats-page button:disabled{opacity:.65;cursor:wait}
.cache-status.error{color:var(--brand-ink)}.stats-footnote{margin-top:16px}
@media(max-width:860px){
.collection-grid{grid-template-columns:repeat(2,minmax(0,1fr))}

}
@media(max-width:650px){
.overview-panel,.operations-grid{grid-template-columns:1fr}
.overview-panel{gap:18px}.overview-side{border-top:1px solid var(--border);padding-top:16px;gap:24px}
.group-scan{grid-template-columns:1fr;gap:10px}.group-scan button{grid-area:auto}
.stats-page #group-rescan{width:100%}.stats-card{padding:15px}
.collection-grid{gap:10px}.collection-card{padding:12px}
.stat-icon{width:26px;height:26px;border-radius:8px}.stat-icon svg{width:16px}
.collection-card h3{font-size:14px}.collection-meta{flex-wrap:wrap;gap:4px}
.bin-summary small{max-width:145px}.stats-page .bin-summary a{margin:0;padding:8px}
}
@media(max-width:390px){
.community-grid .card-title{flex-direction:column;align-items:flex-start;min-height:70px;gap:6px}
.community-grid h3{font-size:13px}
.stats-page .stats-head a{font-size:0;gap:0;padding:10px}
.stats-page .bin-summary a{width:100%}.collection-meta{font-size:11px}
}
</style>"""

_STATS_JS = """<script>
(function(){
  var retry = document.getElementById('storage-retry');
  var value = document.getElementById('db-used-val');
  var bar = document.getElementById('db-prog-bar');
  var pct = document.getElementById('db-pct-val');
  var limit = document.getElementById('db-limit-val');
  var pending = false;
  async function loadDbStats(){
    if(pending)return;
    pending=true;retry.classList.remove('visible');value.textContent='Loading…';
    try{
      var r=await fetch('/api/db_stats');
      var d=await r.json();
      if(!r.ok || !d.used || typeof d.percent !== 'number' || !Number.isFinite(d.percent))throw new Error('Storage unavailable');
      var n=Math.max(0,Math.min(100,Number(d.percent)));
      value.textContent=d.used;limit.textContent=d.total || '512.0 MB';
      pct.textContent=n+'%';bar.style.width=n+'%';
      value.classList.toggle('storage-warning',n>85);pct.classList.toggle('storage-warning',n>85);
    }catch(e){value.textContent='Unavailable';pct.textContent='—';bar.style.width='0%';value.classList.remove('storage-warning');pct.classList.remove('storage-warning');retry.classList.add('visible');}
    finally{pending=false;}
  }
  retry.addEventListener('click',loadDbStats);
  loadDbStats();
})();
(function(){
  var button=document.getElementById('group-rescan'),status=document.getElementById('group-scan-status');
  var timer=null, generation=0;
  function message(text,error){status.textContent=text;status.classList.toggle('error',!!error);}
  function schedule(id,delay){timer=setTimeout(function(){poll(id);},delay);}
  async function poll(id){
    try{
      var r=await fetch('/api/group/scan_status',{cache:'no-store'});
      var s=await r.json();
      if(!r.ok||!s||typeof s.running!=='boolean')throw new Error('Status unavailable');
      if(id!==generation)return;
      if(s.running){
        button.disabled=true;button.textContent='Scanning…';
        message((s.total?'Scan in progress · ':'')+(s.phase==='starting'||!s.phase?'Starting scan':s.phase)+(s.total?' ('+(s.scanned||0)+' / '+s.total+' files)':'…'),false);
        schedule(id,2000);
      }else{
        button.disabled=false;button.textContent='Rescan auto groups';
        if(s.error)message('Scan failed or stopped: '+s.error+'. You can retry.',true);
        else if(s.finished)message('Scan complete: '+(s.created||0)+' groups created, '+(s.added||0)+' files added'+(s.skipped_big?' · '+s.skipped_big+' oversized groups skipped':'')+'. Refresh this page to update counts.',false);
        else message('Ready to scan.',false);
      }
    }catch(e){
      if(id!==generation)return;
      button.disabled=false;button.textContent='Rescan auto groups';
      message('Could not check scan status. Retrying; a running scan will not be started twice.',true);
      schedule(id,5000);
    }
  }
  button.addEventListener('click',async function(){
    if(button.disabled||!await appConfirm('Start scan', 'Scan the Master collection for automatic groups? This may take several minutes.'))return;
    var id=++generation;clearTimeout(timer);button.disabled=true;button.textContent='Starting…';message('Starting scan…',false);
    try{
      var r=await fetch('/api/group/scan_all',{method:'POST'}),d=await r.json().catch(function(){return {};});
      if(!r.ok||d.error||(!d.started&&!d.running))throw new Error(d.error||'Could not start scan');
      if(id!==generation)return;
      message(d.started?'Scan started.':'A scan is already running.',false);
      poll(id);
    }catch(e){
      if(id!==generation)return;
      button.disabled=false;button.textContent='Rescan auto groups';
      message('Could not start scan: '+(e.message||'Please try again')+'. Checking status again shortly.',true);
      schedule(id,5000);
    }
  });
  poll(generation);
})();
async function triggerCacheFlush(){
  var btn=document.getElementById('flushBtn'),status=document.getElementById('flush-status');
  if(btn.disabled)return;
  btn.disabled=true;status.textContent='Clearing cache…';
  try{
    var r=await fetch('/api/flush_cache',{method:'POST'}),d=await r.json().catch(()=>({}));
    if(!r.ok||!d.success||d.error)throw new Error('Cache clear failed');
    status.textContent='Cache cleared successfully.';
  }catch(e){status.textContent='Could not clear cache. Please try again.';}
  finally{btn.disabled=false;}
}
</script>"""

_ICON = {
    'refresh': '<path d="M20 7v5h-5"/><path d="M4 17v-5h5"/><path d="M5.5 9a7 7 0 0 1 12-2L20 12M4 12l2.5 5a7 7 0 0 0 12-2"/>',
    'database': '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v7c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12v7c0 1.7 3.6 3 8 3s8-1.3 8-3v-7"/>',
    'groups': '<rect x="3" y="4" width="8" height="7" rx="1"/><rect x="13" y="4" width="8" height="7" rx="1"/><rect x="3" y="13" width="8" height="7" rx="1"/><rect x="13" y="13" width="8" height="7" rx="1"/>',
    'people': '<circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2"/><path d="M16 5a3 3 0 0 1 0 6M17 14a5 5 0 0 1 4 5v1"/>',
    'directory': '<rect x="4" y="3" width="16" height="18" rx="2"/><circle cx="12" cy="9" r="2.5"/><path d="M7.5 17c.8-2.7 8.2-2.7 9 0"/>',
    'posts': '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
    'storage': '<path d="M5 4h14l2 7v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-8z"/><path d="M3 11h18M7 16h.01M11 16h.01"/>',
    'play': '<circle cx="12" cy="12" r="9"/><path d="M10 8l6 4-6 4z"/>',
    'image': '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/>',
}


def _icon(name):
    return f'<svg viewBox="0 0 24 24" aria-hidden="true">{_ICON[name]}</svg>'


def _stat_card(name, icon, colour, total, caption, pct, rows, *, card_id='', total_id=''):
    def ident(value):
        return f' id="{value}"' if value else ''

    def number(value):
        return f'{value:,}' if isinstance(value, int) else value

    details = ''.join(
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
    return _stat_card(name, 'database', colour, count, badge or f'{pct:g}% of files', pct,
                      [('Thumbnails', thumbs, '')])


async def _get_total_plays():
    stats_doc = await user_db.settings.find_one({"id": "global_stream_stats"}, {"total_web_plays": 1})
    return stats_doc.get("total_web_plays", 0) if stats_doc else 0


@stats_routes.get('/stats')
async def stats(req):
    role, _ = await get_auth(req)
    if role != 'admin':
        return web.HTTPFound('/dashboard')

    default_s = {'total': 0, 'primary': 0, 'cloud': 0, 'archive': 0, 'master': 0,
                 'primary_thumb': 0, 'cloud_thumb': 0, 'archive_thumb': 0, 'master_thumb': 0, 'total_thumb': 0}

    async def _safe(coro, default):
        try:
            return await coro
        except Exception:
            return default

    (s, users, total_plays, logged_in_today,
     (tot_dir, act_dir, app_dir, web_dir), post_stats, group_stats, deleted) = await asyncio.gather(
        _safe(db_count_documents(), default_s),
        _safe(user_db.total_users_count(), 0),
        _safe(_get_total_plays(), 0),
        _safe(user_db.get_today_logged_in_users_count(), 0),
        _safe(get_directory_counts(), (0, 0, 0, 0)), _safe(get_post_category_counts(), (0, 0, 0, 0, 0)),
        _safe(get_saved_group_counts(), None),
        _safe(recycle_file_count(), None),
    )
    if not isinstance(s, dict):
        s = default_s
    post_total, post_movies, post_webseries, post_appvid, post_porn = post_stats
    post_other = post_total - post_movies - post_webseries - post_appvid - post_porn
    p_tot, c_tot, a_tot = s.get('primary', 0), s.get('cloud', 0), s.get('archive', 0)
    grand_total = s.get('total', 0)
    divisor = grand_total or 1
    p_pct, c_pct, a_pct = (round(n / divisor * 100, 1) for n in (p_tot, c_tot, a_tot))
    m_tot = s.get('master', 0)
    m_pct = int(m_tot / divisor * 100) if grand_total else 0

    def group_count_markup(key, delay):
        if group_stats is None:
            return '—' if key != 'total' else 'Unavailable'
        count = group_stats[key]
        return f'<span data-count="{count}" data-delay="{delay}">{count:,}</span>'

    bin_count = f"{deleted:,}" if deleted is not None else "Unavailable"

    def share(part, total):
        return round(100 * part / total, 1) if total else 0

    quality_pct = share(group_stats['quality'], group_stats['total']) if group_stats else 0
    thumb_pct = share(s.get("total_thumb", 0), grand_total)
    active_pct = share(logged_in_today, users)
    actor_pct = share(act_dir, tot_dir)
    categorized_pct = share(post_total - post_other, post_total)
    post_rows = [('Movies', post_movies, ''), ('Web Series', post_webseries, ''),
                 ('App Video', post_appvid, ''), ('Porn', post_porn, '')]
    if post_other > 0:
        post_rows.append(('Other / Uncategorized', post_other, ''))
    community = ''.join([
        _stat_card('Saved Groups · Total', 'groups', 'dist-master', group_count_markup('total', 0),
                   f'{quality_pct:g}% quality groups' if group_stats else 'Counts unavailable', quality_pct,
                   [('Quality Groups', group_count_markup('quality', 0), 'saved-quality-count'),
                    ('Series Groups', group_count_markup('series', 0), 'saved-series-count')],
                   card_id='saved-group-stats', total_id='saved-group-total'),
        _stat_card('System subscribers', 'people', 'dist-primary', users, f'{active_pct:g}% logged in today',
                   active_pct, [('Logged in today', logged_in_today, '')]),
        _stat_card('Directory profiles', 'directory', 'dist-cloud', tot_dir, f'{actor_pct:g}% actors', actor_pct,
                   [('Actors', act_dir, ''), ('Apps', app_dir, ''), ('Websites', web_dir, '')]),
        _stat_card('Content posts', 'posts', 'dist-archive', post_total, f'{categorized_pct:g}% categorized',
                   categorized_pct, post_rows),
    ])
    body = f'''{_STATS_CSS}<main class="stats-page">
  <header class="stats-head">
    <div><div class="stats-eyebrow">Admin workspace</div><h1>Database overview</h1></div>
    <a href="/stats" aria-label="Refresh" class="stats-refresh">{_icon('refresh')} Refresh</a>
  </header>

  <section class="overview-panel" aria-label="File overview">
    <div class="overview-main"><div class="overview-label">Total Files</div><div class="overview-value">{grand_total:,}</div><div class="overview-note">Source copies · Master counted separately</div></div>
    <div class="overview-side">
      <div class="distribution-ring{' is-empty' if not grand_total else ''}" aria-hidden="true" style="--p:{100*p_tot/divisor:.3f}%;--pc:{100*(p_tot+c_tot)/divisor:.3f}%"><span>{_icon('database')}</span></div>
      <div class="distribution-legend"><div class="legend-item"><div class="legend-label"><span class="legend-dot dist-primary"></span>Primary</div><div class="legend-value">{p_pct:g}%</div></div><div class="legend-item"><div class="legend-label"><span class="legend-dot dist-cloud"></span>Cloud</div><div class="legend-value">{c_pct:g}%</div></div><div class="legend-item"><div class="legend-label"><span class="legend-dot dist-archive"></span>Archive</div><div class="legend-value">{a_pct:g}%</div></div></div>
    </div>
  </section>

  <section aria-labelledby="collections-title"><div class="section-heading"><h2 id="collections-title">File collections</h2></div>
    <div class="collection-grid">{_collection_card('Master', m_tot, s.get('master_thumb', 0), m_pct, 'dist-master', 'Unique files')}{_collection_card('Primary', p_tot, s.get('primary_thumb', 0), p_pct, 'dist-primary')}{_collection_card('Cloud', c_tot, s.get('cloud_thumb', 0), c_pct, 'dist-cloud')}{_collection_card('Archive', a_tot, s.get('archive_thumb', 0), a_pct, 'dist-archive')}</div>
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
        <div class="card-title"><span class="stat-icon">{_icon('storage')}</span><h3>Database storage</h3></div>
        <div class="collection-number" id="db-used-val" aria-live="polite">Loading…</div>
        <div class="operation-line"><span>Used storage</span><strong id="db-pct-val">—</strong></div>
        <div class="meter" aria-hidden="true"><div class="meter-fill" id="db-prog-bar"></div></div>
        <div class="operation-line"><span>Free tier reference</span><strong id="db-limit-val">512.0 MB</strong></div>
        <button type="button" class="storage-retry" id="storage-retry">Retry storage check</button>
      </article>
      {_stat_card('Thumbnail records', 'image', 'dist-master', s.get('total_thumb', 0),
                  f"{thumb_pct:g}% of source files",
                  thumb_pct, [('Source files', grand_total, '')])}
      <article class="stats-card collection-card operation-card dist-cloud">
        <div class="card-title"><span class="stat-icon">{_icon('play')}</span><h3>Video stream plays</h3></div>
        <div class="collection-number">{total_plays:,}</div><div class="card-caption">All-time web plays</div>
      </article>
      <article class="stats-card collection-card operation-card dist-archive">
        <div class="card-title"><span class="stat-icon">{_icon('refresh')}</span><h3>RAM cache</h3></div>
        <p class="detail-description">Clear cached thumbnails and search results from memory.</p>
        <button class="cache-btn" id="flushBtn" type="button" onclick="triggerCacheFlush()">Clear RAM cache</button>
        <div class="cache-status" id="flush-status" role="status" aria-live="polite"></div>
      </article>
    </div>
  </section>
  <p class="stats-footnote">File and thumbnail counts may be cached for up to a minute. Group counts include legacy records.</p>
</main>{_STATS_JS}'''
    return build_page("Stats - YourX", body, "", "stats", role)
