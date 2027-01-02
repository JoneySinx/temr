"""YourX colours and theme selection for library, player and Mini App."""

THEME_JS = r"""
function toggleThemeFixed(){
    const light=document.documentElement.classList.toggle('light');
    try{localStorage.setItem('theme',light?'light':'dark');}catch(_){}
}
(function(){
    function apply(value){document.documentElement.classList.toggle('light',value==='light');}
    function restore(){try{apply(localStorage.getItem('theme'));}catch(_){}}
    restore();
    window.addEventListener('storage',event=>{
        if(event.key==='theme')apply(event.newValue);
        else if(event.key===null)restore();
    });
    window.addEventListener('pageshow',event=>{if(event.persisted)restore();});
})();
"""

FOCUS_STYLE = ':focus-visible{outline:2px solid var(--accent);outline-offset:2px}'

THEME_TOKENS = r'''
:root {
  color-scheme: dark;
  --bg:#000; --bg2:#101010; --bg3:#161616; --bg4:#222;
  --card:#080808; --text:#fafafa; --muted:#b8b8b8; --border:#303030;
  /* YourX mark: gradient start, shadow and highlight. */
  --accent-rgb:236,0,22; --accent:rgb(var(--accent-rgb)); --accent-hover:#cf0017;
  --brand-bright:#ff3040; --brand-ink:#ff4047;
  --brand-soft:rgba(var(--accent-rgb),.12); --brand-line:rgba(var(--accent-rgb),.45);
  --brand-label:#ff8791; --brand-gradient:linear-gradient(135deg,var(--accent),var(--brand-bright));
  --source-primary:#78dda1; --source-cloud:#91caff; --source-archive:#ffd580;
  --header-bg:var(--bg); --surface-wash:transparent;
  --surface-shadow:none; --focus-ring:rgba(var(--accent-rgb),.25);
}
html.light, body.light {
  color-scheme: light;
  --brand-ink:var(--accent-hover); --brand-label:#ad1027;
  --source-primary:#106333; --source-cloud:#11519d; --source-archive:#824500;
  --bg:#f3f3f3; --bg2:#ffffff; --bg3:#ebebeb; --bg4:#dedede;
  --card:#ffffff; --text:#171717; --muted:#5e5e5e; --border:#d2d2d2;
  --header-bg:rgba(255,255,255,.95); --surface-wash:rgba(0,0,0,.025);
  --surface-shadow:0 10px 26px rgba(0,0,0,.08); --focus-ring:rgba(var(--accent-rgb),.18);
}

/* One palette and one set of chip metrics for text, poster and Mini App cards.
   Opaque fills preserve contrast over artwork without changing the theme. */
.chip-row{display:flex;flex-wrap:wrap;align-items:center;gap:5px;min-width:0;max-width:100%}
/* Keep a 16:9 cover, expanding only if wrapped labels would overlap. */
.poster-box,.pb{position:relative;display:flex;flex-direction:column;width:100%;overflow:hidden;
  aspect-ratio:16/9;min-height:min-content}
.chip-row:is(.poster-top,.grp-bottom){flex:none;padding:8px;z-index:3;pointer-events:none}
.chip-row.grp-bottom{margin-top:auto}
.chip-row.row-details{flex-basis:100%}
.media-chip{
  --ink:#ddd;--wash:#242424;--day:#444;--tint:#efefef;
  display:inline-flex;align-items:center;gap:4px;flex:0 0 auto;max-width:100%;
  border:1px solid transparent;border-color:color-mix(in srgb,currentColor 28%,transparent);
  background-color:var(--wash);color:var(--ink);border-radius:6px;
  background-image:linear-gradient(#ffffff26,transparent 50%,#0000000d);
  box-shadow:inset 0 1px 0 #ffffff42,0 2px 0 var(--chip-edge,#0007),0 3px 4px #0004;padding:3px 6px;
  font-size:10px;line-height:1.35;font-weight:700;font-variant-numeric:tabular-nums;
  text-shadow:none;white-space:normal;overflow-wrap:anywhere}
.light .media-chip{background-color:var(--tint);color:var(--day);--chip-edge:#0004}
.media-chip i{font-style:normal}
.media-chip.group-id-chip:not(.pending){
  background:linear-gradient(#ff4047,#cf0017 54%,#ac0013);
  color:#fff;--chip-edge:#78000e;text-shadow:0 1px 2px #65000b}
.media-chip:is([data-tone=gold],.archive){--ink:var(--source-archive);--wash:#39290f;--day:#824500;--tint:#fff2ce}
.media-chip.grp-badge{--ink:var(--brand-label);--wash:#411923;--day:var(--brand-label);--tint:#ffe5ec}
.media-chip.grp-file-count{--ink:#e4c5ff;--wash:#431969;--day:#56128e;--tint:#e6cdff}
.media-chip:is(.size-chip,[data-tone=blue],.cloud){--ink:var(--source-cloud);--wash:#102d49;--day:#11519d;--tint:#e0efff}
.media-chip[data-tone=violet]{--ink:#d6b4ff;--wash:#301d4b;--day:#7020ac;--tint:#f1e5ff}
.media-chip[data-tone=indigo]{--ink:#bdc8ff;--wash:#25275a;--day:#3d3ba3;--tint:#e5e9ff}
.media-chip[data-tone=pink]{--ink:#ffbdeb;--wash:#471c40;--day:#9b236c;--tint:#ffe5f7}
.media-chip.dur-chip{--ink:#ffbf79;--wash:#522307;--day:#842e00;--tint:#ffdbad}
.media-chip[data-tone=aqua]{--ink:#74e2ff;--wash:#003847;--day:#004e75;--tint:#aeeaff}
.media-chip[data-tone=green]{--ink:#9cf994;--wash:#113e16;--day:#145416;--tint:#bcf6ad}
.media-chip.primary{--ink:var(--source-primary);--wash:#103523;--day:#106333;--tint:#def9e8}
.media-chip.source-pill.master{--ink:#ffb9bc;--wash:#3d1015;--day:var(--accent-hover);--tint:#fff0f1}
.media-chip.pending{--ink:#ded5e6;--wash:#302a35;--day:#594964;--tint:#eee9f4}
.source-pill{margin-left:auto}
.source-dot{width:6px;height:6px;border-radius:50%;background:currentColor}
.dur-chip::before{content:"";width:9px;height:9px;box-sizing:border-box;border-radius:50%;
  border:1px solid currentColor;background:linear-gradient(currentColor 0 0) 50% 25%/1px 3px no-repeat,
  linear-gradient(currentColor 0 0) 75% 55%/3px 1px no-repeat}

.card-enter{opacity:0}
@media(prefers-reduced-motion:no-preference){
  :is(.file-card,.grp-card,.act-card,.pl-choice,.rb-card,.gallery-item-wrap,.fc){
    transition:transform .22s cubic-bezier(.25,.8,.25,1),border-color .18s,box-shadow .18s}
  :is(.fc-poster,.act-poster,.pl-cover img,.rb-thumb img,.gallery-item,.fp){
    transition:opacity .35s,transform .5s cubic-bezier(.25,1,.5,1)}
  @media(hover:hover){
    :is(.file-card,.grp-card:not(.open),.act-card,.pl-choice:enabled,.rb-card,.gallery-item-wrap,.fc):hover{
      transform:translateY(-6px) scale(1.02)}
    .file-card:hover .fc-poster,.grp-card:not(.open):hover>.grp-master .fc-poster,
    .act-card:not(.zoom-source):hover .act-poster,.pl-choice:enabled:hover .pl-cover img,
    .rb-card:hover .rb-thumb img,.gallery-item-wrap:hover .gallery-item,.fc:hover .fp{transform:scale(1.08)}
  }
  :is(.file-card,.grp-card:not(.open),.act-card,.pl-choice:enabled,.rb-card,.gallery-item-wrap,.fc):active{
    transform:scale(.96);transition:transform .1s}
}
/* Scale and fade on transform, bounce on translate so both tracks compose.
   cardEnter finishes last and owns the shared animationend cleanup. */
@keyframes libraryEnter{
  0%{opacity:0;transform:scale(.90)}
  58%{opacity:1;transform:scale(1.022)}
  80%{opacity:1;transform:scale(.993)}
  100%{opacity:1;transform:none}
}
@keyframes cardEnter{
  0%  {translate:0 var(--entry-y)}
  55% {translate:0 var(--entry-peak)}
  75% {translate:0 var(--entry-settle)}
  100%{translate:0 0}
}
.scroll-entries>.card-enter.card-visible{
  --entry-y:36px;--entry-peak:-5px;--entry-settle:2px;
  transform-origin:center top;
  animation:libraryEnter .54s cubic-bezier(.25,.65,.35,1) both,
            cardEnter .6s cubic-bezier(.34,1.2,.64,1) both;
}
.scroll-entries>.card-visible.entry-scroll{
  --entry-y:16px;--entry-peak:-3px;--entry-settle:1px;
  animation-duration:.36s,.38s;
}
.scroll-entries>.card-visible.entry-above{
  --entry-y:-16px;--entry-peak:3px;--entry-settle:-1px;
  transform-origin:center bottom;
}
/* Home reveals from the entering edge. Keep cardEnter as the grid's
   completion signal, with no overshoot or tilt. */
@keyframes homeReveal{
  from{opacity:0;clip-path:inset(var(--home-cut) round 14px);scale:.93}
  65%{opacity:1}
  to{opacity:1;clip-path:inset(0 round 12px);scale:1}
}
@media(prefers-reduced-motion:no-preference){
  :where(#results).scroll-entries>.card-enter.card-visible{
    --home-cut:0 0 46% 0;
    --entry-y:28px;--entry-peak:0px;--entry-settle:0px;
    animation:homeReveal .58s cubic-bezier(.2,.72,.24,1) both,
              cardEnter .58s cubic-bezier(.25,.65,.4,1) both;
  }
  :where(#results).scroll-entries>.card-enter.card-visible.entry-scroll{
    animation-duration:.46s;
  }
  :where(#results).scroll-entries>.card-enter.card-visible.entry-above{
    --home-cut:46% 0 0 0;--entry-y:-28px;
  }
}
/* Only keyboard focus should snap a card into place. Moving a pointer target
   between press and release can swallow a click on the title. */
.scroll-entries>.card-enter:is(:focus-visible,:has(:focus-visible)){opacity:1;animation:none}
@media (pointer:coarse){
  body :is(.topbar,.tb){-webkit-backdrop-filter:none;backdrop-filter:none}
}
@media(prefers-reduced-motion:reduce){.card-enter{opacity:1}.scroll-entries>.card-enter.card-visible{animation:none}}


.search-wrap{flex:1;min-width:0;display:flex;align-items:center;background:var(--bg3);border:1.5px solid var(--border);border-radius:12px;padding:0 8px 0 16px;gap:8px;overflow:hidden;min-height:38px;transition:border-color .18s,box-shadow .18s}
.search-wrap:focus-within{border-color:var(--accent);box-shadow:0 0 0 3px rgba(var(--accent-rgb),.12)}
.search-clear{display:inline-flex;align-items:center;justify-content:center;width:24px;height:24px;flex-shrink:0;border:0;border-radius:999px;background:transparent;color:var(--muted);font-size:16px;line-height:1;cursor:pointer;transition:background .15s,color .15s}
.search-clear[hidden]{display:none}
.search-clear:hover{background:var(--bg4);color:var(--text)}
.search-clear:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.search-spinner{display:none;width:15px;height:15px;flex-shrink:0;border:2px solid var(--border);border-top-color:var(--accent);border-radius:50%;animation:searchSpin .6s linear infinite}
.search-wrap.loading .search-spinner{display:inline-block}
@keyframes searchSpin{to{transform:rotate(360deg)}}
.search-input{flex:1;min-width:0;width:100%;background:transparent;border:none;outline:none;color:var(--text);caret-color:var(--accent);font-size:14px;font-weight:600;padding:6px 0;font-family:inherit;-webkit-tap-highlight-color:transparent}
.search-wrap .search-input:focus{outline:none;box-shadow:none}
.search-input::placeholder{color:var(--muted);font-weight:400}
.search-input:-webkit-autofill,
.search-input:-webkit-autofill:hover,
.search-input:-webkit-autofill:focus,
.search-input:-webkit-autofill:active{
  -webkit-box-shadow:0 0 0 100px var(--bg3) inset !important;
  box-shadow:0 0 0 100px var(--bg3) inset !important;
  -webkit-text-fill-color:var(--text) !important;
  caret-color:var(--accent) !important;
  border-radius:999px;
  transition:background-color 9999s ease-in-out 0s;
}

.search-box .search-wrap:before{content:"";flex:none;width:17px;height:17px;background:var(--muted);
  mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2.3' stroke-linecap='round'%3E%3Ccircle cx='10' cy='10' r='7'/%3E%3Cpath d='m15 15 6 6'/%3E%3C/svg%3E") center/contain no-repeat}
.search-box .search-wrap:focus-within:before{background:var(--accent)}
@media(max-width:359px){.search-box .search-wrap:before{display:none}}

/* Keep each option's stripe stable when the selection changes. */
:where(.cdd-item,.cat-cdd-opt,.ci,.yx-option){--stripe:var(--border)}
:where(.cdd-item,.cat-cdd-opt,.ci,.yx-option)[data-val="all" i]{--stripe:var(--accent)}
:where(.cdd-item,.cat-cdd-opt,.ci,.yx-option):is([data-val="primary"],[data-val="App Video"]){--stripe:#43ad52}
:where(.cdd-item,.cat-cdd-opt,.ci,.yx-option):is([data-val="cloud"],[data-val="Movies"],[data-val="none"]){--stripe:#3085ef}
:where(.cdd-item,.cat-cdd-opt,.ci,.yx-option):is([data-val="archive"],[data-val="app"],[data-val="__needs_details"]){--stripe:#f59017}
:where(.cdd-item,.cat-cdd-opt,.ci,.yx-option):is([data-val="actor"],[data-val="Web Series"],[data-val="group"]){--stripe:#9059ed}
:where(.cdd-item,.cat-cdd-opt,.ci,.yx-option):is([data-val="website"],[data-val="Uncategorized"],[data-val="single"]){--stripe:#0eb3ad}
:where(.cdd-item,.cat-cdd-opt,.ci,.yx-option)[data-val="Porn"]{--stripe:#e64b96}
:where(.cdd-item,.cat-cdd-opt,.ci,.yx-option)[data-val="tg"]{--stripe:var(--accent)}
body :is(.cdd-menu,.cat-cdd-menu,.cm){padding:4px;border-radius:12px}
body :is(.cdd-menu,.cat-cdd-menu,.cm) :is(.cdd-item,.cat-cdd-opt,.ci){
 position:relative;box-sizing:border-box;min-height:40px;padding:9px 21px 9px 11px;
 border:0;border-radius:8px;box-shadow:inset 4px 0 var(--stripe);
 overflow-wrap:anywhere;white-space:normal;line-height:1.35
}
body :is(.cdd-menu,.cat-cdd-menu,.cm) :is(.cdd-item,.cat-cdd-opt,.ci)+*{margin-top:4px}
body :is(.cdd-menu,.cat-cdd-menu,.cm) :is(.cdd-item,.cat-cdd-opt,.ci):is(.selected,.sel){
 background:var(--brand-soft);color:var(--text)
}
body :is(.cdd-item.selected,.cat-cdd-opt.selected,.ci.sel)::after{
 content:'✓';position:absolute;right:6px;top:50%;transform:translateY(-50%);font-size:14px;color:var(--accent);font-weight:900
}
body .gf-wrap .cdd-menu{min-width:118px;left:auto;right:0}
'''

