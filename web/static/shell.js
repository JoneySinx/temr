function bindCatalogForm(form, notice, {avatar, validate} = {}) {
    const button = form.querySelector('button[type=submit]');
    const label = button.textContent;
    function pending(saving) {
        form.dataset.saving = String(saving);
        button.disabled = saving;
        button.textContent = saving ? 'Saving…' : label;
        if (avatar) avatar.disabled = saving;
    }
    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (button.disabled) return;
        try {
            const problem = validate?.();
            if (problem) throw new Error(problem);
            notice.hidden = true;
            pending(true);
            const data = await apiJSON(form.action, {
                method: 'POST', body: new FormData(form), headers: {Accept: 'application/json'}
            });
            if (!data.success) throw new Error('Could not confirm the save. Please retry.');
            const target = new URL(data.redirect || '', location.origin);
            if (!data.redirect || target.origin !== location.origin) throw new Error('Invalid redirect.');
            location.assign(target);
        } catch (error) {
            pending(false);
            notice.textContent = error.message || 'Check your connection before retrying.';
            notice.hidden = false;
            notice.scrollIntoView({block: 'nearest'});
        }
    });
    window.addEventListener('pageshow', () => pending(false));
}

var _tt;
function showToast(m,t){
    t=t||'success';
    var x=document.getElementById('toast');
    if(!x){x=document.createElement('div');x.id='toast';x.role='status';x.className='toast';document.body.appendChild(x);}
    x.textContent=m;x.className='toast '+t+' show';
    clearTimeout(_tt);
    _tt=setTimeout(function(){x.classList.remove('show');},3000);
}

// Restore the directory scroll position when the user arrived from that directory.
function backToDirectory(event) {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return true;
    const nav = window.navigation;
    const previous = nav?.currentEntry ? nav.entries()[nav.currentEntry.index - 1]?.url : document.referrer;
    if (!previous || history.length <= 1) return true;
    const from = new URL(previous);
    if (from.origin !== location.origin || from.pathname !== event.currentTarget.pathname) return true;
    history.back();
    return false;
}

// Native modal focus handling, with Cancel as the initial action.
function appConfirm(title, message, action=title) {
    if (document.querySelector('dialog.yx-panel')) return Promise.resolve(false);
    return new Promise(resolve => {
        const panel=document.createElement('dialog');
        panel.className='yx-panel';
        panel.setAttribute('aria-labelledby','yx-title');
        panel.setAttribute('aria-describedby','yx-message');
        panel.innerHTML='<h2 id="yx-title"></h2><p id="yx-message"></p><form method="dialog"><footer>'+
            '<button value="no" autofocus>Cancel</button><button class="yx-accept" value="yes"></button></footer></form>';
        panel.querySelector('h2').textContent=title;
        panel.querySelector('p').textContent=message;
        panel.querySelector('.yx-accept').textContent=action;
        panel.onkeydown=e=>e.stopPropagation();
        panel.onclose=()=>{panel.remove();resolve(panel.returnValue==='yes');};
        document.body.append(panel);
        panel.showModal();
    });
}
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
    var items=Array.from(sidebar.querySelectorAll('a[href],button'));
    if(!items.length){event.preventDefault();return;}
    var index=items.indexOf(document.activeElement);
    var next=index<0?(event.shiftKey?items.length-1:0):(index+(event.shiftKey?-1:1)+items.length)%items.length;
    event.preventDefault();items[next].focus();
});

document.addEventListener('DOMContentLoaded',function(){
    const drawer=document.getElementById('sidebar');
    if(!drawer)return;
    const desktop=window.matchMedia?.('(min-width:960px)');
    function syncNavigation() {
        if (desktop?.matches) { finish(true); closeSidebar(); }
        drawer.inert = !desktop?.matches;
        drawer.setAttribute('aria-hidden', String(drawer.inert));
    }
    desktop?.addEventListener?.('change', syncNavigation);
    const shade=drawer.nextElementSibling;
    let pan=null;
    syncNavigation();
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
