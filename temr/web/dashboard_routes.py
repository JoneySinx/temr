from temr.web.resources import read_template
from aiohttp import web
from temr.web.web_assets import (
    build_page,
    get_auth,
    DEFAULT_MEDIA_MODE,
    DIRECTORY_FILTER_CSS,
)
from temr.common import temp
from temr.database.users_chats_db import web_db

dashboard_routes = web.RouteTableDef()

SEARCH_PANEL_CSS = read_template("search_panel.html")

GROUP_CARD_CSS = read_template("group_card.html")
CARD_CSS = SEARCH_PANEL_CSS + GROUP_CARD_CSS

GROUP_ENGINE_JS = read_template("dashboard_routes-group_engine_js.js")

JS_ENGINE = (
    (
        """
var curOff=0,nextOff='',curCol='all',curPage=1;
var cancelLiveSearch, searchReqId=0, nextPagePrefetch=null, activeSearch=null;

var pMode=MediaView.media('__DEFAULT_MEDIA_MODE__');

var CDDS={col:['cddColMenu','cddColBtn'],mode:['cddModeMenu','cddModeBtn'],gf:['cddGfMenu','cddGfBtn']};
function closeCdds(){
    Object.keys(CDDS).forEach(function(k){
        var m=document.getElementById(CDDS[k][0]),b=document.getElementById(CDDS[k][1]);
        if(m)m.style.display='none';if(b){b.classList.remove('open');b.setAttribute('aria-expanded','false');}
    });
}
function toggleCdd(which,e){
    if(e){e.stopPropagation();}
    var menu=document.getElementById(CDDS[which][0]);
    var btn=document.getElementById(CDDS[which][1]);
    var isOpen=menu.style.display!=='none';
    closeCdds();
    if(!isOpen){menu.style.display='block';btn.classList.add('open');btn.setAttribute('aria-expanded','true');}
}
var curGF='all';
function applyFilter(kind,val,label,el){
    var prefix='cdd'+kind;
    document.getElementById(prefix+'Label').textContent=label;
    document.getElementById(prefix+'Btn').setAttribute('aria-label',(kind==='Col'?'Collection':'Group')+' filter: '+label);
    document.getElementById(prefix+'Wrap').classList.toggle('filter-active',val!=='all');
    document.querySelectorAll('#'+prefix+'Menu .cdd-item').forEach(function(item){item.classList.toggle('selected',item===el);});
}
function pickGF(val,label,el,e){
    if(e)e.stopPropagation();
    curGF=val;
    applyFilter('Gf',val,label,el);
    closeCdds();
    if(e&&e.detail===0)document.getElementById('cddGfBtn').focus();
    doSearch(0,true);
}
function pickCol(val,label,el,e){
    if(e)e.stopPropagation();
    curCol=val;
    applyFilter('Col',val,label,el);
    document.getElementById('cddGfWrap').style.display=val==='all'?'':'none';
    closeCdds();
    if(e&&e.detail===0)document.getElementById('cddColBtn').focus();
    doSearch(0,true);
}
function syncDashboardMode(){
    var text=pMode==='none';
    document.getElementById('cddModeBtn').setAttribute('aria-label','View mode filter: '+(text?'Text':'Poster'));
    document.getElementById('cddModeLabel').textContent=text?'📄 Text':'🖼️ Poster';
    document.querySelectorAll('#cddModeMenu .cdd-item').forEach(function(i){i.classList.toggle('selected',i.dataset.val===pMode);});
}
syncDashboardMode();
function pickMode(val,label,el,e){
    if(e){e.stopPropagation();}
    if(pMode===val){closeCdds();return;}
    pMode=val;
    MediaView.set(pMode);
    syncDashboardMode();
    closeCdds();
    if(e&&e.detail===0)document.getElementById('cddModeBtn').focus();
    repaintMediaRows('results');
}
document.addEventListener('click',function(e){
    if(!e.target.closest('.cdd-wrap')){closeCdds();}
});
document.addEventListener('keydown',function(e){
    if(e.key==='Escape'){var open=document.querySelector('.home-search-panel .cdd-btn[aria-expanded="true"]');if(open){closeCdds();open.focus();}}
});
document.querySelectorAll('.cdd-menu').forEach(function(m){
    m.addEventListener('click',function(e){e.stopPropagation();});
});
""".replace("__DEFAULT_MEDIA_MODE__", DEFAULT_MEDIA_MODE)
    )
    + GROUP_ENGINE_JS
    + (
        """
function searchFailure(message,offset){
    var grid=document.getElementById('results');
    resetMediaPage(grid);
    var panel=document.createElement('div');panel.className='empty';panel.setAttribute('role','alert');
    var copy=document.createElement('p');copy.textContent=message;
    var retry=document.createElement('button');retry.type='button';retry.className='pg-btn';
    retry.textContent='Try again';retry.style.marginTop='14px';
    retry.onclick=function(){retry.disabled=true;doSearch(offset,true);};
    panel.append(copy,retry);grid.replaceChildren(panel);
    showMediaPager('pageBox',curPage,'',false);
    nextOff='';
}
async function doSearch(o,allowEmpty,fresh){
    if(typeof closeGroupPreview==='function')closeGroupPreview(false);
    

    var q=document.getElementById('q').value.trim();
    if(!q && !allowEmpty){showToast('Please enter a movie name','error');return;}
    cancelLiveSearch?.();
    var url=librarySearchUrl(q,o,curCol,{groupFilter:curGF,fresh});
    if(!fresh&&activeSearch&&activeSearch.url===url)return;
    curOff=o;if(o===0){curPage=1;offHist=[];pageGroups={};}
    if(q){searchSession.setItem('ff_dash_q',q);}else{searchSession.removeItem('ff_dash_q');}

    var myReq=++searchReqId;
    var resDiv=document.getElementById('results');
    resDiv.setAttribute('aria-busy','true');
    var qWrap=document.getElementById('qWrap');
    var loadTimer=setTimeout(function(){
        if(myReq!==searchReqId)return;
        if(qWrap)qWrap.classList.add('loading');
    },150);

    try{
        var pref=nextPagePrefetch;nextPagePrefetch=null;
        if(activeSearch)activeSearch.abort();
        var reuse=!fresh&&pref&&pref.request&&pref.url===url&&Date.now()-pref.started<5000;
        if(pref&&pref.controller&&!reuse)pref.controller.abort();
        var controller=reuse?pref.controller:new AbortController();
        controller.url=url;activeSearch=controller;
        var fetchPage=function(){return fetch(url,{cache:'no-store',signal:controller.signal});};
        var r=reuse?await pref.request.catch(function(err){
            if(controller.signal.aborted)throw err;
            return fetchPage();
        }):await fetchPage();
        if(myReq!==searchReqId)return;
        var d=null;
        try{d=await r.json();}catch(parseErr){d=null;}
        if(myReq!==searchReqId)return;
        // A normal edit keeps its page. Only discard a cursor rejected by the server.
        if(r.status===400&&/^g[12]_/.test(o)&&d&&/expired pagination cursor/i.test(d.error||'')){
            showToast('Page expired. Showing the first page.','error');
            return doSearch(0,true,true);
        }
        if(!r.ok||!d||d.error||!Array.isArray(d.results)){
            searchFailure(d&&d.error||('Could not load files (HTTP '+r.status+').'),o);
            return;
        }
        // Selection stores its own file objects across pages. Discard old render data.
        resetMediaPage(resDiv);
        isAdminView=!!d.is_admin;
        const rows=mediaPageRows(d.results,offHist,pageGroups,o);
        nextOff=d.next_offset;
        showMediaPager('pageBox',curPage,nextOff,rows.length);
        if(!rows.length){
            resDiv.innerHTML = q
                ? '<div class="empty"><div class="empty-icon">&#9888;</div><p>No results for "'+esc(q)+'" on this page.</p>'+(nextOff?'<p>More results may be on the next page.</p>':'')+'</div>'
                : '<div class="empty"><div class="empty-icon">&#8981;</div><p>No files found on this page.</p>'+(nextOff?'<p>More results may be on the next page.</p>':'')+'</div>';
            renderSelBar();return;
        }
        // Search relevance can change after renaming. Keep surviving cards in place
        // for this edit refresh without retaining stale data or removed results.
        if(fresh&&resDiv.dataset.page===String(o)){
            var positions=new Map();
            Array.from(resDiv.children).forEach(function(el,i){
                if(el.dataset.gk)positions.set('g:'+el.dataset.gk,i);
                else if(el.dataset.fid)positions.set('f:'+el.dataset.fid,i);
            });
            var rank=function(row){
                var key=row.group?'g:'+row.key:'f:'+row.file_id;
                return positions.has(key)?positions.get(key):positions.size;
            };
            rows.sort(function(a,b){return rank(a)-rank(b);});
        }
        resDiv.dataset.page=String(o);
        paintMediaRows(resDiv,rows);

        if(nextOff) {
            nextPagePrefetch={url:librarySearchUrl(q,nextOff,curCol,{groupFilter:curGF})};
        }
    }catch(e){
        if(myReq===searchReqId)searchFailure('Connection failed. Check your network.',o);
    }finally{
        clearTimeout(loadTimer);
        if(activeSearch===controller){activeSearch=null;resDiv.setAttribute('aria-busy','false');if(qWrap)qWrap.classList.remove('loading');}
    }
}

var offHist=[],pageGroups={};
// Only speculate on explicit navigation intent, never on every search result.
function prepareNextPage(){
    var pref=nextPagePrefetch;
    const net=navigator.connection;
    if(!pref||pref.request||activeSearch||document.hidden||net?.saveData||/2g$/.test(net?.effectiveType||''))return;
    pref.controller=new AbortController();
    pref.started=Date.now();
    pref.request=fetch(pref.url,{cache:'no-store',signal:pref.controller.signal}).then(function(response){
        if(!response.ok)throw new Error('Prefetch failed');
        return response;
    });
    pref.request.catch(function(){});
}
// On touch screens wait for an actual downward scroll close to pagination.
let previousY=window.scrollY, scrollFrame=0;
window.addEventListener('scroll',function(){
    const y=window.scrollY, down=y>previousY;
    previousY=y;
    if(!down||!nextPagePrefetch||nextPagePrefetch.request||activeSearch)return;
    if(scrollFrame)return;
    scrollFrame=requestAnimationFrame(function(){
        scrollFrame=0;
        if(document.documentElement.scrollHeight-window.scrollY-window.innerHeight<320)prepareNextPage();
    });
},{passive:true});
document.getElementById('nBtn').addEventListener('pointerenter',prepareNextPage);
document.getElementById('nBtn').addEventListener('focus',prepareNextPage);
function next(){if(nextOff&&!activeSearch){offHist.push(curOff);curPage++;doSearch(nextOff,true);scrollTo(0,0);}}
function prev(){if(curPage>1&&!activeSearch){curPage--;doSearch(offHist.length?offHist.pop():0,true);scrollTo(0,0);}}

document.addEventListener('DOMContentLoaded',function(){
    const q=document.getElementById('q');
    q.value=searchSession.getItem('ff_dash_q')||q.value;
    cancelLiveSearch=bindLiveSearch(q,document.getElementById('qClear'),()=>{
        ++searchReqId;
        activeSearch?.abort();activeSearch=null;
        nextPagePrefetch?.controller?.abort();nextPagePrefetch=null;
        document.getElementById('pageBox').style.display='none';
        document.getElementById('results').setAttribute('aria-busy','false');
        document.getElementById('qWrap')?.classList.remove('loading');
    },()=>doSearch(0,true));
    MediaView.subscribe(function(value){
        var mode=value==='text'?'none':'tg';if(mode===pMode)return;
        pMode=mode;
        syncDashboardMode();
        repaintMediaRows('results');
    });
    doSearch(0,true);
});
"""
    )
)

SEARCH_ZONE = read_template("dashboard_routes-search_zone.html")

DASHBOARD_BODY = (
    DIRECTORY_FILTER_CSS + CARD_CSS + SEARCH_ZONE + f"<script>{JS_ENGINE}</script>"
)


@dashboard_routes.get("/dashboard")
async def dash(req):
    role, tg_id = await get_auth(req)
    if not role:
        return web.HTTPFound("/login")

    return build_page("Home - YourX", DASHBOARD_BODY, "", "dash", role)


@dashboard_routes.get("/logout")
async def logout(req):
    res = web.HTTPFound("/login")
    res.del_cookie("admin_return", path="/api/login")
    for name, prefix in (("user_session", ""), ("admin_media", "media:")):
        token = req.cookies.get(name)
        if token and ":" not in token:
            sid = prefix + token
            temp.USER_SESSIONS.pop(sid, None)
            try:
                await web_db.delete_session(sid)
            except Exception:
                pass
        res.del_cookie(name, path="/")
    return res


@dashboard_routes.get("/health")
async def koyeb_health_check(req):
    return web.json_response({"status": "alive"})
