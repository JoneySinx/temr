const actorPanel=document.querySelector('.actor-page');
const actorId=actorPanel?.dataset.actor;
const inputId=actorId?'actor_movie_q':'q';
const resultsId=actorId?'actor_video_results':'results';
const pagingId=actorId?'actor_page_box':'pageBox';
const prefix=actorId?'actor_':'';
const searchWrap=actorId?'actMovieWrap':'qWrap';
const resultCount=document.getElementById('resultCount');
let videosLoaded=false;
function scrollToResults(){
    if(actorId) scrollActorVideoTop();
    else window.scrollTo(0,0);
}
var curOff=0,nextOff='',curPage=1;
var cancelLiveSearch, searchReqId=0, nextPagePrefetch=null, activeSearch=null;

var pMode=MediaView.media();
const mediaFilters=bindMediaFilters(()=>doSearch(0,true),mode=>{
    pMode=mode;
    repaintMediaRows(resultsId);
});
function searchFailure(message,offset){
    var grid=document.getElementById(resultsId);
    resetMediaPage(grid);
    if(resultCount)resultCount.textContent='';
    var panel=document.createElement('div');panel.className='empty';panel.setAttribute('role','alert');
    var copy=document.createElement('p');copy.textContent=message;
    var retry=document.createElement('button');retry.type='button';retry.className='pg-btn';
    retry.textContent='Try again';retry.style.marginTop='14px';
    retry.onclick=function(){retry.disabled=true;doSearch(offset,true);};
    panel.append(copy,retry);grid.replaceChildren(panel);
    showMediaPager(pagingId,curPage,'',false,prefix);
    videosLoaded=false;nextOff='';
}
async function doSearch(o,allowEmpty,fresh){
    if(typeof closeGroupPreview==='function')closeGroupPreview(false);

    if(actorId&&fresh&&/^g[12]_/.test(o))o=0;
    var q=document.getElementById(inputId).value.trim();
    if(!q && !allowEmpty){showToast('Please enter a movie name','error');return;}
    cancelLiveSearch?.();
    var url=librarySearchUrl(q,o,mediaFilters.source,{actorId,groupFilter:mediaFilters.group,fresh});
    if(!fresh&&activeSearch&&activeSearch.url===url)return;
    curOff=o;if(o===0){curPage=1;offHist=[];pageGroups={};}
    if(!actorId && q){searchSession.setItem('ff_dash_q',q);}else if(!actorId){searchSession.removeItem('ff_dash_q');}

    var myReq=++searchReqId;
    var resDiv=document.getElementById(resultsId);
    resDiv.setAttribute('aria-busy','true');
    var qWrap=document.getElementById(searchWrap);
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
        videosLoaded=true;
        isAdminView=!!d.is_admin;
        const rows=mediaPageRows(d.results,offHist,pageGroups,o);
        nextOff=d.next_offset;
        if(resultCount)resultCount.textContent = rows.length + (rows.length===1?' result':' results') + ' · Page ' + curPage;
        showMediaPager(pagingId,curPage,nextOff,rows.length,prefix);
        if(!rows.length){
            resDiv.innerHTML = q
                ? '<div class="empty"><div class="empty-icon">&#9888;</div><p>No results for "'+mediaEscape(q)+'" on this page.</p>'+(nextOff?'<p>More results may be on the next page.</p>':'')+'</div>'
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

        if(nextOff&&!actorId) {
            nextPagePrefetch={url:librarySearchUrl(q,nextOff,mediaFilters.source,{actorId,groupFilter:mediaFilters.group})};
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
document.getElementById(prefix+'nBtn').addEventListener('pointerenter',prepareNextPage);
document.getElementById(prefix+'nBtn').addEventListener('focus',prepareNextPage);
function next(){if(nextOff&&!activeSearch){offHist.push(curOff);curPage++;doSearch(nextOff,true);scrollToResults();}}
function prev(){if(curPage>1&&!activeSearch){curPage--;doSearch(offHist.length?offHist.pop():0,true);scrollToResults();}}

document.addEventListener('DOMContentLoaded',function(){
    const q=document.getElementById(inputId);
    if(!actorId)q.value=searchSession.getItem('ff_dash_q')||q.value;
    cancelLiveSearch=bindLiveSearch(q,document.getElementById(actorId?'actMovieClear':'qClear'),()=>{
        ++searchReqId;
        activeSearch?.abort();activeSearch=null;
        nextPagePrefetch?.controller?.abort();nextPagePrefetch=null;
        document.getElementById(pagingId).style.display='none';
        document.getElementById(resultsId).setAttribute('aria-busy','false');
        document.getElementById(searchWrap)?.classList.remove('loading');
    },()=>doSearch(0,true));
    if(!actorId)doSearch(0,true);
});
