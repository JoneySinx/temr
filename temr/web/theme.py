from temr.web.resources import read_template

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

FOCUS_STYLE = ":focus-visible{outline:2px solid var(--accent);outline-offset:2px}"

THEME_TOKENS = read_template("theme-theme_tokens.css")

WEB_SKIN = (
    r"""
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
"""
    + FOCUS_STYLE
    + r"""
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
.search-box :is(.search-wrap,.cdd-wrap){min-height:42px;border-radius:8px}
.home-search-panel .gf-wrap{box-shadow:none}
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
@media(hover:hover) and (prefers-reduced-motion:no-preference){
  #results :is(.file-card,.grp-card,.fc):hover{border-color:var(--accent);box-shadow:0 8px 24px #0003}
  #results :is(.fc-poster,.fp){transition:transform .32s ease}
  #results :is(.poster-box,.pb):hover :is(.fc-poster,.fp){transform:scale(1.04)}
}
"""
)

MINI_SKIN = (
    r"""
:root,body.light{--ac:var(--accent);--txt:var(--text);--mu:var(--muted);--br:var(--border)}
.tb{background:var(--header-bg);box-shadow:0 4px 18px rgba(0,0,0,.18);-webkit-backdrop-filter:blur(14px);backdrop-filter:blur(14px)}
.sw:focus-within{border-color:var(--accent);box-shadow:0 0 0 3px var(--focus-ring)}
.cm{box-shadow:var(--surface-shadow)}
.fc:hover{box-shadow:0 14px 28px rgba(0,0,0,.3)}
"""
    + FOCUS_STYLE
    + r"""
@media(prefers-reduced-motion:reduce){.fc,.fp{transition:none}}

.sz :is(.sw,.cb){border-radius:9px;min-height:42px;box-shadow:none}
.sz .si{min-width:0;font-size:16px}
.main .rg{gap:12px}
.rg .fc{border-radius:12px;box-shadow:none}
.rg .fn{font-size:15px;line-height:1.4;font-weight:700}
.rg.mn .fc{display:flex;flex-direction:column}
.rg.mn .fb{order:-1;padding:12px 12px 4px}
.rg.mn .ti{padding:6px 12px 12px}
"""
)

WATCH_SKIN = (
    r"""
.navbar{background:linear-gradient(to bottom,var(--header-bg),transparent)}
.theme-btn{border-radius:6px}
.inline-player-card{box-shadow:var(--surface-shadow)}
"""
    + FOCUS_STYLE
    + r"""
"""
)