WEB_SKIN = r'''
/* Restrained cinematic surfaces; page-specific layouts remain unchanged. */
.topbar{background:var(--header-bg);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);box-shadow:0 4px 18px rgba(0,0,0,.18)}
.topbar .topbar-right{margin-left:auto}
.sidebar,.nav-edge{--drawer-width:min(74vw,268px);--edge-y:min(42vh,200px)}
.sidebar{position:fixed;inset:0 auto auto 0;max-height:100vh;max-height:100dvh;width:var(--drawer-width);z-index:802;display:flex;flex-direction:column;overflow:hidden;background:var(--bg2);padding-top:env(safe-area-inset-top);visibility:hidden;transform:translateX(-100%);transition:transform .26s cubic-bezier(.2,.8,.2,1),visibility 0s .26s}
.sidebar.open{visibility:visible;transform:translateX(0);transition-delay:0s}
.nav-shade{position:fixed;inset:0;z-index:801;background:rgba(0,0,0,.5);opacity:0;pointer-events:none;transition:opacity .26s}
.sidebar.open+.nav-shade{opacity:1;pointer-events:auto}
.nav-edge{position:fixed;left:0;top:var(--edge-y);z-index:150;width:18px;height:76px;border:0;background:transparent;padding:0;cursor:pointer;touch-action:pan-y}
.nav-edge::before{content:'';display:block;width:4px;height:46px;background:var(--accent);opacity:.68;border-radius:0 5px 5px 0}
.nav-edge.open{transform:translateX(var(--drawer-width));z-index:803}
@media (hover:hover) and (pointer:fine){
 .sidebar{transform-origin:0 calc(var(--edge-y) + 38px);transform:scale(.015,.1);opacity:0;transition:transform .3s cubic-bezier(.22,.8,.24,1),opacity .16s ease .12s,visibility 0s .3s}
 .sidebar.open{transform:scale(1);opacity:1;transition-delay:0s}
 .sidebar.dragging{opacity:1}
 .nav-edge{transition:transform .3s cubic-bezier(.22,.8,.24,1)}
 .nav-edge::before{opacity:1;transition:background-color .2s,width .18s}
 .nav-edge:hover::before{width:7px}
}
.nav-edge.open::before{background:white}
.sidebar.dragging,.sidebar.dragging+.nav-shade{visibility:visible;transition:none}
/* Keep direct finger tracking during a drag. On release, let the
   drawer settle and bring the navigation rows in from left to right. */
@media(max-width:959px) and (prefers-reduced-motion:no-preference){
  .sidebar.open:not(.dragging){
    transition:transform .38s cubic-bezier(.18,.84,.24,1),opacity .18s;
  }
  .sidebar.open:not(.dragging)+.nav-shade{transition:opacity .34s ease-out}
  .sidebar .sb-link:nth-child(2){--row-delay:27ms}
  .sidebar .sb-link:nth-child(3){--row-delay:54ms}
  .sidebar .sb-link:nth-child(4){--row-delay:81ms}
  .sidebar .sb-link:nth-child(5){--row-delay:108ms}
  .sidebar .sb-link:nth-child(6){--row-delay:135ms}
  .sidebar .sb-link:nth-child(7){--row-delay:162ms}
  .sidebar .sb-link:nth-child(n+8){--row-delay:189ms}
  .sidebar .sb-logout{--row-delay:210ms}
  .sidebar:not(.open) :is(.sb-link,.sb-logout){
    translate:-18px 0;opacity:.62;
    transition:translate .16s ease-in,opacity .16s;
  }
  .sidebar.open :is(.sb-link,.sb-logout){
    translate:0 0;opacity:1;
    transition:translate .32s cubic-bezier(.18,.85,.25,1) var(--row-delay,0ms),
               opacity .24s ease-out var(--row-delay,0ms);
  }
}
.sidebar{touch-action:pan-y pinch-zoom}
.nav-shade{touch-action:pinch-zoom;overscroll-behavior:none}
.sidebar{border-radius:0 22px 22px 0;box-shadow:12px 0 48px #0002}
.sb-brand{display:flex;align-items:center;gap:10px;padding:18px 23px 9px;font-size:18px}
.sb-nav{flex:0 1 auto;min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:4px 14px}
.sb-link,.sb-logout{display:flex;align-items:center;gap:11px;min-height:44px;padding:8px 12px;border-radius:14px;font-size:15px;font-weight:600;text-decoration:none}
.sb-link{color:var(--text);margin-bottom:0}
.sb-icon{width:21px;height:21px;flex:none;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.sb-link:not(.active) .sb-icon{color:var(--muted)}
.sb-link:hover{background:var(--bg3)}
#sidebar:focus,.sidebar .sb-link:not(:focus-visible){outline:none}
.sidebar .sb-link.active{background:var(--brand-soft);color:var(--brand-label);font-weight:750}
.sb-footer{padding:10px 18px max(16px,env(safe-area-inset-bottom))}
.sb-logout{justify-content:center;gap:10px;background:var(--accent);color:#fff;font-weight:700;transition:background-color .18s}
@media(max-height:540px){.sb-brand{padding:12px 24px;font-size:15px}.sb-footer{padding-block:8px}}
.sb-logout:hover{background:var(--accent-hover);border-color:var(--accent-hover)}
.theme-btn{border-radius:6px;transition:background .18s,border-color .18s}
.theme-btn:hover{border-color:var(--muted)}
.search-box{background:linear-gradient(145deg,var(--surface-wash),transparent 70%),var(--card);box-shadow:var(--surface-shadow)}
.login-card input:focus,.em-input:focus{border-color:var(--accent);box-shadow:0 0 0 3px var(--focus-ring)}
.search-btn,.submit-btn,.em-save-btn{transition:background .18s,box-shadow .18s}
.search-btn:hover,.submit-btn:hover,.em-save-btn:hover{box-shadow:0 5px 18px rgba(var(--accent-rgb),.25)}
.scard,.file-card,.act-card{box-shadow:var(--surface-shadow)}
.file-card:hover,.act-card:hover{box-shadow:0 16px 34px rgba(0,0,0,.35)}
.login-bg{background:var(--bg)}
.light .login-bg{background:radial-gradient(ellipse at 75% 15%,rgba(var(--accent-rgb),.08),transparent 38%),linear-gradient(145deg,#f8f8f8,#e9e9e9);background-attachment:fixed}
.login-card{box-shadow:0 22px 64px rgba(0,0,0,.28)}
''' + FOCUS_STYLE + r'''
@media(prefers-reduced-motion:reduce){.topbar,.theme-btn,.sidebar,.sidebar.open,.nav-shade,.nav-edge,.nav-edge::before,.sb-logout,.file-card,.act-card{transition:none}}

.search-zone{padding-inline:clamp(14px,4vw,50px);padding-bottom:12px}
.search-box:is(.home-search-panel,.actor-search-panel,.list-search){padding:12px}
.list-page{padding:16px clamp(14px,4vw,50px) 40px;margin:auto;max-width:1400px}
.list-search.search-box{display:flex;flex-direction:column;gap:10px;margin-bottom:16px}
.list-search .s-row-2{display:flex;gap:10px;flex-wrap:wrap}
.list-search .s-row-2>button{min-height:42px}
.list-search .cdd-wrap{min-width:0;flex:1 1 100px}
.list-search .filter-value{white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
.list-search .filter-label{display:none}
.list-search .cdd-menu{overflow-wrap:anywhere}
@media(max-width:610px){
  .list-search .s-row-2:has(>button+button) .cdd-wrap{flex-basis:calc(50% - 5px)}
}
body .search-box :is(.search-wrap,.cdd-wrap),
body .search-box.catalog-search :is(.search-wrap,.cdd-wrap),
.catalog-head .catalog-actions a{
  min-height:42px;border-radius:8px;box-sizing:border-box;
}
.catalog-head .catalog-actions a{display:inline-flex;align-items:center}
body .search-box.catalog-search :is(.search-wrap,.cdd-wrap){background-color:var(--bg3)}
body .search-box.catalog-search .search-wrap:not(:focus-within){border-color:var(--border)}
/* Keep menus anchored while the button face sinks on press. */
body .search-box .cdd-wrap,
body .search-box.catalog-search .cdd-wrap,
.catalog-head .catalog-actions a{
  --rim:rgba(0,0,0,.24);
  background-image:linear-gradient(rgba(255,255,255,.13),transparent 52%,rgba(0,0,0,.07));
  box-shadow:inset 0 1px 0 rgba(255,255,255,.36),0 3px 0 var(--rim),0 5px 8px rgba(0,0,0,.15);
}
body .search-box .cdd-wrap.gf-wrap,
.catalog-head .catalog-actions a.primary{--rim:#990c20}
body .search-box .cdd-wrap:is(:active,:has(>button[aria-expanded="true"])),
.catalog-head .catalog-actions a:active{
  box-shadow:inset 0 2px 4px rgba(0,0,0,.22),0 1px 0 var(--rim);
}
.search-box .search-wrap:not(:focus-within){
  box-shadow:inset 0 2px 4px rgba(0,0,0,.16),0 1px 0 rgba(255,255,255,.22);
}
#results :is(.file-card,.grp-card):not(.sel){border-radius:12px;box-shadow:none}
#results :is(.fc-name,.grp-title){font-size:15px;font-weight:700;letter-spacing:-.015em}
#results.mode-none .file-card:has(>.fc-text-info)>.fc-body{order:-1;padding:13px 13px 4px;flex:none}
#results.mode-none .fc-text-info{padding:5px 13px 13px;margin:0}
#results.mode-none :is(.fc-name,.grp-title-button):before{
  content:"";display:inline-block;margin-right:9px;width:10px;height:12px;
  background:var(--brand-bright);clip-path:polygon(0 0,100% 50%,0 100%);vertical-align:-1px}
#results.mode-none .grp-title-button:before{clip-path:polygon(0 22%,50% 65%,100% 22%,100% 51%,50% 94%,0 51%)}
#results :is(.poster-box,.pb){background-color:var(--bg3)}
.pagination .pg-btn:not(:disabled){min-height:40px;border-radius:8px}
@media(prefers-reduced-motion:no-preference){
  #results :is(.file-card,.grp-card:not(.open),.fc){
    transition:box-shadow .24s,border-color .2s,transform .16s;
  }
  #results :is(.fc-name,.grp-title){transition:translate .26s ease-out,color .2s}
  #results :is(.fc-poster,.fp){transition:opacity .35s,transform .55s cubic-bezier(.2,.75,.25,1)}
  #results :is(.file-card,.grp-card:not(.open),.fc):active{
    transform:scale(.965);border-color:var(--accent);transition-duration:.09s;
  }
}
@keyframes homeGlint{
  from{transform:translateX(-110%)}
  to{transform:translateX(110%)}
}
@media(any-hover:hover) and (prefers-reduced-motion:no-preference){
  #results :is(.file-card,.grp-card:not(.open),.fc):not(.sel):hover{
    z-index:2;border-color:var(--accent);
    box-shadow:0 10px 24px #0003,0 0 0 2px rgba(var(--accent-rgb),.35);
  }
  #results :is(.file-card,.grp-card:not(.open),.fc):hover:not(:active){transform:none}
  #results :is(.file-card,.grp-card:not(.open),.fc):hover::before{
    content:"";position:absolute;inset:0;pointer-events:none;z-index:1;
    background:linear-gradient(110deg,transparent 32%,#fff4 48%,rgba(var(--accent-rgb),.13) 52%,transparent 68%);
    animation:homeGlint .68s ease-out both;
  }
  #results :is(.file-card,.grp-card:not(.open),.fc):hover :is(.fc-poster,.fp){transform:scale(1.13)}
  #results :is(.file-card,.grp-card:not(.open)):hover :is(.fc-name,.grp-title){
    translate:5px 0;color:var(--brand-ink);
  }
}
'''

