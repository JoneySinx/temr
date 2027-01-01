from temr.web.resources import read_template
from temr.web.media_cards import MEDIA_CARD_JS
from temr.web.playlist_picker import PLAYLIST_PICKER
from temr.web.brand import BRAND_MARKUP, BRAND_CSS, FAVICON_LINKS
from temr.web.theme import THEME_JS, THEME_TOKENS, WEB_SKIN
from temr.web.desktop_library import DESKTOP_CSS
import time
import hashlib
from contextvars import ContextVar
import html
import ipaddress
import json
from datetime import date, time as clock_time
from uuid import UUID
from aiohttp import web
from temr.config import ADMINS, is_bot_admin
from temr.common import temp
from temr.database.users_chats_db import web_db
from temr.web.player_assets import PLAYER_UI


def _json_default(value):
    if isinstance(value, (date, clock_time)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError(f"Unsupported JSON type: {type(value).__name__}")


def fast_json(data):
    return json.dumps(
        data,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
        default=_json_default,
    )


def script_json(data):
    """Serialize a value inside an HTML script element."""
    return fast_json(data).replace("<", r"\u003c")


def fast_json_response(data, status=200, headers=None):
    body = fast_json(data).encode("utf-8")
    res = web.Response(
        body=body, status=status, content_type="application/json", headers=headers
    )
    if len(body) >= 1024:
        res.enable_compression()
    return res


_INTERNAL_PROXY_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _is_public_ip(addr) -> bool:
    return not (
        addr.is_unspecified
        or addr.is_multicast
        or any(addr in net for net in _INTERNAL_PROXY_NETS)
    )


def get_client_ip(req) -> str:
    remote = (getattr(req, "remote", None) or "").strip()
    if remote:
        try:
            remote_ip = ipaddress.ip_address(remote)
            if _is_public_ip(remote_ip):
                return str(remote_ip)
        except ValueError:
            pass

    headers = getattr(req, "headers", None) or {}
    fwd = (headers.get("X-Forwarded-For") or "").strip()
    if fwd:
        parsed = []
        for raw in fwd.split(","):
            tok = raw.strip()
            if not tok:
                continue
            try:
                parsed.append(ipaddress.ip_address(tok))
            except ValueError:
                continue
        for addr in reversed(parsed):
            if _is_public_ip(addr):
                return str(addr)
        if parsed:
            return str(parsed[-1])

    real_ip = (headers.get("X-Real-IP") or "").strip()
    if real_ip:
        try:
            return str(ipaddress.ip_address(real_ip))
        except ValueError:
            pass

    return remote or "unknown"


DEFAULT_VIEW_MODE = "text"
DEFAULT_CATALOG_MODE = DEFAULT_VIEW_MODE
DEFAULT_MEDIA_MODE = "none" if DEFAULT_VIEW_MODE == "text" else "tg"

DIRECTORY_FILTER_CSS = """<style>
        .cdd-wrap { position: relative; background: var(--bg3); border: 1px solid var(--border); border-radius: 8px; padding: 10px 14px; cursor: pointer; font-weight: 700; font-size: 13px; color: var(--text); flex: 1; min-width: 100px; display: flex; justify-content: space-between; align-items: center; user-select: none; transition:0.2s; }
        .cdd-wrap:hover { border-color: var(--accent); }
        .cdd-arrow { font-size:10px; color:var(--muted); }
        .cdd-menu { position: absolute; top: calc(100% + 5px); left: 0; right: 0; background: var(--bg2); border: 1px solid var(--border); border-radius: 8px; overflow: hidden; z-index: 100; display: none; box-shadow: 0 4px 15px rgba(0,0,0,0.3); }
        .cdd-item { padding: 10px 14px; border-bottom: 1px solid var(--border); transition: 0.2s; }
        .cdd-item:last-child { border-bottom: none; }
        .cdd-item:hover { background: var(--bg3); color: var(--accent); }
        .cdd-item.selected { color: var(--accent); }
</style>"""

DIRECTORY_CSS = (
    """

    <style>
        .dir-grid { display:grid; }
    </style>
"""
    + DIRECTORY_FILTER_CSS
    + """
    <style>

        .pg-bar { display:flex; justify-content:center; align-items:center; gap:15px; margin-top:30px; }
        .pg-btn { background:var(--bg4); color:var(--text); border:1px solid var(--border); padding:8px 20px; border-radius:6px; font-weight:700; cursor:pointer; font-size:13px; transition:0.2s; }
        .pg-btn:hover:not(:disabled) { background:var(--accent); color:#fff; border-color:var(--accent); }
        .pg-btn:disabled { opacity:0.4; cursor:not-allowed; }
        .pg-info { color:var(--text); font-weight:800; font-size:14px; background:var(--bg3); padding:6px 14px; border-radius:6px; border:1px solid var(--border); }

        
        .dir-grid .empty { grid-column:1/-1; }
        .dir-grid .act-card { min-width:0; }
        .dir-grid .poster-wrap { position:relative; aspect-ratio:20/27; background:var(--bg3); overflow:hidden; }
        #post_grid_container .poster-wrap { aspect-ratio:16/9; }
        .catalog-head,.catalog-head h1,.catalog-actions{display:flex;align-items:center;gap:10px}
        .catalog-head{justify-content:space-between;flex-wrap:wrap;margin-bottom:16px;--tone:var(--brand-ink)}
        .catalog-head h1{font-size:clamp(22px,2.5vw,30px);letter-spacing:-.045em;line-height:1.2}
        .catalog-head .sb-icon,.catalog-initial{width:38px;height:38px;padding:8px;border-radius:12px;color:var(--tone,var(--brand-ink));background:color-mix(in srgb,currentColor 12%,transparent)}
        .catalog-actions a{padding:10px 14px;border:1px solid var(--border);border-radius:12px;font-size:13px;font-weight:750;text-decoration:none;color:var(--text);background:var(--card)}
        .catalog-actions .primary{background:var(--accent);border-color:transparent;color:white}
        .catalog-actions a:hover{box-shadow:0 0 0 3px var(--focus-ring)}
        .list-page .search-box.catalog-search{background:transparent;padding:0;border:0;box-shadow:none;gap:10px 6px}
        .catalog-search.search-box .search-wrap{border-radius:24px;background:var(--bg3);min-height:48px;border-color:transparent}
        .catalog-search.search-box .search-wrap:focus-within{border-color:var(--accent);box-shadow:0 0 0 3px var(--focus-ring)}
        .catalog-search .search-input::-webkit-search-cancel-button{display:none}
        .catalog-search .search-clear{cursor:pointer;color:var(--muted);font-size:20px;background:transparent;border:none;width:32px}
        .catalog-search.search-box .cdd-wrap{border-radius:20px;background:var(--card);min-height:40px}
        .catalog-search.list-search .filter-label{display:none}
        .catalog-search :is(.catalog-toggle,.cdd-item){font:inherit;color:inherit;background:none;border:0;text-align:left;cursor:pointer;width:100%}
        .catalog-search .catalog-toggle{display:flex;align-items:center;justify-content:space-between;min-width:0;gap:4px;padding:0}
        .catalog-search .cdd-item:hover{background:var(--bg3)}
        .catalog-search .cdd-wrap:focus-within{border-color:var(--accent)}
        .dir-grid .act-card{position:relative;border-radius:16px;text-decoration:none;color:var(--text)}
        .dir-grid .poster-wrap:before{content:attr(data-initial);position:absolute;inset:0;display:grid;place-items:center;color:var(--tone,var(--brand-ink));font-size:36px;font-weight:800;background:linear-gradient(145deg,color-mix(in srgb,currentColor 12%,var(--bg3)),var(--bg3))}
        .dir-grid .act-poster:is([hidden],:not([src])){display:none}
        .dir-grid .act-name{font-size:14px;font-weight:800;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
        .catalog-category{padding:5px 9px;font-size:11px;font-weight:750;line-height:1.3;background:var(--bg3);color:var(--muted);border-radius:8px;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
        .dir-grid:not(.grid-text-mode) .catalog-category{position:absolute;top:10px;left:10px;max-width:calc(100% - 20px);background:#000c;color:white}
        .dir-grid:not(.grid-text-mode) .catalog-initial,.grid-text-mode .poster-wrap{display:none}
        #post_grid_container:not(.grid-text-mode) .card-body{padding:12px 14px}
        #post_grid_container .act-poster{object-position:center 32%}
        #dir_grid_container:not(.grid-text-mode) .card-body{position:absolute;inset:0}
        #dir_grid_container:not(.grid-text-mode) .act-name{position:absolute;bottom:12px;left:10px;right:10px;text-align:center;color:white;font-weight:900;-webkit-text-stroke:1px black;paint-order:stroke fill;text-shadow:0 1px 3px black}
        .grid-text-mode .card-body{display:grid;grid-template-columns:auto minmax(0,1fr);align-items:center;padding:12px 14px;gap:5px 9px}
        .grid-text-mode .catalog-initial{display:grid;place-items:center;grid-row:span 2;font-weight:800}
        .grid-text-mode .catalog-category{justify-self:start}
        #post_grid_container.grid-text-mode .catalog-category{background:none;padding:0;font-size:12px;font-weight:500}
        @media(max-width:400px){
          #dir_grid_container.grid-text-mode .catalog-initial{display:none}
          #dir_grid_container.grid-text-mode .card-body{grid-template-columns:minmax(0,1fr);padding:10px}
        }
    </style>
"""
)

CSS = read_template("web_assets.css")

CSS += (
    THEME_TOKENS
    + WEB_SKIN
    + r"""
dialog.yx-panel{position:fixed;inset:0;margin:auto;width:min(390px,92vw);max-height:82vh;max-height:82dvh;overflow:auto;overscroll-behavior:contain;padding:20px;border:1px solid var(--border);border-radius:20px;background:var(--card);color:var(--text);box-shadow:0 18px 60px #0005;text-align:left}
.yx-panel::backdrop{background:rgb(4 7 14 / .58)}
.yx-panel h2{font-size:19px;font-weight:800;margin:0 0 14px;border-inline-start:4px solid var(--accent);padding-left:10px;color:var(--text)}
.yx-panel p{font-size:14px;line-height:1.55;color:var(--muted);margin:0 0 20px;overflow-wrap:anywhere}
.yx-panel footer{display:flex;gap:10px}
.yx-panel button{flex:1;min-height:44px;border:1px solid var(--border);border-radius:11px;background:var(--bg3);color:var(--text);font:inherit;font-size:14px;font-weight:700;padding:10px;cursor:pointer}
.yx-panel button.yx-accept{background:var(--accent);color:white;border-color:transparent}
.yx-panel button:active{transform:scale(.98)}
.yx-panel .yx-option{display:flex;align-items:center;justify-content:space-between;width:100%;text-align:left;margin-bottom:8px;background:var(--bg2);gap:8px;overflow-wrap:anywhere}
.yx-panel .yx-option[aria-pressed=true]{border-color:var(--accent);background:var(--focus-ring)}
.yx-option[aria-pressed=true]::after{content:'✓';color:var(--accent);font-size:18px}
.yx-option:disabled{opacity:.55;cursor:default}
.yx-panel button.yx-option[data-val]{border-left:4px solid var(--stripe)}
body:has(.yx-panel[open]){overflow:hidden}
"""
)

JS = (
    THEME_JS
    + """
// One themed dialog for confirmation and single-choice controls.
function appDialog(title,message,action,select){
    if(document.querySelector('dialog.yx-panel'))return Promise.resolve(false);
    return new Promise(resolve=>{
        const panel=document.createElement('dialog');
        panel.className='yx-panel';
        panel.setAttribute('aria-labelledby','yx-title');
        panel.innerHTML='<h2 id="yx-title"></h2><footer><button type="button" autofocus>Cancel</button></footer>';
        panel.querySelector('h2').textContent=title;
        const footer=panel.querySelector('footer');
        footer.firstChild.onclick=()=>panel.close();
        let choice=null;
        function button(text,cls){
            const b=document.createElement('button');
            b.type='button';b.className=cls;b.textContent=text;return b;
        }
        if(select){
            for(const opt of select.options){
                if(opt.hidden)continue;
                const b=button(opt.label,'yx-option');
                b.disabled=opt.disabled;
                b.setAttribute('aria-pressed',String(opt.selected));
                b.dataset.val=opt.value;
                if(select.id==='rbViewFilter')b.dataset.view=opt.value;
                b.onclick=()=>{choice=opt;panel.close();};
                panel.insertBefore(b,footer);
            }
        }else{
            const desc=document.createElement('p');
            desc.id='yx-message';desc.textContent=message;
            panel.setAttribute('aria-describedby',desc.id);
            panel.insertBefore(desc,footer);
            const ok=button(action,'yx-accept');
            ok.onclick=()=>panel.close('yes');
            footer.append(ok);
        }
        panel.addEventListener('keydown',e=>e.stopPropagation());
        panel.addEventListener('close',()=>{
            panel.remove();
            if(choice&&select.isConnected&&!select.disabled&&choice.index>=0&&!choice.selected){
                select.selectedIndex=choice.index;
                for(const type of ['input','change'])select.dispatchEvent(new Event(type,{bubbles:true}));
            }
            resolve(panel.returnValue==='yes');
        },{once:true});
        document.body.append(panel);
        panel.showModal();
        if(select)(panel.querySelector('[aria-pressed=true]:enabled')||panel.querySelector('button:enabled')).focus();
    });
}
function appConfirm(action,message){return appDialog(action,message,action);}
function appChoiceEvent(e){
    const field=e.target;
    if(!(field instanceof HTMLSelectElement)||field.disabled||field.multiple||field.size>1||field.classList.contains('cat-native-select'))return;
    if(e.type==='keydown'&&!['Enter',' ','ArrowDown','ArrowUp'].includes(e.key))return;
    if(e.type==='mousedown'&&e.button!==0)return;
    e.preventDefault();
    if(e.type==='mousedown')return;
    field.focus();
    const label=field.getAttribute('aria-label')||field.labels?.[0]?.firstChild?.textContent?.trim()||'Choose an option';
    appDialog(label,null,null,field);
}
for(const type of ['mousedown','click','keydown'])document.addEventListener(type,appChoiceEvent,true);
var sidebarPreviousFocus=null,sidebarPreviousOverflow='';
function openSidebar(fromSwipe=false){
    var sidebar=document.getElementById('sidebar'),button=document.getElementById('navEdge');
    if(!sidebar||!button||sidebar.classList.contains('open'))return;
    sidebarPreviousFocus=document.activeElement;sidebarPreviousOverflow=document.body.style.overflow;
    document.body.style.overflow='hidden';sidebar.inert=false;sidebar.setAttribute('aria-hidden','false');
    button.setAttribute('aria-expanded','true');button.setAttribute('aria-label','Close navigation menu');
    sidebar.classList.add('open');button.classList.add('open');
    var firstLink=fromSwipe?sidebar:sidebar.querySelector('.sb-link');
    if(firstLink)firstLink.focus({preventScroll:true});
}
function toggleSidebar(){
    var sidebar=document.getElementById('sidebar');
    if(sidebar)sidebar.classList.contains('open')?closeSidebar():openSidebar();
}
function closeSidebar(){
    var sidebar=document.getElementById('sidebar'),button=document.getElementById('navEdge');
    if(!sidebar||!button||!sidebar.classList.contains('open'))return;
    sidebar.classList.remove('open');button.classList.remove('open');
    button.setAttribute('aria-expanded','false');button.setAttribute('aria-label','Open navigation menu');
    document.body.style.overflow=sidebarPreviousOverflow;
    if(sidebarPreviousFocus&&sidebarPreviousFocus.isConnected)sidebarPreviousFocus.focus({preventScroll:true});
    sidebar.inert=true;sidebar.setAttribute('aria-hidden','true');sidebarPreviousFocus=null;
}
document.addEventListener('keydown',function(event){
    var sidebar=document.getElementById('sidebar');
    if(!sidebar||!sidebar.classList.contains('open'))return;
    if(event.key==='Escape'){event.preventDefault();closeSidebar();return;}
    if(event.key!=='Tab')return;
    var button=document.getElementById('navEdge');
    var items=(button?[button]:[]).concat(Array.from(sidebar.querySelectorAll('a[href]')));
    if(!items.length){event.preventDefault();return;}
    var index=items.indexOf(document.activeElement);
    var next=index<0?(event.shiftKey?items.length-1:0):(index+(event.shiftKey?-1:1)+items.length)%items.length;
    event.preventDefault();items[next].focus();
});

document.addEventListener('DOMContentLoaded',function(){
    const drawer=document.getElementById('sidebar');
    if(!drawer)return;
    const desktop=window.matchMedia?.('(min-width:960px)');
    desktop?.addEventListener?.('change',function(){
        if(desktop.matches){finish(true);closeSidebar();}
    });
    const shade=drawer.nextElementSibling;
    let pan=null;
    function finish(cancel){
        const state=pan;pan=null;
        document.removeEventListener('touchmove',moveDrawer);
        if(!state||!state.dragging)return;
        drawer.classList.remove('dragging');
        drawer.style.removeProperty('transform');
        shade.style.removeProperty('opacity');
        if(cancel||state.open!==drawer.classList.contains('open'))return;
        const travel=state.open?-state.dx:state.dx;
        if(travel>=Math.min(65,state.width*.24)||(travel>32&&performance.now()-state.start<230)){
            if(state.open)closeSidebar();else openSidebar(true);
        }
    }
    document.addEventListener('touchstart',function(e){
        if(pan)finish(true);
        if(desktop?.matches||e.touches.length!==1||e.defaultPrevented)return;
        const t=e.touches[0],open=drawer.classList.contains('open');
        if(!open){
            if(document.body.style.overflow==='hidden'||(innerWidth>768&&t.clientX>260))return;
            if(e.target.closest('input,textarea,select,video,button:not(#navEdge,.grp-title,.fc-name,.group-poster-trigger,.file-poster-trigger,.text-file-trigger),[contenteditable],dialog,[role=dialog],.inline-player-backdrop,.cdd-menu,.cropper-container'))return;
            for(let el=e.target;el&&el!==document.body;el=el.parentElement){
                if(el.scrollWidth>el.clientWidth&&/auto|scroll/.test(getComputedStyle(el).overflowX))return;
            }
        }
        document.addEventListener('touchmove',moveDrawer,{passive:false});
        pan={open,onShade:e.target===shade,x:t.clientX,y:t.clientY,start:performance.now(),width:drawer.offsetWidth,dragging:false};
    },{passive:true});
    function moveDrawer(e){
        if(!pan)return;
        if(e.touches.length!==1){finish(true);return;}
        // Some mobile browsers deliver non-cancelable moves after passive touchstart.
        // We can still track the gesture without blocking native scrolling.
        if(trackDrawer(e.touches[0])&&e.cancelable)e.preventDefault();
    }
    function trackDrawer(t){
        const dx=t.clientX-pan.x,dy=t.clientY-pan.y;
        if(!pan.dragging){
            if(Math.max(Math.abs(dx),Math.abs(dy))<(pan.onShade?16:9))return;
            if(Math.abs(dx)<Math.abs(dy)*1.2||(pan.open?dx>0:dx<0)){finish(true);return;}
            pan.dragging=true;drawer.classList.add('dragging');
        }
        pan.dx=dx;
        const progress=Math.min(1,Math.max(0,(pan.open?1:0)+dx/pan.width));
        drawer.style.transform='translateX('+((progress-1)*100)+'%)';
        shade.style.opacity=String(progress);
        return true;
    }
    document.addEventListener('touchend',function(e){
        if(!pan)return;
        // A quick flick may have only one move before the final coordinate.
        if(e.changedTouches.length)trackDrawer(e.changedTouches[0]);
        finish(false);
    },{passive:true});
    document.addEventListener('touchcancel',()=>finish(true),{passive:true});
    window.addEventListener('pagehide',()=>{finish(true);closeSidebar();});
});

async function fetchGroupPreview(id,signal){
    var r=await fetch('/api/group/preview?id='+encodeURIComponent(id),{cache:'no-store',signal:signal});
    var d={};try{d=await r.json();}catch(e){}
    if(!r.ok||d.error){var err=new Error(d.error||('HTTP '+r.status));err.status=r.status;throw err;}
    var g=d.group;
    if(!g||String(g.id)!==id||!(/^[0-9a-f]{64}$/).test(g.signature||''))throw new Error('Could not verify this group. Please try again.');
    return g;
}
function targetEscape(value){
    return String(value == null ? '' : value).replace(/[&<>"']/g,function(c){return '&#'+c.charCodeAt(0)+';';});
}
function targetPreviewHtml(g){
    var url=String(g.cover||''),safe=url.indexOf('/api/thumb?')===0||url.indexOf('/api/group/thumb?')===0;
    var image=safe?'<img src="'+targetEscape(url)+'" alt="Group thumbnail" onerror="this.hidden=true;this.parentElement.nextElementSibling.textContent=&quot;No image&quot;">':'';
    var kind=g.group_type==='series'?'Series / episodes':'Quality versions';
    return '<div class="target-preview"><div class="target-head"><div class="target-image-wrap">'+
        '<div class="target-image"><span aria-hidden="true">&#127916;</span>'+image+'</div><small>'+targetEscape(safe?(g.cover_label||'Preview'):'No image')+'</small></div>'+
        '<div class="target-meta"><span class="target-overline">Destination group</span><div class="target-name">'+targetEscape(g.name||'Untitled group')+'</div>'+
        '<div class="target-badges"><span class="target-badge id">GROUP #'+targetEscape(g.id)+'</span><span class="target-badge kind">'+targetEscape(kind)+'</span>'+
        '<span class="target-badge">'+targetEscape(g.count)+' files</span></div></div></div></div>';
}
var activeFid = '', activeCol = '', cropperInstance = null, fileSaveInProgress = false, fileImageReading = false;
var fileEditorSeq=0,fileEditorLoaded=false,fileGroupReady=false,fileEditorGroup='',fileEditorTarget=null,fileGroupSeq=0,fileGroupAbort=null;

// A preview and the main grid can display the same file at once.
function handleThumbError(img) {
    var card=img.closest('.file-card'), box=img.closest('.poster-box');
    if(!card||!box||img._retryPending)return;
    var tries=img._thumbRetries||0;
    img.style.opacity='0';
    if(tries>=8){
        if(!box.querySelector('.thumb-error')){
            var error=document.createElement('div');
            error.className='thumb-error';
            error.style.cssText='position:absolute;inset:0;display:grid;place-items:center;background:#1f1f1f;font-size:11px;color:var(--muted)';
            error.textContent='Thumbnail failed to load';
            box.appendChild(error);
        }
        return;
    }
    var col='primary';
    try{col=new URL(img.src,location.origin).searchParams.get('col')||col;}catch(_){}
    img._thumbRetries=tries+1;
    img._retryPending=true;
    img.onload=function(){
        img.style.opacity='1';
        img._thumbRetries=0;
        img._retryPending=false;
        img.onload=null;
        var error=box.querySelector('.thumb-error');
        if(error)error.remove();
    };
    setTimeout(function(){
        if(!img.isConnected||!img._retryPending)return;
        img._retryPending=false;
        img.src=freshThumbUrl(card.dataset.fid,col);
    },Math.min(15000,2000+tries*2000));
}

function freshThumbUrl(fileId, col) {
    return '/api/thumb?file_id='+encodeURIComponent(fileId)+'&col='+encodeURIComponent(col||'primary')+'&v='+Date.now()+'-'+Math.random().toString(36).slice(2);
}
function openSavedResult(path){
    if(typeof path!=='string'||path[0]!=='/'||path[1]==='/')throw new Error('Saved, but could not open the result.');
    window.location.assign(path);
}
var _tt;
function showToast(m,t){
    t=t||'success';
    var x=document.getElementById('toast');
    if(!x){x=document.createElement('div');x.id='toast';x.className='toast';document.body.appendChild(x);}
    x.textContent=m;x.className='toast '+t+' show';
    clearTimeout(_tt);
    _tt=setTimeout(function(){x.classList.remove('show');},3000);
}

function setFileMenu(card,open){
    card.classList.toggle('admin-active',open);
    var trigger=card.querySelector('.file-poster-trigger')||card.querySelector('.text-file-trigger')||(card.matches('.text-file-trigger')?card:null);
    if(trigger)trigger.setAttribute('aria-expanded',open?'true':'false');
}
function setGroupMenu(card,open){
    card.classList.toggle('grp-active',open);
    card.querySelectorAll(':scope > .grp-master .group-poster-trigger,:scope > .grp-master .grp-textinfo[role=button],:scope > .grp-openhead[data-text-trigger]').forEach(function(b){b.setAttribute('aria-expanded',open?'true':'false');});
}
function toggleAdminBtns(card,e){
    if(e)e.stopPropagation();if(!card)return;
    var isActive=card.classList.contains('admin-active');
    document.querySelectorAll('.grp-card.grp-active').forEach(function(c){setGroupMenu(c,false);});
    document.querySelectorAll('.file-card.admin-active').forEach(function(c){setFileMenu(c,false);});
    if(!isActive)setFileMenu(card,true);
}
function textFileClick(card,e){
    if(e.target.closest('.fc-name,.text-admin-row'))return;
    toggleAdminBtns(card,e);
}
function textFileKey(card,e){
    if(e.target!==card||!(e.key==='Enter'||e.key===' '))return;
    e.preventDefault();e.stopPropagation();
    if(typeof selMode!=='undefined'&&selMode&&typeof toggleSel==='function')toggleSel(card);
    else toggleAdminBtns(card,e);
}

function posterTap(card,e){
    if(e)e.stopPropagation();if(!card)return;
    if(card.querySelector('.poster-admin')){toggleAdminBtns(card,e);return;}
    var was=card.classList.contains('group-peek');
    document.querySelectorAll('.file-card.group-peek').forEach(function(c){c.classList.remove('group-peek');});
    if(!was)card.classList.add('group-peek');
}
function sgWatch(fid){
    window.open('/setup_stream?file_id='+encodeURIComponent(fid||'')+'&mode=watch','_blank','noopener');
}
function sgEsc(x){return String(x==null?'':x).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');}
function sgThumbUrl(it){
    return '/api/thumb?file_id='+encodeURIComponent(it.file_id||'')+'&col='+encodeURIComponent(it.thumb_col||'master')+'&v='+encodeURIComponent(it.thumb_revision||'0');
}
function sgBuildGroup(d){
    
    var g0=d.group||{},isSeries=(g0.type==='series')||!!(d.episodes&&d.episodes.length);
    var raws=[];
    if(d.episodes&&d.episodes.length){
        d.episodes.forEach(function(ep,ei){
            var key=String(ep.key||'').replace(/^episode:/,'');
            if(!key||mediaEpisodeCode(key)!==key)key='preview-'+ei;
            (ep.items||[]).forEach(function(it){
                raws.push({it:it,epKey:key,epLabel:ep.custom||ep.label||('E'+(ei+1)),pos:ei+1});
            });
        });
    }else{
        (d.items||[]).forEach(function(it,ii){raws.push({it:it,epLabel:'',pos:ii+1});});
    }
    var variants=raws.map(function(r){
        var it=r.it,fid=String(it.file_id||'');
        return {
            file_id:fid,
            name:it.name||'Untitled',
            size:it.size||'',
            duration:it.duration||'',
            res:it.label||it.res||'',
            raw_collection:it.thumb_col||'master',
            tg_thumb:sgThumbUrl(it),
            gid:String(g0.id||''),
            group_type:isSeries?'series':String(g0.type||'quality'),
            episode_detected_label:r.epKey||'',
            episode_custom_label:r.epLabel!==r.epKey?r.epLabel:'',
            episode_label:r.epLabel,
            episode_position:r.pos
        };
    });
    var chips=Object.create(null);
    if(isSeries){
        raws.forEach(function(r){if(r.epLabel)chips[r.epLabel]=(chips[r.epLabel]||0)+1;});
    }else{
        (d.items||[]).forEach(function(it){var l=it.label||'';if(l)chips[l]=(chips[l]||0)+1;});
    }
    var common='';
    if(variants.length&&variants.every(function(v){return v.duration&&v.duration===variants[0].duration;}))common=variants[0].duration;
    return {
        key:'sg-'+String(g0.id||'0'),
        gid:String(g0.id||''),
        num:g0.num,episode_meta:g0.episode_meta||{},
        name:g0.name||'',
        title:sgEsc(g0.name||('Group '+(g0.num||g0.id||''))),
        group_type:isSeries?'series':String(g0.type||'quality'),
        count:variants.length,
        episode_count:isSeries?(g0.episode_count||(d.episodes||[]).length||variants.length):null,
        chips:Object.keys(chips).map(function(l){return {label:l,count:chips[l]};}),
        duration:common,
        tg_thumb:variants.length?variants[0].tg_thumb:'',
        variants:variants,
        manual:false,
        read_only_group:true,
        truncated:!!g0.truncated
    };
}
function sgRow(it,epLabel,group){
    
    var mode=(typeof pMode!=='undefined'&&pMode)?pMode:'tg';
    var raw=String(it.file_id||'');
    var f={
        file_id:raw,
        name:it.name||'Untitled',
        size:it.size||'',
        duration:it.duration||'',
        res:it.label||it.res||'',
        tg_thumb:sgThumbUrl(it),
        raw_collection:it.thumb_col||'master',
        gid:(group&&group.id)||'',
        group_type:(group&&group.type)||'',
        episode_label:epLabel||''
    };
    var card=(typeof renderMediaFile==='function')
        ? renderMediaFile(f,mode,{nested:true,play:"sgWatch(this.closest('.file-card').dataset.fid)"})
        : '<div style="padding:12px;font-size:13px;font-weight:600">'+sgEsc(f.name)+'</div>';
    var fid=encodeURIComponent(raw);
    return '<div class="sgm-item">'+card+'<div class="sgm-actions">'+
        '<a class="sgm-watch" href="/setup_stream?file_id='+fid+'&mode=watch" target="_blank" rel="noopener">&#9654; Watch</a>'+
        '<a class="sgm-dl" href="/setup_stream?file_id='+fid+'&mode=download">&#11015; Download</a>'+
        '</div></div>';
}
var activeGroupPreview=null;
function closeGroupPreview(restoreFocus){
    var view=activeGroupPreview;
    if(!view)return;
    activeGroupPreview=null;
    view.controller.abort();
    clearTimeout(view.timer);
    if(view.panel){
        view.panel.querySelectorAll('[data-gk]').forEach(function(el){
            var key=el.dataset.gk;
            if(typeof openGroups!=='undefined')delete openGroups[key];
            if(typeof GROUP_DATA!=='undefined')delete GROUP_DATA[key];
        });
        stopLibraryAnimation(view.panel);
        view.panel.remove();
    }
    view.card.style.display=view.display;
    view.btn.textContent=view.label;
    view.btn.removeAttribute('aria-busy');
    view.btn.setAttribute('aria-expanded','false');
    var target=view.btn.offsetWidth?view.btn:view.card.querySelector('.fc-name');
    if(restoreFocus&&view.card.isConnected&&target)target.focus({preventScroll:true});
}
async function toggleShowGroup(btn,fid){
    var card=btn.closest('.file-card');
    if(!card||!card.isConnected||card.closest('.grp-card,.sg-inline'))return;
    var same=activeGroupPreview&&activeGroupPreview.card===card;
    closeGroupPreview(false);
    if(same)return;
    var view=activeGroupPreview={card:card,btn:btn,label:btn.textContent,display:card.style.display,controller:new AbortController()};
    btn.setAttribute('aria-busy','true');
    btn.textContent='Loading…';
    view.timer=setTimeout(function(){view.controller.abort();},10000);
    try{
        var response=await fetch('/api/file/switches?file_id='+encodeURIComponent(fid),{cache:'no-store',signal:view.controller.signal});
        if(!response.ok)throw Error('Group lookup failed');
        var d=await response.json();
        if(activeGroupPreview!==view)return;
        if(!card.isConnected){closeGroupPreview(false);return;}
        var g=d&&d.group?sgBuildGroup(d):null;
        if(!g||!g.variants.length){
            closeGroupPreview(false);showToast('This group is no longer available. Refresh the list.','error');return;
        }
        var panel=view.panel=document.createElement('div');
        panel.className='sg-inline';
        panel._closePreview=function(){closeGroupPreview(true);};
        if(typeof groupHtml==='function'&&typeof openGroups!=='undefined'&&typeof renderMediaFile==='function'){
            openGroups[g.key]=1;
            panel.innerHTML=groupHtml(g);
        }else{
            var rows=[];
            if(d.episodes&&d.episodes.length){
                d.episodes.forEach(function(ep){
                    (ep.items||[]).forEach(function(it){rows.push(sgRow(it,ep.label||ep.custom||'',d.group));});
                });
            }else{
                (d.items||[]).forEach(function(it){rows.push(sgRow(it,'',d.group));});
            }
            panel.innerHTML=rows.join('');
            var cb=document.createElement('button');
            cb.type='button';cb.className='sgm-close';cb.textContent='Close group';
            cb.onclick=panel._closePreview;panel.prepend(cb);
        }
        var focus=btn===document.activeElement;
        card.after(panel);
        card.style.display='none';
        btn.setAttribute('aria-expanded','true');
        btn.removeAttribute('aria-busy');
        animateLibrary(panel);
        var head=panel.querySelector('.grp-open-title,.sgm-close');
        if(focus&&head)head.focus({preventScroll:true});
    }catch(err){
        if(activeGroupPreview!==view)return;
        closeGroupPreview(false);
        showToast('Could not load the group. Please try again.','error');
    }finally{
        clearTimeout(view.timer);
    }
}
document.addEventListener('click',function(){
    document.querySelectorAll('.file-card.admin-active').forEach(function(c){setFileMenu(c,false);});
    document.querySelectorAll('.file-card.group-peek').forEach(function(c){c.classList.remove('group-peek');});
});

async function deleteFile(fid,col){
    var copies=[col];
    try{
        var r=await fetch('/api/file_copies?file_id='+encodeURIComponent(fid));
        if(r.ok){var d=await r.json();if(d&&d.copies&&d.copies.length)copies=d.copies;}
    }catch(e){}
    deleteScopeModal(fid,col,copies);
}
function deleteScopeModal(fid,col,copies){
    var old=document.getElementById('deleteScopeModal');if(old)old.remove();
    var labels={primary:'Primary',cloud:'Cloud',archive:'Archive',master:'All'};
    var sources=['primary','cloud','archive'].filter(function(c){return copies.indexOf(c)>=0;});
    var opts=[{k:'all',t:'Delete from everywhere',d:'Every collection copy goes to the Recycle Bin.'}];
    if(copies.indexOf('master')>=0)opts.push({k:'master',t:'Hide from All only',d:'Hide from Search and groups; other collection copies stay safe.'});
    sources.forEach(function(c){opts.push({k:c,t:'From '+labels[c]+' only',d:'Move only this copy to the Recycle Bin.'});});
    if(sources.length)opts.push({k:'permanent',t:'Direct permanent delete',d:'Delete one selected collection copy without sending it to the Recycle Bin.'});
    var def=opts.some(function(o){return o.k===col;})?col:'all';
    var rows=opts.map(function(o){return '<label class="delete-choice"><input type="radio" name="delScope" value="'+o.k+'"'+(o.k===def?' checked':'')+'><span><b>'+o.t+'</b><small>'+o.d+'</small></span></label>';}).join('');
    var options=sources.map(function(c){return '<option value="'+c+'"'+(c===col?' selected':'')+'>'+labels[c]+'</option>';}).join('');
    var wrap=document.createElement('div');wrap.id='deleteScopeModal';wrap.className='delete-dialog';
    wrap.setAttribute('role','dialog');wrap.setAttribute('aria-modal','true');wrap.setAttribute('aria-labelledby','dsTitle');
    wrap.innerHTML='<div class="delete-dialog-card"><div id="dsChoose"><h2 id="dsTitle">Delete — from where?</h2><p>Choose what to delete. Permanent delete cannot be undone.</p>'+rows+
        '<div id="dsSourceWrap" hidden><label for="dsSource">Collection to permanently delete</label><select class="delete-select" id="dsSource">'+options+'</select></div></div>'+
        '<div id="dsConfirm" hidden><h2 id="dsConfirmTitle">Delete permanently?</h2><p id="dsWarning"></p><p>This removes the library record, not the original Telegram media.</p></div>'+
        '<div class="delete-dialog-actions"><button type="button" id="dsCancel">Cancel</button><button type="button" class="danger" id="dsGo">Continue</button></div></div>';
    var previous=document.activeElement,stage='choose',pending=false;
    document.body.appendChild(wrap);
    var go=wrap.querySelector('#dsGo'),cancel=wrap.querySelector('#dsCancel'),select=wrap.querySelector('#dsSource');
    function close(){if(pending)return;wrap.remove();document.removeEventListener('keydown',keyHandler);if(previous&&previous.isConnected)previous.focus();}
    function selected(){var p=wrap.querySelector('input[name=delScope]:checked');return p?p.value:'all';}
    function keyHandler(e){
        if(pending)return;
        if(e.key==='Escape'){e.preventDefault();if(stage==='confirm'){stage='choose';wrap.setAttribute('aria-labelledby','dsTitle');wrap.querySelector('#dsConfirm').hidden=true;wrap.querySelector('#dsChoose').hidden=false;go.textContent='Continue';cancel.textContent='Cancel';go.focus();}else close();}
        if(e.key==='Tab'){
            var focus=Array.from(wrap.querySelectorAll('input:not([disabled]),select:not([disabled]),button:not([disabled])')).filter(function(x){return x.offsetParent!==null;});
            var i=focus.indexOf(document.activeElement);if(focus.length&&((e.shiftKey&&i<=0)||(!e.shiftKey&&(i===focus.length-1||i<0)))){e.preventDefault();focus[e.shiftKey?focus.length-1:0].focus();}
        }
    }
    document.addEventListener('keydown',keyHandler);
    wrap.addEventListener('change',function(){wrap.querySelector('#dsSourceWrap').hidden=selected()!=='permanent';});
    wrap.addEventListener('click',function(e){if(e.target===wrap)close();});
    cancel.onclick=function(){if(stage==='confirm'){stage='choose';wrap.setAttribute('aria-labelledby','dsTitle');wrap.querySelector('#dsConfirm').hidden=true;wrap.querySelector('#dsChoose').hidden=false;go.textContent='Continue';cancel.textContent='Cancel';go.focus();}else close();};
    go.onclick=async function(){
        if(pending)return;
        var scope=selected(),permanent=scope==='permanent';
        if(permanent&&stage==='choose'){
            stage='confirm';wrap.setAttribute('aria-labelledby','dsConfirmTitle');wrap.querySelector('#dsChoose').hidden=true;wrap.querySelector('#dsConfirm').hidden=false;
            wrap.querySelector('#dsWarning').textContent='The active '+labels[select.value]+' copy will be permanently deleted without entering the Recycle Bin. Other collections and existing Recycle Bin entries stay safe.';
            go.textContent='Delete permanently';cancel.textContent='Back';cancel.focus();return;
        }
        if(permanent)scope=select.value;
        pending=true;go.disabled=true;cancel.disabled=true;
        try{
            var r=await fetch('/api/delete',{method:'POST',body:JSON.stringify({file_id:fid,scope:scope,permanent:permanent}),headers:{'Content-Type':'application/json'}});
            var res=await r.json();pending=false;close();
            if(res.success){showToast(permanent?'🗑️ '+labels[scope]+' copy permanently deleted':scope==='master'?'📚 Removed from All (other copies safe)':'♻️ File moved to Recycle Bin');refreshGridAfterEdit();}
            else{showToast(res.error||'Delete failed!','error');refreshGridAfterEdit();}
        }catch(e){pending=false;close();showToast('Delete failed. Check the library before retrying.','error');refreshGridAfterEdit();}
    };
    cancel.focus();
}

function setFileEditPreview(fid,col){
    var box=document.getElementById('emPreviewBox');box.style.display='flex';box.textContent='';
    var img=document.createElement('img');img.className='t-prev-img';img.alt='Current thumbnail';
    img.onerror=function(){box.textContent='No thumbnail available';};img.src=freshThumbUrl(fid,col);box.appendChild(img);
}
function editFile(fid, col, encName, encCaption){
    if(fileSaveInProgress)return;
    var currentName=decodeURIComponent(encName);
    var currentCaption=(encCaption&&encCaption!=='undefined')?decodeURIComponent(encCaption):'';
    activeFid=fid;activeCol=col;
    if(cropperInstance){cropperInstance.destroy();cropperInstance=null;}
    document.getElementById('emName').value=currentName;
    document.getElementById('emFile').value='';fileImageReading=false;
    document.getElementById('emImageHelp').textContent='Optional · Choose a new image and adjust its crop.';
    document.getElementById('cropContainer').style.display='none';
    var moveSelect=document.getElementById('emMoveCol');
    if(moveSelect){
        var isMaster=col==='master';
        Array.from(moveSelect.options).forEach(function(option){
            if(option.value==='master'){option.hidden=!isMaster;option.disabled=!isMaster;}
            else option.disabled=isMaster;
        });
        moveSelect.value=col;
        document.getElementById('emMoveColHelp').textContent=isMaster?'All is a catalog mirror, not a storage collection. Select Primary, Cloud or Archive in search to edit a specific copy.':'Choose where this file belongs.';
    }
    if(document.getElementById('emAddCaption'))document.getElementById('emAddCaption').value=currentCaption;
    setFileEditPreview(fid,col);
    document.getElementById('editCombinedModal').classList.add('open');
    document.querySelector('#editCombinedModal .file-editor-body').scrollTop=0;
    document.getElementById('emQuality').value='';
    document.getElementById('emGroupId').value='';
    fileEditorGroup='';fileGroupChanged();loadFileEditorDetails();
}

function closeCombinedModal(){
    if(fileSaveInProgress){showToast('Please wait for the save to finish.');return;}
    document.getElementById('editCombinedModal').classList.remove('open');
    ++fileEditorSeq;++fileGroupSeq;if(fileGroupAbort){fileGroupAbort.abort();fileGroupAbort=null;}
    if(cropperInstance){cropperInstance.destroy();cropperInstance=null;}
}

function fileEditorStatus(message,error){var el=document.getElementById('emEditorStatus');el.textContent=message;el.classList.toggle('error',!!error);}
async function loadFileEditorDetails(){
    var seq=++fileEditorSeq,fid=activeFid,col=activeCol;
    fileEditorLoaded=false;fileGroupReady=false;document.getElementById('emSaveBtn').disabled=true;
    document.getElementById('emGroupCheck').disabled=true;document.getElementById('emEditorRetry').hidden=true;
    fileEditorStatus('Loading current quality and group…',false);
    try{
        var r=await fetch('/api/file/editor?file_id='+encodeURIComponent(fid)+'&collection='+encodeURIComponent(col),{cache:'no-store'});
        var d=await r.json().catch(function(){return {};});if(!r.ok)throw new Error(d.error||'Could not load file details.');
        if(seq!==fileEditorSeq)return;
        fileEditorGroup=String(d.group_id||'');document.getElementById('emCurrentGroup').textContent=fileEditorGroup?'Current group: #'+fileEditorGroup:'Current group: None';
        document.getElementById('emQuality').value=d.quality_override||'';
        var resolutionLabel={admin:'Verified by admin',repair:'Verified by library repair',legacy:'Verified from existing thumbnail',failed:'Repair failed · See Failed Files',pending:'Resolution verification pending'};
        document.getElementById('emQualityHelp').textContent=(resolutionLabel[d.resolution_status]||'Quality')+
            (d.detected_quality?' · Detected '+d.detected_quality:'')+'. Save a quality to confirm it manually.';
        fileEditorLoaded=true;fileGroupReady=true;document.getElementById('emSaveBtn').disabled=false;document.getElementById('emGroupCheck').disabled=false;
        fileEditorStatus('',false);
    }catch(e){if(seq!==fileEditorSeq)return;fileEditorStatus(e.message||'Could not load file details.',true);document.getElementById('emEditorRetry').hidden=false;}
}
function fileGroupStatus(message,error){var el=document.getElementById('emGroupStatus');el.textContent=message;el.classList.toggle('error',!!error);}
function fileGroupId(){return document.getElementById('emGroupId').value.trim().replace(/^#/,'').trim();}
function fileGroupChanged(){
    ++fileGroupSeq;if(fileGroupAbort){fileGroupAbort.abort();fileGroupAbort=null;}fileEditorTarget=null;
    document.getElementById('emGroupPreview').hidden=true;document.getElementById('emGroupConfirmWrap').hidden=true;
    document.getElementById('emGroupConfirm').checked=false;document.getElementById('emGroupMove').disabled=true;
    fileGroupStatus('Enter a destination ID and check the group before moving.',false);
}
async function checkFileGroup(){
    if(!fileEditorLoaded||!fileGroupReady||fileSaveInProgress)return;
    fileGroupChanged();var id=fileGroupId(),seq=fileGroupSeq;
    if(!/^[0-9]{1,64}$/.test(id)){fileGroupStatus('Enter a valid numeric group ID.',true);return;}
    if(id===fileEditorGroup){fileGroupStatus('This file is already in group #'+id+'.',true);return;}
    fileGroupStatus('Looking up group #'+id+'…',false);
    var controller=new AbortController();fileGroupAbort=controller;
    try{
        var d=await fetchGroupPreview(id,controller.signal);
        if(seq!==fileGroupSeq||fileGroupId()!==id)return;
        fileEditorTarget=d;
        var preview=document.getElementById('emGroupPreview');preview.innerHTML=targetPreviewHtml(d);
        preview.hidden=false;document.getElementById('emGroupConfirmWrap').hidden=false;
        fileGroupStatus('Review the destination before moving. If the old group has fewer than two files left, it will be dissolved.',false);
    }catch(e){if(e.name!=='AbortError'&&seq===fileGroupSeq)fileGroupStatus(e.message||'Could not load group.',true);}
    finally{if(fileGroupAbort===controller)fileGroupAbort=null;}
}
function fileGroupConfirmChanged(){document.getElementById('emGroupMove').disabled=!(fileEditorTarget&&fileGroupId()===fileEditorTarget.id&&document.getElementById('emGroupConfirm').checked&&!fileSaveInProgress);}
async function moveFileFromEditor(){
    var target=fileEditorTarget;if(fileSaveInProgress||!fileEditorLoaded||!target||fileGroupId()!==target.id||!document.getElementById('emGroupConfirm').checked)return;
    fileSaveInProgress=true;document.getElementById('emSaveBtn').disabled=true;document.getElementById('emGroupCheck').disabled=true;document.getElementById('emGroupMove').disabled=true;document.getElementById('emGroupId').disabled=true;document.getElementById('emGroupConfirm').disabled=true;
    try{
        var r=await fetch('/api/group/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({group_id:target.id,items:[{id:activeFid}],expected_target:target.signature})});
        var d=await r.json().catch(function(){return {};});if(!r.ok||!d.success)throw new Error(d.code==='target_changed'?'Destination changed. Check the group again.':(d.error||'Move failed.'));
        if(typeof reconcileMovedFiles==='function')reconcileMovedFiles([activeFid],target.id);
        fileEditorGroup=String(d.group_id||target.id);document.getElementById('emCurrentGroup').textContent='Current group: #'+fileEditorGroup;
        document.getElementById('emGroupId').value='';fileGroupChanged();fileGroupStatus('Moved to group #'+fileEditorGroup+'. Other edits still need to be saved.',false);refreshGridAfterEdit();
    }catch(e){
        fileGroupChanged();fileGroupReady=false;refreshGridAfterEdit();
        try{
            var state=await fetch('/api/file/editor?file_id='+encodeURIComponent(activeFid)+'&collection='+encodeURIComponent(activeCol),{cache:'no-store'});
            var current=await state.json();if(!state.ok)throw new Error('Lookup failed');
            fileEditorGroup=String(current.group_id||'');document.getElementById('emCurrentGroup').textContent=fileEditorGroup?'Current group: #'+fileEditorGroup:'Current group: None';fileGroupReady=true;
            fileGroupStatus((e.message||'Move failed.')+' Check the latest group before retrying.',true);
        }catch(syncError){fileGroupStatus((e.message||'Move failed.')+' Could not refresh the file’s group; close and reopen this editor before trying another move.',true);}
    }
    finally{fileSaveInProgress=false;document.getElementById('emSaveBtn').disabled=false;document.getElementById('emGroupCheck').disabled=!fileGroupReady;document.getElementById('emGroupId').disabled=false;document.getElementById('emGroupConfirm').disabled=false;}
}



function createThumbCropper(img){
    var lib=window.Cropper;
    if(!lib||typeof lib.Cropper!=='function'||!lib.DEFAULT_TEMPLATE)return null;
    var template=lib.DEFAULT_TEMPLATE.replace('initial-coverage="0.5" movable resizable',
        'aspect-ratio="1.7777777777777777" movable resizable keyboard');
    var cropper=new lib.Cropper(img,{template:template});
    var selection=cropper.getCropperSelection(),image=cropper.getCropperImage(),canvas=cropper.getCropperCanvas();
    if(!selection||!image||!canvas){cropper.destroy();throw new Error('Could not initialize crop tool.');}
    function contains(rect,sel){return sel.x>=rect.x-1&&sel.y>=rect.y-1&&sel.x+sel.width<=rect.x+rect.width+1&&sel.y+sel.height<=rect.y+rect.height+1;}
    
    
    cropper.thumbReady=image.$ready().then(function(){return new Promise(function(resolve){requestAnimationFrame(resolve);});}).then(function(){
        if(!canvas.isConnected)return;
        var ir=image.getBoundingClientRect(),cr=canvas.getBoundingClientRect();
        var width=Math.min(ir.width,ir.height*16/9,cr.width,cr.height*16/9)*0.8,height=width*9/16;
        if(width<1||height<1)throw new Error('The image is not ready to crop. Please try again.');
        selection.$change(ir.left-cr.left+(ir.width-width)/2,ir.top-cr.top+(ir.height-height)/2,width,height);
        selection.addEventListener('change',function(e){
            var r=image.getBoundingClientRect(),c=canvas.getBoundingClientRect();
            if(!contains({x:r.left-c.left,y:r.top-c.top,width:r.width,height:r.height},e.detail))e.preventDefault();
        });
        image.addEventListener('change',function(e){
            if(selection.width&&selection.height&&!contains(e.detail,selection))e.preventDefault();
        });
    });
    
    cropper.thumbReady.catch(function(){});
    return cropper;
}
async function exportThumbCrop(cropper){
    var selection=cropper.getCropperSelection(),image=cropper.getCropperImage();
    if(!selection||!image)throw new Error('The image is not ready to crop. Please try again.');
    await cropper.thumbReady;
    if(!selection.width||!selection.height)throw new Error('The image is not ready to crop. Please try again.');
    var canvas=await selection.$toCanvas({width:1280,height:720});
    if(!canvas)throw new Error('Could not prepare the thumbnail.');
    
    
    var output=document.createElement('canvas');output.width=1280;output.height=720;
    output.getContext('2d').drawImage(canvas,0,0,1280,720);
    var blob=await new Promise(function(resolve){output.toBlob(resolve,'image/jpeg',0.9);});
    if(!blob)throw new Error('Could not prepare the thumbnail.');
    return blob;
}
function handleLocalPreview(input){
    if(!input.files||!input.files[0])return;
    var selected=input.files[0],reader=new FileReader();fileImageReading=true;
    document.getElementById('emImageHelp').textContent='Selected: '+selected.name;
    reader.onload=function(e){
        if(!input.files||input.files[0]!==selected||!document.getElementById('editCombinedModal').classList.contains('open'))return;
        fileImageReading=false;
        if(cropperInstance){cropperInstance.destroy();cropperInstance=null;}
        var img=document.createElement('img');img.id='cropImage';img.alt='Selected thumbnail';img.style.maxWidth='100%';img.src=e.target.result;
        if(window.Cropper&&typeof window.Cropper.Cropper==='function'){
            document.getElementById('emPreviewBox').style.display='none';
            var cropWrap=document.getElementById('cropContainer');cropWrap.style.display='block';cropWrap.replaceChildren(img);
            cropperInstance=createThumbCropper(img);
        }else{
            var box=document.getElementById('emPreviewBox');box.style.display='flex';box.replaceChildren(img);
            showToast('Crop tool unavailable; the original image will be uploaded.');
        }
    };
    reader.onerror=function(){if(input.files&&input.files[0]===selected){fileImageReading=false;input.value='';showToast('Could not read the selected image.','error');}};
    reader.readAsDataURL(selected);
}

async function saveAllChanges(){
    if(fileSaveInProgress||!fileEditorLoaded)return;
    if(fileImageReading){showToast('Please wait for the image to load.','error');return;}
    var fid=activeFid,col=activeCol,newName=document.getElementById('emName').value.trim();
    var caption=document.getElementById('emAddCaption').value.trim(),moveCol=document.getElementById('emMoveCol').value;
    if(!newName){showToast('File name cannot be empty!','error');return;}
    var btn=document.getElementById('emSaveBtn'),fileInput=document.getElementById('emFile');
    var thumbUpdated=false,writeAttempted=false,finished=false,moved=false;
    async function saveMetadata(){
        var payload={file_id:fid,collection:col,new_name:newName,add_caption:caption,target_collection:moveCol,quality_override:document.getElementById('emQuality').value.trim()};
        writeAttempted=true;
        var r=await fetch('/api/edit_name',{method:'POST',body:JSON.stringify(payload),headers:{'Content-Type':'application/json'}});
        var res=await r.json().catch(function(){return {};});
        if(!r.ok||!res.success)throw new Error(res.error||'Metadata update failed.');
    }
    fileSaveInProgress=true;btn.disabled=true;btn.textContent='Saving…';
    try{
        // A move collision must be rejected before an optional thumbnail upload
        // can update other copies. After a successful move, retries use its new source.
        if(moveCol!==col){
            await saveMetadata();
            const previous=col;
            moved=true;col=moveCol;activeCol=moveCol;
            if(typeof reconcileMovedFiles==='function')reconcileMovedFiles([fid],null,previous);
        }
        if(fileInput.files&&fileInput.files[0]){
            var blob=fileInput.files[0];
            if(cropperInstance){
                blob=await exportThumbCrop(cropperInstance);
            }
            var fd=new FormData();fd.append('file_id',fid);fd.append('collection',col);fd.append('image',blob,'poster.jpg');
            writeAttempted=true;
            var upRes=await fetch('/api/upload_thumb',{method:'POST',body:fd});
            var upData=await upRes.json().catch(function(){return {};});
            if(upData.success||upData.partial){
                thumbUpdated=true;
                if(cropperInstance){cropperInstance.destroy();cropperInstance=null;}
                fileInput.value='';document.getElementById('emImageHelp').textContent='Optional · Choose a new image and adjust its crop.';document.getElementById('cropContainer').style.display='none';setFileEditPreview(fid,col);
            }
            if(!upRes.ok||!upData.success)throw new Error(upData.error||'Thumbnail upload failed.');
        }
        if(!moved)await saveMetadata();
        finished=true;fileSaveInProgress=false;closeCombinedModal();
        showToast('✨ File updated successfully!');
    }catch(e){
        showToast((moved?'File moved, but thumbnail update failed: ':thumbUpdated?'Thumbnail saved, but other changes failed: ':'')+(e.message||'Network error. Please retry.'),'error');
    }finally{
        fileSaveInProgress=false;btn.disabled=false;btn.textContent='Save Changes';
        
        
        if(writeAttempted||finished)refreshGridAfterEdit();
    }
}

var libraryChangeKey='yourx:library-change';
function readLibraryChange(){
    try{return localStorage.getItem(libraryChangeKey);}catch(_){return null;}
}
var seenLibraryChange=readLibraryChange();
function checkLibraryChange(){
    if(document.hidden||typeof doSearch!=='function'||!document.getElementById('results'))return;
    var current=readLibraryChange();
    if(!current||current===seenLibraryChange)return;
    seenLibraryChange=current;
    reloadEditedGrid();
}
window.addEventListener('storage',function(e){if(e.key===libraryChangeKey)checkLibraryChange();});
window.addEventListener('pageshow',checkLibraryChange);
document.addEventListener('visibilitychange',checkLibraryChange);
function refreshGridAfterEdit() {
    try{
        seenLibraryChange=Date.now()+'-'+Math.random();
        localStorage.setItem(libraryChangeKey,seenLibraryChange);
    }catch(_){}
    return reloadEditedGrid();
}
function reloadEditedGrid() {
    if(activeGroupPreview)closeGroupPreview(false);
    if(typeof window.recycleRefreshAfterEdit==='function')return window.recycleRefreshAfterEdit();
    if(typeof doSearch==='function')return doSearch(curOff,true,true);
    if(typeof triggerActorSearchAjax==='function')return triggerActorSearchAjax(true);
    window.location.reload();
}
function resetCatalogZoom(){
    document.querySelectorAll('.zoom-source').forEach(function(card){
        if(card.getAnimations)card.getAnimations().forEach(function(a){a.cancel();});
        card.classList.remove('zoom-source','zoom-wide','is-opening');
        card.style.removeProperty('--zoom-target');
    });
}
function beginCatalogZoom(card,url){
    var photo=card.querySelector('.act-poster');
    if(!photo||!photo.naturalWidth||matchMedia('(prefers-reduced-motion: reduce)').matches)return;
    var rect=photo.parentElement.getBoundingClientRect();
    if(!rect.width||!rect.height)return;
    resetCatalogZoom();
    var wide=url.startsWith('/post/');
    var width=wide?Math.min(innerWidth-24,1052):innerWidth<=767?innerWidth-58:240;
    var height=wide?width*9/16:width*4/3;
    var top=(document.querySelector('.topbar')?.getBoundingClientRect().bottom||64)+(wide?8:150);
    var x=innerWidth/2,y=top+height/2;
    if(innerWidth>767&&!wide)x=Math.max(0,(innerWidth-1200)/2)+165;
    var scale=width/rect.width;
    if(wide)card.classList.add('zoom-wide');
    var box=card.getBoundingClientRect();
    scale*=box.width/card.offsetWidth;
    var tx=x-box.left-box.width/2-(rect.left+rect.width/2-box.left-box.width/2)*scale;
    var ty=y-box.top-box.height/2-(rect.top+rect.height/2-box.top-box.height/2)*scale;
    card.style.setProperty('--zoom-target','translate('+tx+'px,'+ty+'px) scale('+scale+')');
    card.classList.add('zoom-source');
    clearTimeout(window.catalogZoomTimeout);
    window.catalogZoomTimeout=setTimeout(resetCatalogZoom,4000);
    try{sessionStorage.setItem('catalogZoom',JSON.stringify({path:url,time:Date.now()}));}catch(_){}
}
function finishCatalogZoom(transition){
    // Skipped cross-document animations reject ready, even on normal navigation.
    if(transition)transition.ready.catch(function(error){
        if(error.name!=='AbortError')console.warn('Catalog transition unavailable',error);
    });
    var start;
    try{
        start=JSON.parse(sessionStorage.getItem('catalogZoom'));
        sessionStorage.removeItem('catalogZoom');
    }catch(_){}
    var photo=document.querySelector('#actorMasterAvatarImage,.post-art img');
    if(!photo||!start||start.path!==location.pathname||Date.now()-start.time>5000||
       matchMedia('(prefers-reduced-motion: reduce)').matches){
        if(transition)transition.skipTransition();
        return;
    }
    var root=document.documentElement,overview=photo.closest('#tab-info');
    if(overview){
        overview.style.animation='none';
        var tabs=document.querySelector('.actor-tab-bar');
        if(tabs)tabs.addEventListener('click',function(){overview.style.removeProperty('animation');},{once:true});
    }
    // The list already animated. Never start another zoom on image load.
    if(!transition)return;
    root.classList.add('catalog-zoom');
    photo.style.viewTransitionName='catalog-photo';
    function reveal(){root.classList.remove('catalog-wait');}
    if(!photo.complete){
        root.classList.add('catalog-wait');
        photo.decode().then(reveal,reveal);
    }
    function cleanup(){
        reveal();
        root.classList.remove('catalog-zoom');
        photo.style.removeProperty('view-transition-name');
    }
    transition.finished.then(cleanup,cleanup);
}
window.addEventListener('pagereveal',function(e){finishCatalogZoom(e.viewTransition);});
if(!('onpagereveal' in window))document.addEventListener('DOMContentLoaded',function(){finishCatalogZoom(null);});
function openCatalogCard(el,url,ev){
    if(!url)return;
    if(ev&&(ev.metaKey||ev.ctrlKey||ev.shiftKey||ev.altKey||ev.button===1)){
        window.open(url,'_blank','noopener');return;
    }
    if(el){
        try{beginCatalogZoom(el,url);}catch(_){}
        el.classList.add('is-opening');
    }
    window.location.href=url;
}
function openBackNav(el,ev){
    if(!el)return true;
    var url=el.getAttribute('href');
    if(!url)return true;
    if(ev&&(ev.metaKey||ev.ctrlKey||ev.shiftKey||ev.altKey||ev.button===1))return true;
    el.classList.add('is-backing');
    return true;
}
window.addEventListener('pageshow',function(){
    resetCatalogZoom();
    document.querySelectorAll('.act-card.is-opening').forEach(function(c){
        c.classList.remove('is-opening');delete c.dataset.opening;
    });
    document.querySelectorAll('.back-pill-btn.is-backing').forEach(function(b){
        b.classList.remove('is-backing');delete b.dataset.backing;
    });
});
function initCategoryPickers(root){
    var scope=root||document;
    scope.querySelectorAll('[data-cat-picker]').forEach(function(wrap){
        if(wrap.dataset.catReady==='1')return;
        wrap.dataset.catReady='1';
        var sel=wrap.querySelector('select.cat-native-select'),btn=wrap.querySelector('.cat-cdd-btn'),
            valEl=wrap.querySelector('.cat-cdd-val'),menu=wrap.querySelector('.cat-cdd-menu');
        if(!sel||!btn||!valEl||!menu)return;
        function sync(){
            var cur=sel.value,curText='';
            Array.prototype.forEach.call(sel.options,function(o){if(o.value===cur)curText=o.textContent;});
            valEl.textContent=curText||cur;
            menu.querySelectorAll('.cat-cdd-opt').forEach(function(opt){
                var active=opt.dataset.val===cur;
                opt.classList.toggle('selected',active);
                opt.setAttribute('aria-selected',active?'true':'false');
            });
        }
        function closeMenu(){wrap.classList.remove('open');btn.setAttribute('aria-expanded','false');}
        btn.addEventListener('click',function(e){
            e.preventDefault();e.stopPropagation();
            var willOpen=!wrap.classList.contains('open');
            document.querySelectorAll('[data-cat-picker].open').forEach(function(other){
                other.classList.remove('open');
                var ob=other.querySelector('.cat-cdd-btn');if(ob)ob.setAttribute('aria-expanded','false');
            });
            if(willOpen){wrap.classList.add('open');btn.setAttribute('aria-expanded','true');}
        });
        menu.addEventListener('click',function(e){
            var opt=e.target.closest('.cat-cdd-opt');
            if(!opt)return;
            e.preventDefault();e.stopPropagation();
            sel.value=opt.dataset.val;
            sel.dispatchEvent(new Event('change',{bubbles:true}));
            sync();closeMenu();
            if(e.detail===0)btn.focus();
        });
        sel.addEventListener('change',sync);
        wrap.addEventListener('keydown',function(e){
            if(e.key==='Escape'&&wrap.classList.contains('open')){e.stopPropagation();closeMenu();btn.focus();}
        });
        sync();
    });
}
if(!window._catPickerDocBound){
    window._catPickerDocBound=true;
    document.addEventListener('click',function(e){
        if(!e.target.closest('[data-cat-picker]')){
            document.querySelectorAll('[data-cat-picker].open').forEach(function(w){
                w.classList.remove('open');
                var b=w.querySelector('.cat-cdd-btn');if(b)b.setAttribute('aria-expanded','false');
            });
        }
    });
    document.addEventListener('DOMContentLoaded',function(){initCategoryPickers(document);});
}
"""
)


def _h(html):
    res = web.Response(
        body=html.encode("utf-8", "replace"), content_type="text/html", charset="utf-8"
    )
    res.enable_compression()
    return res


def render_category_picker(
    options, selected_value="", field_class="profile-field", *, required=True
):
    esc = lambda value: html.escape(str(value or ""), quote=True)
    items = list(options)
    selected = str(selected_value or "")
    if selected and all(val != selected for val, _ in items):
        items.insert(0, (selected, selected))
    if not selected and items:
        selected = items[0][0]
    selected_label = next((lbl for val, lbl in items if val == selected), selected)
    select_opts = "".join(
        f'<option value="{esc(val)}"{" selected" if val == selected else ""}>{esc(lbl)}</option>'
        for val, lbl in items
    )
    menu_opts = "".join(
        f'<button type="button" class="cat-cdd-opt{" selected" if val == selected else ""}" data-val="{esc(val)}" role="option" aria-selected="{"true" if val == selected else "false"}">'
        f"<span>{esc(lbl)}</span></button>"
        for val, lbl in items
    )
    return (
        f'<div class="{esc(field_class)}"><span>Category</span>'
        '<div class="cat-cdd" data-cat-picker>'
        f'<select name="category" class="cat-native-select" aria-hidden="true" tabindex="-1"{" required" if required else ""}>{select_opts}</select>'
        '<button type="button" class="cat-cdd-btn" aria-haspopup="listbox" aria-expanded="false">'
        f'<span class="cat-cdd-val">{esc(selected_label)}</span>'
        '<span class="cat-cdd-arrow" aria-hidden="true">&#9660;</span>'
        "</button>"
        f'<div class="cat-cdd-menu" role="listbox">{menu_opts}</div>'
        "</div></div>"
    )


async def get_auth(req):
    return await _session_auth(req.cookies.get("user_session"))


async def get_media_auth(req):
    return await _session_auth(req.cookies.get("admin_media"), "media:")


async def _session_auth(token, prefix=""):
    if not token or ":" in token:
        return None, None
    s_user = prefix + token
    session = temp.USER_SESSIONS.get(s_user)
    if not session:
        try:
            session = await web_db.get_session(s_user)
            if session:
                temp.cache_session(s_user, session)
        except Exception:
            session = None
    if not session or session["expiry"] <= time.time():
        temp.USER_SESSIONS.pop(s_user, None)
        return None, None
    tg_id = int(session["tg_id"])
    if is_bot_admin(tg_id, ADMINS) and tg_id not in temp.BANNED_USERS:
        return "admin", tg_id
    return None, None


def _nav_icon(path):
    return f'<svg class="sb-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="{path}"/></svg>'


NAV_MENU = (
    (
        "dash",
        "/dashboard",
        "M3 10l9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1Z",
        "Home",
    ),
    (
        "posts",
        "/posts",
        "M5 3h14v16a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7h2m0-4v16m4-11h6m-6 4h6m-6 4h4",
        "Posts",
    ),
    ("playlists", "/playlists", "M3 5h18M3 10h11M3 15h7m5-2 7 4-7 4Z", "Playlists"),
    (
        "actors",
        "/actors",
        "M15 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM3 21v-1a6 5 0 0 1 6-5h4a6 5 0 0 1 6 5v1M18 5a4 4 0 0 1 0 7m2 4q2 1 2 4",
        "Actors",
    ),
    ("stats", "/stats", "M4 20V10m8 10V4m8 16v-7", "Database Stats"),
    (
        "failed",
        "/admin/failed-files",
        "M10 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h6M10 3l5 5h-5V3m7 9a5 5 0 1 0 0 10 5 5 0 1 0 0-10Zm0 3v2m0 2h.01",
        "Failed Files",
    ),
    (
        "recycle",
        "/admin/recycle",
        "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15m-9 4v7m4-7v7",
        "Recycle Bin",
    ),
    (
        "profile",
        "/profile",
        "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0ZM6 18.5q6-7 12 0",
        "Profile Settings",
    ),
)

CSS += r"""
/* Editor surfaces */
:is(main.profile-studio,main.post-studio,#grpModal,#editCombinedModal){
 --ink:var(--text);--paper:var(--card);--rubine:var(--accent);
 --tint:color-mix(in srgb,var(--rubine) 8%,var(--paper));--hair:color-mix(in srgb,var(--ink) 12%,transparent);
 --field:color-mix(in srgb,var(--ink) 3%,var(--paper));--mark:color-mix(in srgb,var(--brand-bright) 74%,var(--ink))}
.editor-symbol{width:21px;height:21px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linejoin:round;stroke-linecap:round;flex:none}
main:is(.post-studio,.profile-studio) :is(.post-studio-header,.profile-studio-head){display:flex;align-items:center;gap:13px;margin:0 0 18px}
main:is(.post-studio,.profile-studio) header .back-pill-btn{display:grid;place-items:center;width:auto;min-width:74px;height:40px;font-size:13px;flex:none;border-radius:24px;background:var(--paper);border:1px solid var(--hair);padding:0;color:var(--ink)}
main:is(.post-studio,.profile-studio) header h1,#grpModal .gm-title,#editCombinedModal #fileEditorTitle{font-size:clamp(23px,3vw,29px);line-height:1.18;margin:0;color:var(--ink);letter-spacing:-.045em;font-weight:800}
main:is(.post-studio,.profile-studio) :is(.post-section,.profile-section,.post-summary){border-radius:20px;border:1px solid var(--hair);background:var(--paper);padding:clamp(16px,2vw,24px);box-shadow:0 3px 9px #13192305;margin-bottom:14px}
main.post-studio .post-section-heading,main.profile-studio .profile-section-head,#editCombinedModal .file-editor-section-head{display:flex;align-items:center;gap:10px;margin:0 0 16px}
main.post-studio .post-section-heading h2,main.profile-studio .profile-section-head h2,#editCombinedModal .file-editor-section-head h3{margin:0;font-size:17px;letter-spacing:-.025em;line-height:1.3}
main.post-studio .post-step,main.profile-studio .profile-section-head>span,#editCombinedModal .file-editor-number,#grpModal .gm-symbol,#editCombinedModal .file-symbol{display:grid;place-items:center;flex:none;width:35px;height:35px;background:var(--tint);border-radius:12px;color:var(--mark);border:0}
main.post-studio .post-section:first-child{background:var(--paper);border:1px solid color-mix(in srgb,var(--rubine) 19%,var(--hair))}
main.post-studio .post-section:first-child .post-section-heading{margin-bottom:11px}
main.post-studio #postGroupBrowse,#grpModal #gmSave,#editCombinedModal #emSaveBtn,main.profile-studio .em-save-btn{background:var(--rubine);color:#fff;border:0;border-radius:12px;font-weight:700;min-height:44px}
main.post-studio .post-group-tools{gap:8px}
main.profile-studio .profile-media{display:flex;gap:20px;align-items:center}
main.profile-studio .profile-photo{position:relative;display:grid;place-items:center;border-radius:50%;width:88px;height:88px;background:var(--tint);color:var(--mark);border:3px solid var(--paper);box-shadow:0 0 0 1px var(--hair);cursor:pointer;overflow:visible}
main.profile-studio .profile-photo img{border-radius:50%}
.profile-photo span .editor-symbol{width:40px;height:40px;display:block;stroke-width:1.4}
.profile-photo .photo-badge{position:absolute;right:-3px;bottom:0;background:var(--rubine);color:white;border-radius:50%;border:3px solid var(--paper);display:grid;place-items:center;width:33px;height:33px}
.photo-badge .editor-symbol{width:16px;height:16px}
main.profile-studio .profile-media-copy h2{margin:0 0 5px;font-size:17px}
main.profile-studio .profile-media-copy .profile-help{margin:0;font-size:12px}
.photo-choice{display:inline-flex;position:relative;align-items:center;justify-content:center;border-radius:10px;background:var(--field);color:var(--ink);border:1px solid var(--hair);padding:9px 14px;margin-top:10px;font-weight:700;font-size:13px;overflow:hidden}
main.profile-studio #newProfilePhoto{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer;margin:0}
.photo-choice:focus-within{outline:2px solid var(--mark)}
:is(main.post-studio,main.profile-studio,#editCombinedModal,#grpModal) :is(.post-field,.profile-field,.file-editor-field,.gm-label){font-size:13px;font-weight:700;color:var(--ink);letter-spacing:0}
:is(main.post-studio,main.profile-studio,#editCombinedModal,#grpModal) :is(.post-input,.em-input,.gm-input,.gm-episode-input){font-family:inherit;font-size:14px;min-height:45px;border:1px solid var(--hair);border-radius:12px;background:var(--field);max-width:100%;color:var(--ink)}
:is(main.post-studio,main.profile-studio,#editCombinedModal,#grpModal) :is(.post-input,.em-input,.gm-input,.gm-episode-input):focus{outline:0;border-color:var(--mark);box-shadow:0 0 0 3px var(--tint);background:var(--paper)}
html:has(.edit-modal.open,#playlistPicker:not([hidden]),#rbConflict:not([hidden])),
body:has(.edit-modal.open,#playlistPicker:not([hidden]),#rbConflict:not([hidden])){overflow:hidden}
:is(#grpModal,#editCombinedModal,#actorEditModal,#mergeModal){overflow:hidden;overscroll-behavior:none;padding:10px}
#mergeModal .merge-card{max-height:100%;overflow-y:auto;overscroll-behavior:contain}
#actorEditModal .profile-modal-card,#editCombinedModal .file-editor{display:flex;flex-direction:column;overflow:hidden;max-height:100%;min-height:0;background:var(--paper,var(--card));border-radius:23px}
#actorEditModal .profile-modal-card{padding:0!important}
#actorEditModal .em-title{margin:0;padding:18px 56px 16px 18px;border-bottom:1px solid var(--border)}
#actorEditModal .profile-edit-body{padding:14px}
#actorEditModal .profile-edit-body,#editCombinedModal .file-editor-body{min-height:0;overflow-y:auto;overscroll-behavior:contain;scroll-padding-block:12px}
#actorEditModal .em-title,#editCombinedModal .file-editor-head,#editCombinedModal .file-editor-footer{flex:none}
#editCombinedModal .file-editor-footer{position:static}
.rb-conflict-card,.delete-dialog-card,.playlist-picker-card{overscroll-behavior:contain}
@media(max-height:480px){
 #editCombinedModal .file-editor .file-editor-head,#grpModal .gm-card .gm-heading{padding-block:5px}
 #editCombinedModal .file-editor .file-editor-footer,#grpModal .gm-card .gm-row{padding-block:5px}
 #editCombinedModal .file-editor .em-close{top:8px}
}
#grpModal .gm-card{display:flex;flex-direction:column;padding:0;background:var(--paper);border-radius:23px;overflow:hidden;max-height:100%;min-height:0}
#grpModal .gm-body{min-height:0;overflow-y:auto;overscroll-behavior:none;padding:0 18px 16px;scroll-padding-block:12px}
#grpModal .gm-heading,#grpModal .gm-row{flex:none}
#grpModal .gm-heading>div{min-width:0}
#grpModal .gm-title{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
#grpModal .gm-heading,#editCombinedModal .file-editor-head{display:flex;gap:12px;align-items:center;justify-content:flex-start;background:var(--paper);padding:18px;border-bottom:1px solid var(--hair)}
#grpModal .gm-heading{margin:0}
#grpModal .gm-symbol,#editCombinedModal .file-symbol{width:44px;height:44px;border-radius:15px}
#grpModal .gm-title,#editCombinedModal #fileEditorTitle{font-size:21px;overflow-wrap:anywhere}
#grpModal .gm-sub{margin:2px 0 0;font-size:12px}
#grpModal .gm-close,#editCombinedModal .file-editor .em-close{margin-left:auto;background:var(--field);border-radius:50%;border:1px solid var(--hair);width:36px;height:36px;flex:none;color:var(--ink)}
#editCombinedModal .file-editor-head{padding-right:59px}
#grpModal .gm-label{margin:15px 0 7px}
#grpModal .gm-type-grid{padding:4px;border-radius:14px;background:var(--bg3);gap:3px}
#grpModal .gm-type-option{background:transparent;padding:10px 4px;border:0;text-align:center;display:grid;place-items:center}
#grpModal .gm-type-option strong{font-size:12px;margin:0;font-weight:700}
#grpModal .gm-type-grid input:checked+.gm-type-option{background:var(--paper);box-shadow:0 2px 7px #1417201a}
#grpModal .gm-type-grid input:checked+.gm-type-option strong{color:var(--mark)}
#grpModal .gm-thumbs{grid-template-columns:repeat(2,minmax(0,1fr))}
#grpModal .gm-th{border-radius:12px}
#grpModal .gm-auto{grid-row:1;aspect-ratio:auto;min-height:44px;font-size:13px;text-transform:none;gap:7px;border:1px solid var(--hair);background:var(--field);font-family:inherit}
#grpModal .gm-th.on{border-color:var(--mark);box-shadow:inset 0 0 0 1px var(--mark)}
#grpModal .gm-auto.on{color:var(--mark);background:var(--tint)}
#editCombinedModal .file-editor-content{padding:18px;gap:20px}
#editCombinedModal .file-editor-art{border:0;padding:0}
#editCombinedModal .file-editor-art .em-upload-btn{border-radius:11px;color:var(--mark);background:var(--tint);border:1px dashed var(--mark)}
#editCombinedModal .file-editor-group{padding:18px}
#editCombinedModal .file-editor-field:last-child{margin-bottom:0}
#grpModal .gm-row,#editCombinedModal .file-editor-footer{position:sticky;bottom:0;z-index:5;background:var(--paper);border-top:1px solid var(--hair);padding:12px 16px;gap:8px;box-shadow:0 -5px 16px #181a2406}
#grpModal .gm-row{position:static;margin:0}
#grpModal .gm-row button{font-family:inherit;font-size:13px;min-height:44px;padding:9px 5px;border-radius:12px;font-weight:700}
#grpModal .gm-row #gmSave{flex:1.35}
#grpModal .gm-row button:nth-child(2):not(#gmSave){background:var(--tint)!important;color:var(--mark)}
@media(max-width:600px){
 main:is(.profile-studio,.post-studio){padding:18px 12px 44px}
 #editCombinedModal .file-editor-content{padding:16px}
 #editCombinedModal .file-editor-section+section{border-top:1px solid var(--hair);padding-top:16px}
 #grpModal .gm-body{padding-inline:14px}
 #grpModal .gm-heading,#grpModal .gm-row{padding:10px 12px;gap:6px}
 #grpModal .gm-row .gm-btn{min-width:0;padding-inline:3px}
 #grpModal .gm-row button{font-size:12px}
}
"""

CSS += DESKTOP_CSS

_HEAD_PRE = "<!DOCTYPE html><html><head>"
_HEAD_POST = (
    '</title><meta name="viewport" content="width=device-width,initial-scale=1">'
    + FAVICON_LINKS
    + '<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;700;900&display=swap" rel="stylesheet" media="print" onload="this.media=\'all\'">'
    f"<style>{CSS}{BRAND_CSS}</style>"
    '<script async src="https://cdn.jsdelivr.net/npm/cropperjs@2.3.1/dist/cropper.min.js"></script>'
    f"<script>{MEDIA_CARD_JS}{JS}</script></head>"
)

_external_assets = ContextVar("external_assets", default=False)


def _bundle(data, extension):
    body = data.encode("utf-8", "replace")
    path = "/assets/library-" + hashlib.sha256(body).hexdigest()[:20] + "." + extension
    return path, body


_css_path, _css_body = _bundle(CSS + BRAND_CSS, "css")
_js_path, _js_body = _bundle(MEDIA_CARD_JS + JS, "js")
_cached_head = _HEAD_POST.replace(
    f"<style>{CSS}{BRAND_CSS}</style>", f'<link rel="stylesheet" href="{_css_path}">'
).replace(
    f"<script>{MEDIA_CARD_JS}{JS}</script>", f'<script src="{_js_path}"></script>'
)


def install_assets(app):
    """Serve immutable shared assets. Standalone HTML renderers stay self-contained."""

    @web.middleware
    async def asset_context(request, handler):
        token = _external_assets.set(True)
        try:
            return await handler(request)
        finally:
            _external_assets.reset(token)

    async def serve(request):
        body, mime = (
            (_css_body, "text/css")
            if request.path == _css_path
            else (_js_body, "application/javascript")
        )
        response = web.Response(
            body=body,
            content_type=mime,
            charset="utf-8",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )
        response.enable_compression()
        return response

    app.middlewares.append(asset_context)
    app.router.add_get(_css_path, serve)
    app.router.add_get(_js_path, serve)


_ADMIN_MODALS = read_template("admin_modals.html")

SIGN_OUT_LINK = (
    '<a href="/logout" class="sb-logout">'
    + _nav_icon("M10 4H4v16h6m-1-8h12m-5-5 5 5-5 5")
    + " Sign Out</a>"
)

_NAV_SHELL = (
    '<div class="sidebar" id="sidebar" tabindex="-1" aria-hidden="true" inert>'
    '<div class="sb-brand" aria-hidden="true">' + BRAND_MARKUP + "</div>"
    '<nav class="sb-nav" aria-label="Main navigation">{links}</nav>'
    '<div class="sb-footer">' + SIGN_OUT_LINK + "</div></div>"
    '<div class="nav-shade" aria-hidden="true" onclick="closeSidebar()"></div>'
    '<button class="nav-edge" id="navEdge" type="button" aria-label="Open navigation menu" aria-controls="sidebar" aria-expanded="false" onclick="toggleSidebar()"></button>'
    '<div class="topbar">'
    '<a class="logo" href="/dashboard" aria-label="YourX home">'
    + BRAND_MARKUP
    + "</a>{shortcuts}"
    '<div class="topbar-right"><button class="theme-btn" title="Switch theme" onclick="toggleThemeFixed()"><span aria-hidden="true">🌗</span> Theme</button></div></div>'
)

_NAV_AUTH = (
    '<div class="topbar" style="position:absolute; width:100%; box-shadow:none; background:transparent;">'
    '<a class="logo guest-brand" href="/" aria-label="YourX home">'
    + BRAND_MARKUP
    + "</a>"
    '<div class="topbar-right"><button class="theme-btn" title="Switch theme" onclick="toggleThemeFixed()"><span aria-hidden="true">🌗</span> Theme</button></div></div>'
)


def flash_message(req):
    message = req.query.get("err") or req.query.get("msg")
    if not message:
        return ""
    role = "alert" if req.query.get("err") else "status"
    return f'<div class="scard" role="{role}">{html.escape(message)}</div>'


def build_page(title, body, cls="", active_tab="", role=None, *, preload_image=""):
    admin = role == "admin"
    if admin:
        links = "".join(
            f'<a href="{href}" class="sb-link {"active" if active_tab == tab else ""}">{_nav_icon(icon)}<span class="sb-label">{label}</span></a>'
            for tab, href, icon, label in NAV_MENU
        )
        shortcuts = "".join(
            f'<a href="{href}"'
            + (' aria-current="page"' if tab == active_tab else "")
            + f">{_nav_icon(icon)}{label}</a>"
            for tab, href, icon, label in NAV_MENU
        )
        nav = _NAV_SHELL.format(
            links=links,
            shortcuts=f'<nav class="desk-nav" aria-label="Library">{shortcuts}</nav>',
        )
    else:
        nav = _NAV_AUTH

    modals = _ADMIN_MODALS if admin else ""

    player = PLAYER_UI if admin else ""
    picker = PLAYLIST_PICKER if admin else ""
    head = _cached_head if _external_assets.get() else _HEAD_POST
    if preload_image:
        hint = f'<link rel="preload" as="image" fetchpriority="high" href="{html.escape(preload_image, quote=True)}">'
        head = head.replace("</title>", "</title>" + hint, 1)
    if active_tab in ("actors", "posts"):
        head = head.replace(
            "</head>", "<style>@view-transition{navigation:auto}</style></head>"
        )
    return _h(
        _HEAD_PRE
        + "<title>"
        + html.escape(str(title))
        + head
        + f'<body class="{cls}">'
        + ("<script>window.PLAYLIST_ADMIN=true;</script>" if admin else "")
        + nav
        + body
        + modals
        + picker
        + player
        + "</body></html>"
    )


def form_wrapper(title, content, err="", msg=""):
    e = f'<div class="err-box">{html.escape(str(err))}</div>' if err else ""
    m = f'<div class="success-box">{html.escape(str(msg))}</div>' if msg else ""
    return f'<div class="login-wrap"><div class="login-card"><h2>{html.escape(str(title))}</h2>{e}{m}{content}</div></div>'
