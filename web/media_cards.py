MEDIA_CARD_JS = r'''

// Private WebViews can deny storage access, even when reading the property.
var searchSession = {
    getItem(key){try{return sessionStorage.getItem(key);}catch(_){return null;}},
    setItem(key,value){try{sessionStorage.setItem(key,value);}catch(_){}},
    removeItem(key){try{sessionStorage.removeItem(key);}catch(_){}}
};

// All live searches invalidate the old response immediately. Wait for the
// keyboard to commit composed characters before issuing a new request.
function bindLiveSearch(field, clearButton, invalidate, run){
    let timer;
    const cancel=()=>clearTimeout(timer);
    function sync(){if(clearButton)clearButton.hidden=!field.value.length;}
    function change(event){
        cancel();sync();invalidate();
        if(event?.isComposing)return;
        if(!field.value.trim())run();
        else timer=setTimeout(run,150);
    }
    field.addEventListener('input',change);
    field.addEventListener('compositionend',change);
    field.addEventListener('keydown',event=>{
        if(event.key==='Enter'&&!event.isComposing){cancel();run();}
    });
    clearButton?.addEventListener('click',()=>{
        field.value='';field.focus();change();
    });
    sync();
    return cancel;
}

// Both views keep the poster URL so switching views never reruns the query.
function librarySearchUrl(q,offset,collection='all',options={}){
    const {groupFilter,fresh,actorId,pickerMode}=options;
    const params=new URLSearchParams({q,offset,col:collection,mode:pickerMode||'tg',fields:pickerMode?'picker':'cards'});
    if(pickerMode)params.set('group','0');
    if(groupFilter){params.set('group','1');params.set('gf',groupFilter);}
    if(actorId)params.set('id',actorId);
    if(fresh)params.set('fresh','1');
    return (actorId?'/api/actor/search?':'/api/search?')+params;
}

function mediaPageRows(results,history,pages,offset){
    const seen=new Set();
    for(const previous of history)for(const key of pages[previous]||[])seen.add(key);
    const rows=results.filter(row=>!row.group||!seen.has(row.key));
    pages[offset]=rows.filter(row=>row.group).map(row=>row.key);
    return rows;
}

function showMediaPager(boxId,page,next,hasRows,prefix=''){
    document.getElementById(boxId).style.display=hasRows||next||page>1?'flex':'none';
    document.getElementById(prefix+'pBtn').disabled=page<=1;
    document.getElementById(prefix+'nBtn').disabled=!next;
    document.getElementById(prefix+'pgInfo').textContent='Page '+page;
}

function staggerCards(container,onReveal,cards){
    if(!cards.length) return null;
    function showImmediately(){
        cards.forEach(function(c){
            resetCardEntry(c);
            if(typeof onReveal==='function')onReveal(c);
        });
    }
    if(typeof window.IntersectionObserver!=='function'||
       (typeof window.matchMedia==='function'&&window.matchMedia('(prefers-reduced-motion: reduce)').matches)){
        showImmediately();return null;
    }

    var visible=new WeakSet(),initialBatch=true;
    var obs;
    try{
        obs=new window.IntersectionObserver(function(entries){
            if(container._entryObserver!==obs)return;
            var seen=0;
            entries.forEach(function(entry){
                var c=entry.target;
                if(!entry.isIntersecting){
                    if(!visible.delete(c)||!c.classList.contains('card-visible'))return;
                    // Ignore edge crossings caused by the bounce itself. Use the
                    // observer's snapshot, never a synchronous style/layout read.
                    var rect=entry.boundingClientRect,root=entry.rootBounds;
                    var margin=c.classList.contains('entry-scroll')?20:40;
                    if(!root||rect.bottom<root.top-margin||rect.top>root.bottom+margin)
                        resetCardEntry(c);
                    return;
                }
                if(visible.has(c))return;
                visible.add(c);
                // The bounce itself can cross the viewport edge. Don't restart it mid-flight.
                if(c.classList.contains('card-visible'))return;
                if(initialBatch&&!c.classList.contains('card-enter'))return;
                if(c.matches(':focus-within')){resetCardEntry(c);return;}
                // Keep the opening stagger short. Scrolling should never queue cards.
                if(initialBatch){
                    c.style.animationDelay=Math.min(seen++,5)*32+'ms';
                }else{
                    var root=entry.rootBounds;
                    c.classList.add('entry-scroll');
                    if(root&&entry.boundingClientRect.top<=root.top)c.classList.add('entry-above');
                }
                c.classList.add('card-enter','card-visible');
                if(typeof onReveal==='function')onReveal(c);
            });
            initialBatch=false;
        },{threshold:0});
        cards.forEach(function(c){ obs.observe(c); });
        return obs;
    }catch(_){
        if(obs)obs.disconnect();
        showImmediately();return null;
    }
}
function resetCardEntry(card){
    card.classList.remove('card-enter','card-visible','entry-scroll','entry-above');
    card.style.animationDelay='';
}
// One listener per grid. Let CSS own the timing even when frames are delayed.
function finishLibraryEntry(event){
    if(event.animationName==='cardEnter' && event.target.parentElement===event.currentTarget)
        resetCardEntry(event.target);
}
function stopLibraryAnimation(container){
    container.querySelectorAll(':scope > .grp-card > .grp-variants.scroll-entries').forEach(stopLibraryAnimation);
    if(container._entryObserver)container._entryObserver.disconnect();
    container.removeEventListener('animationend',finishLibraryEntry);
    container.removeEventListener('animationcancel',finishLibraryEntry);
    container._entryObserver=null;
}
function animateLibrary(container,seenKeys,switching=false){
    stopLibraryAnimation(container);
    container.classList.add('scroll-entries');
    var cards=container.querySelectorAll(':scope > :is(.grp-card,.file-card,.fc,.act-card,.rb-card,.gallery-item-wrap,.sgm-item,.pl-entry:not(.active))');
    cards.forEach(function(card){
        resetCardEntry(card);
        if(!seenKeys||!seenKeys.has(card._playlistEntranceKey))card.classList.add('card-enter');
    });
    container.addEventListener('animationend',finishLibraryEntry);
    container.addEventListener('animationcancel',finishLibraryEntry);
    container._entryObserver=staggerCards(container,seenKeys?function(card){
        seenKeys.add(card._playlistEntranceKey);
    }:null,cards);
    container.querySelectorAll(':scope > .grp-card.open > .grp-variants').forEach(function(box){
        animateLibrary(box,null,switching);
    });
    if(switching&&seenKeys&&!container.querySelector(':scope > .card-enter'))animateModeSwitch(container);
}

function animateModeSwitch(grid){
    if(!grid?.animate||window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)return;
    grid._viewMotion?.cancel();
    grid._viewMotion=grid.animate([{opacity:.78,transform:'translateY(4px)'},{opacity:1,transform:'translateY(0)'}],
        {duration:170,easing:'ease-out'});
}

var MediaView = {
    get: function(fallback) {
        var value;
        try {
            value = localStorage.getItem('ff_view_mode');
            if (!value) {
                var old = localStorage.getItem('ff_dashboard_mode') || localStorage.getItem('ff_mode');
                if (old === 'tg' || old === 'none') { value = old === 'tg' ? 'poster' : 'text'; localStorage.setItem('ff_view_mode', value); }
            }
        } catch (_) {}
        return value === 'text' || value === 'poster' ? value : (fallback === 'tg' || fallback === 'poster' ? 'poster' : 'text');
    },
    set: function(value) {
        var mode = value === 'tg' || value === 'poster' ? 'poster' : 'text';
        try { localStorage.setItem('ff_view_mode', mode); } catch (_) {}
        return mode;
    },
    media: function(fallback) { return this.get(fallback) === 'text' ? 'none' : 'tg'; },
    subscribe: function(callback) {
        // A page restored from the back/forward cache can miss storage events.
        window.addEventListener('pageshow', function(e) {
            if(!e.persisted)return;
            let mode;
            try { mode=localStorage.getItem('ff_view_mode'); } catch (_) { return; }
            if(mode==='text'||mode==='poster')callback(mode);
        });
        window.addEventListener('storage', function(e) {
            if (e.key === 'ff_view_mode' && (e.newValue === 'text' || e.newValue === 'poster')) callback(e.newValue);
        });
    }
};
function mediaEscape(value) {
    return String(value == null ? '' : value).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

function toggleMiniPlaylistMenu(trigger, event) {
    if(event) { event.preventDefault(); event.stopPropagation(); }
    var card=trigger.closest('.fc'), open=card && !card.classList.contains('mini-playlist-active');
    document.querySelectorAll('.mini-playlist-active').forEach(function(item){item.classList.remove('mini-playlist-active');var b=item.querySelector('.mini-playlist-trigger');if(b)b.setAttribute('aria-expanded','false');});
    if(card && open){card.classList.add('mini-playlist-active');trigger.setAttribute('aria-expanded','true');}
}
function mediaEpisodeCode(value){
    var label=String(value||'').trim();
    if(label.toUpperCase()==='BTS')return 'BTS';
    var m=label.match(/^(?:(?:s(?:eason)?[ ._-]*([0-9]{1,2})[ ._-]*)?(?:episode|ep|e|part|pt|chapter|ch|bts)[ ._-]*)?([0-9]{1,3})$/i);
    if(!m||!Number(m[2]))return '';
    return (m[1]?'S'+String(Number(m[1])).padStart(2,'0'):'')+'E'+String(Number(m[2])).padStart(2,'0');
}

// The same metadata is rendered once per card. Only placement changes with the view.
function mediaChip(kind, label, count=1) {
    if (label == null || label === '') return '';
    let tone = '';
    if (kind === 'episode-chip') {
        const number = String(label).match(/\d+/g)?.pop();
        // Use the episode number, not its position in the currently filtered list.
        const seed = number ? Number(number.slice(-4)) : String(label).codePointAt(0);
        tone = ['aqua', 'indigo', 'violet', 'pink'][seed % 4];
    } else if (kind === 'grp-chip' || kind === 'res-chip') {
        const value = String(label).toLowerCase();
        tone = /2160|4k|uhd/.test(value) ? 'gold' : /1440|2k|qhd/.test(value) ? 'violet'
            : /1080|fhd/.test(value) ? 'aqua' : /720|hd/.test(value) ? 'green'
            : /480/.test(value) ? 'indigo' : /360/.test(value) ? 'pink' : 'blue';
    }
    const extra = count>1 ? ' <i>×'+mediaEscape(count)+'</i>' : '';
    const attr = tone ? ' data-tone="'+tone+'"' : '';
    return '<span class="media-chip '+kind+'"'+attr+'>'+mediaEscape(label)+extra+'</span>';
}
function mediaChipRows(details, versions, source, text) {
    const pill = '<span class="media-chip source-pill '+source+'"><span class="source-dot"></span>'+
        (source==='master'?'ALL':source.toUpperCase())+'</span>';
    const row = (placement, html) => '<div class="chip-row '+placement+'">'+html+'</div>';
    return row(text?'row-details':'poster-top', details+pill) +
        (versions ? row(text?'row-versions':'grp-bottom',versions) : '');
}
function renderMediaFile(f, mode, opts) {
    opts = opts || {};
    var mini = !!opts.mini, text = mode === 'none';
    var sc = String(f.raw_collection || f.source || 'primary').toLowerCase();
    if (!['primary','cloud','archive','master'].includes(sc)) sc = 'primary';
    var fid = mediaEscape(f.file_id), name = mediaEscape(f.name);
    var ep = f.group_type === 'series' ? (f.episode_label || (f.episode_position ? 'File ' + f.episode_position : '')) : '';
    var episode = mediaChip('episode-chip',ep);
    const badges = mediaChipRows(mediaChip('size-chip',f.size)+mediaChip('dur-chip',f.duration),
        episode+mediaChip('res-chip',f.res), sc, text);
    var playlist = (opts.playlist || (!mini && window.PLAYLIST_ADMIN)) && !text ? '<button type="button" class="btn-edit playlist-thumb-add" aria-label="Add video to playlist" title="Add to playlist" onclick="openPlaylistPicker(this,event)">＋ Playlist</button>' : '';
    if (mini) {
        var visual = text ? '<div class="ti">'+badges+'</div>' :
            '<div class="pb" id="pb-'+fid+'"><img data-thumb-url="'+mediaEscape(f.tg_thumb || '')+'" data-col="'+sc+'" class="fp" decoding="async" onload="miniThumbLoaded(this)" onerror="miniThumbFailed(this)">'+badges+(playlist?'<button type="button" class="mini-playlist-trigger" aria-label="Show video options" aria-expanded="false" onclick="toggleMiniPlaylistMenu(this,event)"></button><div class="mini-playlist-actions">'+playlist+'</div>':'')+'</div>';
        return '<div class="fc" data-fid="'+fid+'" onclick="miniPlayFile(this)">'+visual+'<div class="fb"><div class="fn">'+name+'</div></div></div>';
    }
    var actions = opts.actions || '';
    var hasGroup = !!(f.gid || f.group_num);
    var showGroupBtn = (hasGroup && !opts.nested) ? `<button type="button" class="show-group-btn" aria-expanded="false" onclick="event.stopPropagation();toggleShowGroup(this,this.closest('.file-card').dataset.fid)">&#128193; Show Group</button>` : '';
    var trigger = (opts.admin || hasGroup || playlist) ? `<button type="button" class="file-poster-trigger" aria-label="${opts.admin ? 'Show file editing options' : (playlist ? 'Show video options' : 'Show group options')}" aria-expanded="false" onclick="posterTap(this.closest('.file-card'),event)"></button>` : '';
    if(opts.actionRows){
        var bottomRow=opts.actionRows[1]+showGroupBtn+playlist;
        actions=[opts.actionRows[0],bottomRow].filter(Boolean).map(function(row){
            return '<div class="admin-row">'+row+'</div>';
        }).join('');
        showGroupBtn=playlist='';
    }else if(!text&&showGroupBtn&&actions.indexOf('<!--row-->')>=0){
        actions=actions.split('<!--row-->').map(function(r){return '<div class="admin-row">'+r.split('__SG__').join(showGroupBtn)+'</div>';}).join('');
        showGroupBtn='';
    }else{
        actions=actions.split('<!--row-->').join('').split('__SG__').join('');
    }
    if(playlist) actions += '<div class="admin-row">'+playlist+'</div>';
    var visual = text ? '<div class="fc-text-info">'+badges+showGroupBtn+'</div>'+(opts.admin?'<div class="text-admin-row">'+actions+'</div>':'') :
        '<div class="poster-box"><img src="'+mediaEscape(f.tg_thumb || '')+'" class="fc-poster" onerror="handleThumbError(this)" loading="lazy" decoding="async">'+badges+trigger+showGroupBtn+((opts.admin||playlist)?'<div class="poster-admin">'+actions+'</div>':'')+'</div>';
    var control = opts.admin && text ? ' role="button" tabindex="0" aria-label="Show file editing options" aria-expanded="false" onclick="textFileClick(this,event)" onkeydown="textFileKey(this,event)"' : '';
    return '<div class="file-card'+(opts.selected?' sel':'')+(control?' text-file-trigger':'')+'" data-fid="'+fid+'"'+control+'>'+visual+'<div class="fc-body"><button type="button" class="fc-name" onclick="'+opts.play+'">'+name+'</button></div></div>';
}
'''