MINI_SKIN = r'''
:root,body.light{--ac:var(--accent);--txt:var(--text);--mu:var(--muted);--br:var(--border)}
.tb{background:var(--header-bg);box-shadow:0 4px 18px rgba(0,0,0,.18);-webkit-backdrop-filter:blur(14px);backdrop-filter:blur(14px)}
.sw:focus-within{border-color:var(--accent);box-shadow:0 0 0 3px var(--focus-ring)}
.cm{box-shadow:var(--surface-shadow)}
.fc:hover{box-shadow:0 14px 28px rgba(0,0,0,.3)}
''' + FOCUS_STYLE + r'''
@media(prefers-reduced-motion:reduce){.fc,.fp{transition:none}}

.sz :is(.sw,.cb){border-radius:9px;min-height:42px;box-shadow:none}
.sz .si{min-width:0;font-size:16px}
.main .rg{gap:12px}
.rg .fc{border-radius:12px;box-shadow:none}
.rg .fn{font-size:15px;line-height:1.4;font-weight:700}
.rg.mn .fc{display:flex;flex-direction:column}
.rg.mn .fb{order:-1;padding:12px 12px 4px}
.rg.mn .ti{padding:6px 12px 12px}
'''

WATCH_SKIN = r'''
.navbar{background:linear-gradient(to bottom,var(--header-bg),transparent)}
.theme-btn{border-radius:6px}
.inline-player-card{box-shadow:var(--surface-shadow)}
''' + FOCUS_STYLE + r'''
'''
