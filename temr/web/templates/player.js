
var inlinePlayerRequest=0, inlinePlayerAbort=null, inlinePlayerPreviousFocus=null, inlinePlayerOverflow='', inlinePlayerCloseTimer=0;
var inlinePlayerFileId='', inlinePlayerSwitches=null, inlinePlayerEpisode='', inlinePlayerWatch=null;
function inlinePlayerHeaders(extra){
    var headers={};
    if(window.INLINE_PLAYER_HEADERS){
        for(var k in window.INLINE_PLAYER_HEADERS){
            if(Object.prototype.hasOwnProperty.call(window.INLINE_PLAYER_HEADERS,k))headers[k]=window.INLINE_PLAYER_HEADERS[k];
        }
    }
    if(extra){
        for(var j in extra){
            if(Object.prototype.hasOwnProperty.call(extra,j))headers[j]=extra[j];
        }
    }
    return headers;
}
function closeInlinePlayer(){
    var modal=document.getElementById('inlinePlayer'), video=document.getElementById('inlinePlayerVideo');
    if(inlinePlayerWatch){
        ++inlinePlayerRequest;
        if(inlinePlayerAbort){inlinePlayerAbort.abort();inlinePlayerAbort=null;}
        if(video){
            video.pause();video.innerHTML='';video.removeAttribute('src');
            setTimeout(function(){try{video.load();}catch(_){}},0);
        }
        clearTimeout(inlinePlayerCloseTimer);
        var tgApp=window.Telegram&&window.Telegram.WebApp;
        if(tgApp&&typeof tgApp.initData==='string'&&tgApp.initData.length>0&&typeof tgApp.close==='function'){
            try{tgApp.close();}catch(_){}
            return;
        }
        var sameOriginRef=document.referrer&&document.referrer.indexOf(window.location.origin)===0;
        if(sameOriginRef&&window.history.length>1){
            window.history.back();
            return;
        }
        function cancelCloseFallback(){
            clearTimeout(inlinePlayerCloseTimer);
            inlinePlayerCloseTimer=0;
        }
        window.addEventListener('pagehide',cancelCloseFallback,{once:true});
        document.addEventListener('visibilitychange',function(){
            if(document.visibilityState==='hidden')cancelCloseFallback();
        });
        try{window.close();}catch(_){}
        inlinePlayerCloseTimer=setTimeout(function(){
            inlinePlayerCloseTimer=0;
            if(document.visibilityState==='hidden')return;
            var card=document.querySelector('.inline-player-card.watch-card');
            if(card){
                card.innerHTML='<div style="padding:36px 20px;text-align:center;color:var(--text)"><div style="font-size:28px;margin-bottom:10px">✓</div><div style="font-size:16px;font-weight:800;margin-bottom:6px">Player closed</div><div style="font-size:13px;color:var(--muted);margin-bottom:16px">You can close this tab or reopen the video below.</div><button type="button" class="inline-player-action-btn" onclick="location.reload()">Reopen player</button></div>';
            }
        },1200);
        return;
    }
    if(!modal||modal.hidden)return;
    ++inlinePlayerRequest;
    if(inlinePlayerAbort){inlinePlayerAbort.abort();inlinePlayerAbort=null;}
    modal.hidden=true;document.body.style.overflow=inlinePlayerOverflow;
    inlinePlayerFileId='';inlinePlayerSwitches=null;inlinePlayerEpisode='';
    var switcher=document.getElementById('inlinePlayerSwitcher');
    if(switcher){switcher.hidden=true;switcher.textContent='';}
    if(video){
        video.pause();video.removeAttribute('src');
        video.load();
    }
    if(inlinePlayerPreviousFocus&&inlinePlayerPreviousFocus.isConnected)inlinePlayerPreviousFocus.focus();
}
function inlinePlayerStreamUrl(download){
    if(!download)return '';
    var u=new URL(download,window.location.origin);
    u.pathname=u.pathname.replace(/\/download\/(\d+)$/,'/watch/$1');
    u.searchParams.delete('inline');
    return u.href;
}
function inlinePlayerDownloadLink(download,streamUrl){
    var link=document.getElementById('inlinePlayerDownload'),copy=document.getElementById('inlinePlayerCopy');
    if(link){
        if(download){link.href=download;link.hidden=false;}else{link.hidden=true;link.removeAttribute('href');}
    }
    if(copy){
        var target=streamUrl||inlinePlayerStreamUrl(download);
        if(target){copy.dataset.url=target;copy.hidden=false;copy.textContent='🔗 Copy link';}
        else{copy.hidden=true;delete copy.dataset.url;}
    }
    inlinePlayerAdaptCopyButton();
}
var inlinePlayerCopyTimer=null;
function inlinePlayerCopyLink(){
    var copy=document.getElementById('inlinePlayerCopy');
    var url=copy&&copy.dataset.url;
    if(!url)return;
    function done(){
        if(copy.dataset.url!==url)return;
        copy.textContent='✓ Copied!';
        if(typeof showToast==='function')showToast('Link copied!');
        clearTimeout(inlinePlayerCopyTimer);
        inlinePlayerCopyTimer=setTimeout(function(){if(copy&&copy.isConnected)copy.textContent='🔗 Copy link';},1800);
    }
    if(navigator.clipboard&&navigator.clipboard.writeText){
        navigator.clipboard.writeText(url).then(done).catch(function(){fallbackCopy();});
    }else{fallbackCopy();}
    function fallbackCopy(){
        var ta=document.createElement('textarea');ta.value=url;ta.style.position='fixed';ta.style.opacity='0';
        document.body.appendChild(ta);ta.select();
        var copied=false;
        try{copied=document.execCommand('copy');}catch(_){}
        document.body.removeChild(ta);
        if(copied)done();
        else if(copy.dataset.url===url){
            const box=document.createElement('input');
            box.readOnly=true;box.value=url;box.setAttribute('aria-label','Copy video link');
            box.style.cssText='width:100%;background:var(--bg3);color:var(--text);padding:10px;border:1px solid var(--border);border-radius:8px';
            copy.after(box);box.focus();box.select();box.onblur=()=>box.remove();
        }
    }
}
function inlinePlayerOpenExternal(){
    var copy=document.getElementById('inlinePlayerCopy');
    var url=(copy&&copy.dataset&&copy.dataset.url)||window.location.href;
    var tg=window.Telegram&&window.Telegram.WebApp;
    if(tg&&typeof tg.openLink==='function'){try{tg.openLink(url);return;}catch(_){}}
    window.open(url,'_blank','noopener');
}
function inlinePlayerAdaptCopyButton(){
    var copy=document.getElementById('inlinePlayerCopy');
    if(!copy||!inlinePlayerWatch)return;
    var tg=window.Telegram&&window.Telegram.WebApp;
    if(!(tg&&typeof tg.initData==='string'&&tg.initData.length>0))return;
    copy.textContent='\u{1F310} Open in browser';
    copy.title='Open in other browser';
    copy.classList.add('inline-player-open-btn');
    copy.onclick=function(e){e.preventDefault();inlinePlayerOpenExternal();};
}
async function inlinePlayerPrepareStream(fileId,recycle,activeCollection){
    var endpoint=inlinePlayerWatch?'/api/watch/switch':(recycle?'/api/recycle/stream':activeCollection?'/api/recycle/active-stream':'/setup_stream');
    var payload=inlinePlayerWatch
        ?{mid:inlinePlayerWatch.mid,e:inlinePlayerWatch.e,s:inlinePlayerWatch.s,file_id:fileId}
        :(recycle?{id:fileId}:activeCollection?{id:fileId,collection:activeCollection}:{file_id:fileId,mode:'inline'});
    var response=await fetch(endpoint,{method:'POST',headers:inlinePlayerHeaders({'Content-Type':'application/json'}),
        body:JSON.stringify(payload),priority:'high',signal:inlinePlayerAbort.signal});
    var data=await response.json().catch(function(){return {};});
    if(response.status===403)throw new Error(data.error||'🔒 Access denied');
    if(!response.ok||data.error)throw new Error(data.error||'Unable to prepare this video.');
    var url=new URL(data.url,window.location.origin);
    if(url.origin!==window.location.origin||!/^\/download\/\d+$/.test(url.pathname))throw new Error('Invalid video link.');
    var download=new URL(url);download.searchParams.delete('inline');
    url.searchParams.set('inline','1');
    return {src:url.pathname+url.search,download:download.pathname+download.search};
}
function inlinePlayerBanner(subtitle){
    var wrap=document.createElement('div');wrap.className='inline-player-switch-banner';
    var ico=document.createElement('span');ico.className='inline-player-switch-ico';ico.setAttribute('aria-hidden','true');
    ico.innerHTML='<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><line x1="7" y1="9" x2="17" y2="9"/><line x1="7" y1="13" x2="17" y2="13"/><line x1="7" y1="17" x2="13" y2="17"/></svg>';
    var copy=document.createElement('div');copy.className='inline-player-switch-copy';
    var title=document.createElement('div');title.className='inline-player-switch-title';title.textContent='Episodes & qualities';
    var sub=document.createElement('div');sub.className='inline-player-switch-sub';sub.textContent=subtitle||'Choose a version to play';
    copy.appendChild(title);copy.appendChild(sub);wrap.appendChild(ico);wrap.appendChild(copy);return wrap;
}
function inlinePlayerHead(label,detail){
    var head=document.createElement('div');head.className='inline-player-switch-head';
    var left=document.createElement('span');left.textContent=label;
    var right=document.createElement('span');right.textContent=detail||'';
    head.appendChild(left);head.appendChild(right);return head;
}
function inlinePlayerRow(label,extraClass){
    var row=document.createElement('div');row.className='inline-player-switch-row'+(extraClass?' '+extraClass:'');
    row.setAttribute('role','group');row.setAttribute('aria-label',label);return row;
}
function inlinePlayerItemMeta(item){
    var parts=[];if(item.duration)parts.push(item.duration);if(item.size)parts.push(item.size);return parts.join(' · ');
}
function inlinePlayerChip(row,label,meta,current,title,onClick,showName){
    var chip=document.createElement('button');chip.type='button';chip.className='inline-player-chip';
    var top=document.createElement('div');top.className='inline-player-chip-top';
    var text=document.createElement('span');text.className='inline-player-chip-lbl';text.textContent=label||'Version';
    var state=document.createElement('span');state.className='inline-player-chip-state';state.textContent='SELECTED';
    top.appendChild(text);top.appendChild(state);chip.appendChild(top);
    if(showName&&title){var sub=document.createElement('div');sub.className='inline-player-chip-name';sub.textContent=title;chip.appendChild(sub);}
    if(meta){var small=document.createElement('div');small.className='inline-player-chip-meta';small.textContent='⏱ '+meta;chip.appendChild(small);}
    chip.title=title||'';
    if(current){chip.setAttribute('aria-current','true');chip.title='Currently playing';}
    else if(onClick)chip.addEventListener('click',onClick);
    row.appendChild(chip);return chip;
}
function inlinePlayerQualityItem(episode,preferred){
    var items=(episode&&episode.items)||[];
    if(!items.length)return null;
    if(preferred&&preferred.label){for(var i=0;i<items.length;i++){
        if(items[i].label===preferred.label&&(!preferred.quality_key||!items[i].quality_key||items[i].quality_key===preferred.quality_key))return items[i];
    }}
    if(preferred&&preferred.quality_key){for(var j=0;j<items.length;j++){if(items[j].quality_key===preferred.quality_key)return items[j];}}
    // Unknown-quality versions sort last for display; prefer the highest known
    // quality over an unknown one when no matching version is available.
    for(var k=items.length-1;k>=0;k--){if(items[k].quality_key)return items[k];}
    return items[items.length-1];
}
function inlinePlayerQualityForFile(fileId,data){
    var episodes=(data&&data.episodes)||[];
    for(var i=0;i<episodes.length;i++){
        var items=episodes[i].items||[];
        for(var j=0;j<items.length;j++){if(items[j].file_id===fileId)return items[j];}
    }
    return null;
}
function inlinePlayerPaintSwitches(){
    var box=document.getElementById('inlinePlayerSwitcher');
    if(!box)return;
    box.textContent='';
    var data=inlinePlayerSwitches;
    if(!data||!data.group){box.hidden=true;return;}
    var group=data.group;
    if(group.type==='series'&&data.episodes&&data.episodes.length){
        var episodes=data.episodes, current=null, i;
        if(!inlinePlayerEpisode){inlinePlayerEpisode=data.current_episode||episodes[0].key;}
        for(i=0;i<episodes.length;i++){if(episodes[i].key===inlinePlayerEpisode){current=episodes[i];break;}}
        if(!current){current=episodes[0];inlinePlayerEpisode=current.key;}
        var banner=inlinePlayerBanner(group.name?'Choose a version · '+group.name:'Choose a version to play');
        var nextEpisode=episodes[episodes.indexOf(current)+1];
        if(nextEpisode&&nextEpisode.items&&nextEpisode.items.length){
            var nextButton=document.createElement('button');
            nextButton.type='button';nextButton.className='inline-player-next';
            nextButton.textContent='Next ▶';
            nextButton.title='Next episode · '+nextEpisode.label;
            nextButton.setAttribute('aria-label',nextButton.title);
            nextButton.onclick=function(){inlinePlayerPickEpisode(nextEpisode.key);};
            banner.appendChild(nextButton);
        }
        box.appendChild(banner);
        var epSec=document.createElement('div');epSec.className='inline-player-switch-group';
        epSec.appendChild(inlinePlayerHead('Episodes',episodes.length+(group.truncated?' of '+group.episode_count:'')+' episodes'));
        var episodeRow=inlinePlayerRow('Episodes','episodes-row');
        (function(){for(var j=0;j<episodes.length;j++){
            var episode=episodes[j];
            inlinePlayerChip(episodeRow,episode.label,'',episode.key===inlinePlayerEpisode,episode.label,
                (function(key){return function(){inlinePlayerPickEpisode(key);};})(episode.key),false);
        }})();
        epSec.appendChild(episodeRow);box.appendChild(epSec);
        var qSec=document.createElement('div');qSec.className='inline-player-switch-group';
        qSec.appendChild(inlinePlayerHead('Quality',current.label||''));
        var qualityRow=inlinePlayerRow('Quality versions of this episode');
        var items=current.items||[];
        (function(){for(var k=0;k<items.length;k++){
            var item=items[k];
            inlinePlayerChip(qualityRow,item.label,inlinePlayerItemMeta(item),item.file_id===inlinePlayerFileId,item.name,
                (function(target){return function(){switchInlinePlayer(target.file_id,target.name,false);};})(item),true);
        }})();
        qSec.appendChild(qualityRow);box.appendChild(qSec);
    }else{
        var items=data.items||[];
        if(items.length<2){box.hidden=true;return;}
        box.appendChild(inlinePlayerBanner(group.name?'Choose a version · '+group.name:'Choose a version to play'));
        var qOnly=document.createElement('div');qOnly.className='inline-player-switch-group';
        var row=inlinePlayerRow('Quality versions');
        (function(){for(var j=0;j<items.length;j++){
            var item=items[j];
            inlinePlayerChip(row,item.label,inlinePlayerItemMeta(item),item.file_id===inlinePlayerFileId,item.name,
                (function(target){return function(){switchInlinePlayer(target.file_id,target.name,false);};})(item),true);
        }})();
        qOnly.appendChild(row);box.appendChild(qOnly);
    }
    if(group.truncated){var note=document.createElement('div');note.className='inline-player-switch-note';
        note.textContent=group.type==='series'?'Only the first '+episodes.length+' episodes are listed here.':'Only the first '+Math.min(items.length,300)+' files are listed here.';
        box.appendChild(note);}
    box.hidden=false;
    // Keep a later episode visible without moving the enclosing page.
    box.querySelectorAll('.inline-player-switch-row').forEach(function(row){
        var active=row.querySelector('[aria-current="true"]');
        if(!active||row.scrollHeight<=row.clientHeight)return;
        var delta=active.getBoundingClientRect().top-row.getBoundingClientRect().top;
        if(delta<0||delta+active.offsetHeight>row.clientHeight){
            row.scrollTop+=delta-(row.clientHeight-active.offsetHeight)/2;
        }
    });
}
function inlinePlayerRenderSwitches(data){
    inlinePlayerSwitches=data&&data.group?data:null;
    inlinePlayerEpisode=inlinePlayerSwitches?String(inlinePlayerSwitches.current_episode||''):'';
    inlinePlayerPaintSwitches();
}
async function inlinePlayerLoadSwitches(fileId,request){
    var box=document.getElementById('inlinePlayerSwitcher');
    if(box){box.hidden=true;box.textContent='';}
    inlinePlayerSwitches=null;
    try{
        var response=await fetch('/api/file/switches?file_id='+encodeURIComponent(fileId),
            {cache:'no-store',priority:'low',headers:inlinePlayerHeaders(),signal:inlinePlayerAbort.signal});
        if(!response.ok)return;
        var data=await response.json().catch(function(){return null;});
        if(request!==inlinePlayerRequest)return;
        inlinePlayerRenderSwitches(data);
    }catch(error){
        if(error.name==='AbortError')return;
    }
}
async function inlinePlayerPickEpisode(key){
    var data=inlinePlayerSwitches, episodes=(data&&data.episodes)||[], target=null;
    for(var i=0;i<episodes.length;i++){if(episodes[i].key===key){target=episodes[i];break;}}
    if(!target||key===inlinePlayerEpisode)return;
    var item=inlinePlayerQualityItem(target,inlinePlayerQualityForFile(inlinePlayerFileId,data));
    if(!item)return;
    // Commit the episode and file together, only after the latest request succeeds.
    return switchInlinePlayer(item.file_id,item.name,true,key);
}
async function switchInlinePlayer(fileId,title,resetPosition,episodeKey){
    var modal=document.getElementById('inlinePlayer'),video=document.getElementById('inlinePlayerVideo');
    var status=document.getElementById('inlinePlayerStatus');
    var isWatch=!!inlinePlayerWatch;
    if(!video||(!isWatch&&(!modal||modal.hidden))||!fileId)return false;
    if(fileId===inlinePlayerFileId)return true;
    if(inlinePlayerAbort)inlinePlayerAbort.abort();
    var request=++inlinePlayerRequest;
    inlinePlayerAbort=new AbortController();
    var previousId=inlinePlayerFileId, previousEpisode=inlinePlayerEpisode;
    var resume=0, wasPlaying=false;
    status.className='inline-player-status';status.textContent=resetPosition?'Loading episode…':'Switching…';
    try{
        var prepared=await inlinePlayerPrepareStream(fileId);
        if(request!==inlinePlayerRequest||(!isWatch&&modal.hidden))return false;
        if(episodeKey)inlinePlayerEpisode=episodeKey;
        if(!resetPosition&&isFinite(video.currentTime))resume=video.currentTime;
        wasPlaying=!video.paused&&!video.ended;
        inlinePlayerFileId=fileId;
        document.getElementById('inlinePlayerTitle').textContent=title||'Video';
        inlinePlayerPaintSwitches();
        var rate=video.playbackRate;
        video.pause();
        inlinePlayerDownloadLink(prepared.download);
        video.addEventListener('loadedmetadata',function(){
            if(request!==inlinePlayerRequest)return;
            if(!wasPlaying&&!resetPosition)status.textContent='';
            if(resetPosition)return;
            if(resume>0.5&&isFinite(video.duration)&&video.duration>0)video.currentTime=Math.min(resume,Math.max(0,video.duration-1));
        },{once:true});
        video.innerHTML='';
        video.defaultPlaybackRate=rate;
        video.preload=wasPlaying||resetPosition?'auto':'metadata';
        video.src=prepared.src;
        status.textContent='Loading video…';
        if(wasPlaying||resetPosition){var playing=video.play();if(playing&&playing.catch)playing.catch(function(){if(request===inlinePlayerRequest&&!video.error)status.textContent='Press play to start.';});}
        return true;
    }catch(error){
        if(error.name==='AbortError'||request!==inlinePlayerRequest)return false;
        inlinePlayerFileId=previousId;inlinePlayerEpisode=previousEpisode;
        inlinePlayerPaintSwitches();
        status.className='inline-player-status error';status.textContent=error.message||'Unable to switch this video.';
        return false;
    }
}
async function openInlinePlayer(fileId,title,recycle,activeCollection){
    var modal=document.getElementById('inlinePlayer'),video=document.getElementById('inlinePlayerVideo');
    var status=document.getElementById('inlinePlayerStatus');
    if(!modal||!fileId)return;
    inlinePlayerWatch=null;
    if(inlinePlayerAbort)inlinePlayerAbort.abort();
    if(modal.hidden){inlinePlayerPreviousFocus=document.activeElement;inlinePlayerOverflow=document.body.style.overflow;document.body.style.overflow='hidden';}
    var request=++inlinePlayerRequest;
    inlinePlayerAbort=new AbortController();
    if(video.hasAttribute('src')){video.pause();video.removeAttribute('src');video.load();}
    inlinePlayerFileId=fileId;inlinePlayerSwitches=null;inlinePlayerEpisode='';
    inlinePlayerPaintSwitches();
    document.getElementById('inlinePlayerTitle').textContent=title||'Video';
    status.className='inline-player-status';status.textContent='Preparing your video…';
    inlinePlayerDownloadLink('');
    modal.hidden=false;modal.querySelector('.inline-player-close').focus();
    try{
        var stream=inlinePlayerPrepareStream(fileId,!!recycle,activeCollection);
        if(!recycle&&!activeCollection)inlinePlayerLoadSwitches(fileId,request);
        var prepared=await stream;
        if(request!==inlinePlayerRequest||modal.hidden)return;
        inlinePlayerDownloadLink(prepared.download);
        video.preload='auto';
        video.src=prepared.src;
        status.textContent='Loading video…';
        var playing=video.play();
        if(playing&&playing.catch)playing.catch(function(){if(request===inlinePlayerRequest&&!modal.hidden&&!video.error)status.textContent='Press play to start.';});
    }catch(error){
        if(error.name==='AbortError'||request!==inlinePlayerRequest)return;
        status.className='inline-player-status error';status.textContent=error.message||'Unable to load the video.';
    }
}
function bindPlayerSeek(video){
    const screen=video.closest('.inline-player-screen');
    if(!screen)return;
    const bar=document.createElement('input'), badge=document.createElement('span');
    bar.type='range';bar.className='ip-seek';bar.step='any';bar.min=0;
    bar.setAttribute('aria-label','Seek video in seconds');
    badge.className='ip-jump';badge.hidden=true;
    let total=0,last=0,side=0,timer,fade,motion,preview=null;
    function paint(){
        const d=video.duration;
        bar.disabled=!(Number.isFinite(d)&&d>0);
        bar.max=bar.disabled?1:d;
        bar.value=bar.disabled?0:(preview??video.currentTime);
        const percent=100*bar.value/bar.max;
        bar.style.setProperty('--played',percent+'%');
        badge.style.left='clamp(34px,'+percent+'%,calc(100% - 34px))';
    }
    function reset(){
        clearTimeout(timer);clearTimeout(fade);
        preview=null;side=total=last=0;badge.hidden=true;
        paint();
    }
    const skipSeconds=5;
    function jump(dir){
        if(bar.disabled)return;
        const before=video.currentTime;
        video.currentTime=Math.max(0,Math.min(video.duration,before+dir*skipSeconds));
        total+=video.currentTime-before;
        paint();
        badge.textContent=(total>0?'+':'')+Math.round(total);
        badge.hidden=false;
        if(motion)motion.cancel();
        if(badge.animate&&!matchMedia('(prefers-reduced-motion: reduce)').matches)
            motion=badge.animate([{opacity:0,scale:.75},{opacity:1,scale:1.12,offset:.16},{scale:1,offset:.28},{opacity:1,offset:.75},{opacity:0}],750);
        clearTimeout(fade);
        fade=setTimeout(reset,750);
    }
    for(const dir of [-1,1]){
        const zone=document.createElement('button');
        zone.type='button';zone.className='ip-side';zone.style[dir<0?'left':'right']='0';
        zone.setAttribute('aria-label',(dir<0?'Back ':'Forward ')+skipSeconds+' seconds');
        zone.onclick=function(e){
            const now=performance.now();
            const repeat=side===dir&&now-last<(badge.hidden?310:600);
            if(!repeat)reset();
            side=dir;last=now;
            clearTimeout(timer);
            if(repeat||e.detail===0)jump(dir);
            else timer=setTimeout(()=>{
                if(video.paused)video.play().catch(()=>{});
                else video.pause();
            },310);
        };
        screen.append(zone);
    }
    screen.append(bar,badge);
    // Preview while dragging. A single change commits the final range request.
    bar.oninput=()=>{
        clearTimeout(timer);clearTimeout(fade);badge.hidden=true;
        preview=Number(bar.value);
        paint();
    };
    bar.onchange=()=>{
        const target=Number(bar.value);
        if(!bar.disabled)video.currentTime=target;
        reset();
    };
    bar.addEventListener('pointercancel',reset);
    bar.addEventListener('blur',reset);
    video.addEventListener('emptied',reset);
    video.addEventListener('loadstart',reset);
    for(const event of ['durationchange','timeupdate','seeking'])video.addEventListener(event,paint);
    paint();
}
function inlinePlayerBindVideo(video,isModal){
    if(!video||video.dataset.ipBound)return;
    video.dataset.ipBound='1';
    bindPlayerSeek(video);
    video.addEventListener('play',function(){video.preload='auto';});
    var isActive=function(){return isModal?(document.getElementById('inlinePlayer')&&!document.getElementById('inlinePlayer').hidden):true;};
    video.addEventListener('playing',function(){if(isActive()){var s=document.getElementById('inlinePlayerStatus');if(s){s.className='inline-player-status';s.textContent='';}}});
    video.addEventListener('error',function(){if(isActive()&&(video.getAttribute('src')||video.querySelector('source'))){var s=document.getElementById('inlinePlayerStatus');if(s){s.className='inline-player-status error';s.textContent='This video could not be played. Try downloading it or use a supported browser format.';}}});
}
function inlinePlayerInitWatch(cfg){
    inlinePlayerWatch=cfg||null;
    inlinePlayerFileId=(cfg&&cfg.fileId)||'';
    inlinePlayerDownloadLink((cfg&&cfg.downloadUrl)||'');
    inlinePlayerRenderSwitches((cfg&&cfg.switches)||null);
    inlinePlayerBindVideo(document.getElementById('inlinePlayerVideo'),false);
}
document.addEventListener('DOMContentLoaded',function(){
    var modal=document.getElementById('inlinePlayer'),video=document.getElementById('inlinePlayerVideo');
    if(!modal||!video)return;
    modal.addEventListener('click',function(e){if(e.target===modal)closeInlinePlayer();});
    document.addEventListener('keydown',function(e){
        if(modal.hidden)return;
        if(e.key==='Escape'){closeInlinePlayer();return;}
        if(e.key==='Tab'){
            var focusable=Array.from(modal.querySelectorAll('button:not([disabled]),a[href],input:not([disabled]),video[controls]')).filter(function(el){return !el.hidden;});
            if(!focusable.length)return;
            var first=focusable[0],last=focusable[focusable.length-1];
            if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus();}
            else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}
        }
    });
    inlinePlayerBindVideo(video,true);
});
