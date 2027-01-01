PLAYER_CSS = r'''
.inline-player-backdrop{position:fixed;inset:0;z-index:100000;display:flex;align-items:center;justify-content:center;padding:18px;background:rgba(0,0,0,.78);backdrop-filter:blur(10px)}
.inline-player-backdrop[hidden]{display:none}
/* Reveal the center first without stretching video or reflowing controls. */
@media (prefers-reduced-motion:no-preference){
  .inline-player-backdrop:not([hidden]){
    animation:playerDim 180ms ease-out;
  }
  .inline-player-backdrop:not([hidden]) > .inline-player-card{
    animation:playerExpand 380ms cubic-bezier(.22,.65,.32,1);
  }
}
@keyframes playerExit{
  0%,30%{opacity:1}
  100%{opacity:0}
}
@keyframes playerEaseOut{
  from{transform:translateY(0) scale(1)}
  to{transform:translateY(7vh) scale(.81)}
}
.inline-player-backdrop.is-closing:not([hidden]){
  --exit-time:360ms;
  animation:playerExit var(--exit-time) ease-in-out both;
}
.inline-player-backdrop.is-closing:not([hidden]) > .inline-player-card{
  animation:playerEaseOut var(--exit-time) cubic-bezier(.35,0,.65,1) both;
}
@keyframes playerDim{
  from{opacity:0}
  to{opacity:1}
}
@keyframes playerExpand{
  0%{clip-path:inset(18% 32% round 16px);opacity:0}
  32%{clip-path:inset(0 32% round 16px);opacity:1}
  100%{clip-path:inset(0 0 round 14px);opacity:1}
}
.inline-player-card{width:min(100%,690px);max-height:calc(100dvh - 36px);overflow:auto;background:var(--card);border:1px solid var(--border);border-radius:18px;box-shadow:0 24px 80px rgba(0,0,0,.62)}
.inline-player-card.watch-card{width:100%;max-height:none;overflow:hidden}
body.light .inline-player-card,html.light .inline-player-card{box-shadow:0 24px 70px rgba(15,23,42,.22)}
.inline-player-head{display:flex;align-items:center;gap:12px;padding:14px 17px;background:linear-gradient(125deg,rgba(var(--accent-rgb),.1),transparent 55%),var(--card);border-bottom:1px solid var(--border)}
.inline-player-mark{display:grid;place-items:center;width:38px;height:38px;flex:none;color:#fff;background:linear-gradient(135deg,var(--accent),var(--accent-hover));border-radius:10px;font-size:16px;box-shadow:0 4px 12px rgba(var(--accent-rgb),.32)}
.inline-player-titlebox{flex:1;min-width:0}.inline-player-kicker{color:var(--accent);font-size:10px;letter-spacing:1.1px;text-transform:uppercase;font-weight:900}
.inline-player-title{color:var(--text);font-size:14px;font-weight:800;line-height:1.35;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin-top:2px}
.inline-player-close{display:grid;place-items:center;width:36px;height:36px;flex:none;border:1px solid var(--border);border-radius:10px;color:var(--text);background:var(--bg3);font-size:22px;line-height:1;cursor:pointer;transition:border-color .16s,background .16s,color .16s}
.inline-player-close:hover{border-color:var(--accent);color:var(--accent);background:var(--bg2)}
.inline-player-screen{background:#000;aspect-ratio:16/9;display:flex;align-items:center;justify-content:center;position:relative}
.inline-player-screen video{width:100%;height:100%;max-height:56vh;object-fit:contain;background:#000;display:block}
.inline-player-screen video{accent-color:var(--brand-bright)}
.ip-side{position:absolute;top:12%;bottom:54px;width:32%;border:0;background:transparent;padding:0;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
.ip-side:focus-visible{outline:2px solid white;outline-offset:-3px}
.ip-seek{position:absolute;left:0;bottom:-5px;width:100%;height:16px;margin:0;appearance:none;background:linear-gradient(to right,var(--brand-bright) var(--played,0%),#ffffff55 0) center/100% 4px no-repeat;cursor:pointer;accent-color:var(--brand-bright)}
.ip-seek:disabled{display:none}
.ip-seek::-webkit-slider-thumb{appearance:none;background:var(--brand-bright);width:11px;height:11px;border-radius:50%}
.ip-seek::-moz-range-thumb{background:var(--brand-bright);width:11px;height:11px;border:0;border-radius:50%}
.ip-jump{position:absolute;bottom:12px;transform:translateX(-50%);background:var(--accent);color:white;border-radius:20px;padding:4px 11px;font:700 13px/1.2 system-ui;box-shadow:0 2px 10px #0006;pointer-events:none}
.inline-player-screen:has(.ip-seek:enabled) video:not(:fullscreen)::-webkit-media-controls-timeline{display:none}
.inline-player-status{padding:9px 17px;color:var(--muted);font-size:12px;font-weight:600;line-height:1.45;background:var(--bg2);border-top:1px solid var(--border)}
.inline-player-status:empty{display:none}
.inline-player-status.error{color:#ffb4a9;background:rgba(var(--accent-rgb),.12)}
body.light .inline-player-status.error,html.light .inline-player-status.error{color:#b91c1c;background:rgba(var(--accent-rgb),.08)}
.inline-player-switcher{padding:15px 17px 14px;background:var(--card);border-top:1px solid var(--border);display:flex;flex-direction:column;gap:12px}
.inline-player-switcher[hidden]{display:none}
.inline-player-switch-banner{display:flex;align-items:center;gap:11px}
.inline-player-switch-ico{display:grid;place-items:center;width:38px;height:38px;flex:none;border-radius:11px;background:rgba(var(--accent-rgb),.14);color:#ff6b74}
body.light .inline-player-switch-ico,html.light .inline-player-switch-ico{background:rgba(var(--accent-rgb),.1);color:var(--accent)}
.inline-player-next{display:inline-flex;align-items:center;flex:none;min-height:38px;gap:6px;padding:0 12px;border-radius:8px;border:0;background:var(--accent,#ec0016);color:white;cursor:pointer;font:inherit;font-size:13px;font-weight:700}
.inline-player-next:hover{background:var(--accent-hover)}
.inline-player-next:focus-visible{outline:2px solid var(--text);outline-offset:3px}
.inline-player-switch-copy{min-width:0;flex:1}
.inline-player-switch-title{color:var(--text);font-size:15px;font-weight:900;line-height:1.25}
.inline-player-switch-sub{color:var(--muted);font-size:12px;font-weight:500;margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.inline-player-switch-group{display:flex;flex-direction:column;gap:8px}
.inline-player-switch-head{display:flex;align-items:center;justify-content:space-between;gap:10px;color:var(--muted);font-size:10px;letter-spacing:1.1px;text-transform:uppercase;font-weight:900}
.inline-player-switch-head span:last-child{letter-spacing:0;text-transform:none;font-weight:600;font-size:11px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.inline-player-switch-row{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px;max-height:240px;overflow-y:auto;padding:2px 1px;scrollbar-width:thin}
.inline-player-switch-row.episodes-row{grid-template-columns:repeat(auto-fill,minmax(min(112px,100%),1fr));max-height:152px}
.episodes-row .inline-player-chip-top{flex-wrap:wrap;gap:3px}
.episodes-row .inline-player-chip-lbl{white-space:normal;overflow-wrap:anywhere;text-align:left}
@media(max-width:440px){.inline-player-chip .inline-player-chip-top{flex-wrap:wrap;gap:3px}}
.inline-player-chip{display:flex;flex-direction:column;align-items:flex-start;justify-content:center;gap:4px;min-width:0;border:1.5px solid var(--border);background:var(--bg3);color:var(--text);padding:11px 12px;border-radius:12px;font-size:13.5px;font-weight:800;cursor:pointer;font-family:inherit;line-height:1.25;text-align:left;transition:border-color .16s,background .16s,box-shadow .16s}
.inline-player-chip:hover:not([aria-current="true"]){border-color:var(--accent);background:var(--bg2)}
.inline-player-chip:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.inline-player-chip-top{display:flex;align-items:center;justify-content:space-between;gap:8px;width:100%}
.inline-player-chip-lbl{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:14px;font-weight:900;color:var(--text)}
.inline-player-chip-state{display:none;font-size:9.5px;font-weight:900;letter-spacing:.5px;text-transform:uppercase;color:#ff6b74;flex-shrink:0}
body.light .inline-player-chip-state,html.light .inline-player-chip-state{color:#b91c1c}
.inline-player-chip[aria-current="true"]{background:linear-gradient(135deg,rgba(var(--accent-rgb),.26),rgba(var(--accent-rgb),.1));border-color:var(--accent);box-shadow:inset 3px 0 0 var(--accent);cursor:default}
body.light .inline-player-chip[aria-current="true"],html.light .inline-player-chip[aria-current="true"]{background:linear-gradient(135deg,rgba(var(--accent-rgb),.14),rgba(var(--accent-rgb),.04));box-shadow:inset 3px 0 0 var(--accent)}
.inline-player-chip[aria-current="true"] .inline-player-chip-state{display:inline-block}
.inline-player-chip-name{width:100%;font-size:11.5px;font-weight:500;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.inline-player-chip-meta{display:flex;align-items:center;gap:4px;font-size:11px;font-weight:600;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
.inline-player-switch-note{color:var(--muted);font-size:10px}
.inline-player-actions{display:flex;flex-direction:column;gap:9px;padding:12px 17px 14px;background:var(--card);border-top:1px solid var(--border)}
.inline-player-btn-row{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;width:100%}
.inline-player-action-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;min-width:0;color:var(--text);text-decoration:none;border:1px solid var(--border);background:var(--bg3);padding:10px 8px;border-radius:10px;font:inherit;font-size:12.5px;font-weight:800;cursor:pointer;white-space:nowrap;transition:border-color .16s,color .16s,background .16s}
.inline-player-action-btn[hidden]{display:none}
.inline-player-action-btn:hover{border-color:var(--accent);color:var(--accent);background:var(--bg2)}
.inline-player-action-btn:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.inline-player-open-btn{white-space:normal;line-height:1.25}
.inline-player-note{color:var(--muted);font-size:11px;line-height:1.4;text-align:center}
@media(max-width:500px){.inline-player-backdrop{padding:10px}.inline-player-card{border-radius:14px}.inline-player-head{padding:12px 13px}.inline-player-switcher{padding:13px 13px 12px}.inline-player-actions{padding:11px 13px 13px}.inline-player-screen video{max-height:50vh}}
@media(max-width:340px){.inline-player-switch-row,.inline-player-btn-row{grid-template-columns:1fr}}
'''


def build_player_card_html(mode="modal", title="", src="", mime_type="video/mp4"):
    is_watch = mode == "watch"
    card_cls = "inline-player-card watch-card" if is_watch else "inline-player-card"
    head_cls = "inline-player-head watch-head" if is_watch else "inline-player-head"
    stream_src = src + ("&amp;" if "?" in src else "?") + "inline=1"
    source_tag = f'<source src="{stream_src}" type="{mime_type}">' if is_watch and src else ""
    dl_attr = f' href="{src}"' if is_watch and src else " hidden"
    copy_attr = "" if is_watch else " hidden"
    return (
        f'<div class="{card_cls}">\n'
        f'    <div class="{head_cls}">\n'
        '      <span class="inline-player-mark" aria-hidden="true">&#9654;</span>\n'
        f'      <div class="inline-player-titlebox"><div class="inline-player-kicker">Now playing</div><div id="inlinePlayerTitle" class="inline-player-title">{title}</div></div>\n'
        '      <button type="button" class="inline-player-close" aria-label="Close player" onclick="closeInlinePlayer()">&times;</button>\n'
        '    </div>\n'
        f'    <div class="inline-player-screen"><video id="inlinePlayerVideo" controls playsinline preload="metadata">{source_tag}</video></div>\n'
        '    <div id="inlinePlayerStatus" class="inline-player-status" role="status" aria-live="polite"></div>\n'
        '    <div id="inlinePlayerSwitcher" class="inline-player-switcher" aria-label="Other versions in this group" hidden></div>\n'
        '    <div class="inline-player-actions">\n'
        '      <div class="inline-player-btn-row">\n'
        f'        <a id="inlinePlayerDownload" class="inline-player-download inline-player-action-btn"{dl_attr}>&#8595; Download</a>\n'
        f'        <button type="button" id="inlinePlayerCopy" class="inline-player-action-btn" onclick="inlinePlayerCopyLink()"{copy_attr}>&#128279; Copy link</button>\n'
        '        <button type="button" class="inline-player-action-btn" onclick="closeInlinePlayer()">Close</button>\n'
        '      </div>\n'
        '      <span class="inline-player-note">Playback depends on your browser\'s supported formats.</span>\n'
        '    </div>\n'
        '  </div>'
    )


PLAYER_MODAL_HTML = (
    '<div id="inlinePlayer" class="inline-player-backdrop" role="dialog" aria-modal="true" aria-labelledby="inlinePlayerTitle" hidden>\n'
    f'  {build_player_card_html("modal")}\n'
    '</div>'
)

PLAYER_JS = r'''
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
function playerMotionEnabled(){
    return window.matchMedia && window.matchMedia('(prefers-reduced-motion: no-preference)').matches;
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
    if(!modal||modal.hidden||modal.inert)return;
    ++inlinePlayerRequest;
    if(inlinePlayerAbort){inlinePlayerAbort.abort();inlinePlayerAbort=null;}
    inlinePlayerFileId='';inlinePlayerSwitches=null;inlinePlayerEpisode='';
    if(video)video.pause();
    function finishClose(event){
        if(event && (event.target!==modal || event.animationName!=='playerExit'))return;
        clearTimeout(inlinePlayerCloseTimer);
        modal.removeEventListener('animationend',finishClose);
        modal._finishClose=null;
        modal.hidden=true;
        modal.inert=false;
        modal.classList.remove('is-closing');
        document.body.style.overflow=inlinePlayerOverflow;
        var switcher=document.getElementById('inlinePlayerSwitcher');
        if(switcher){switcher.hidden=true;switcher.textContent='';}
        if(video){video.removeAttribute('src');video.load();}
        if(inlinePlayerPreviousFocus&&inlinePlayerPreviousFocus.isConnected)inlinePlayerPreviousFocus.focus();
    }
    if(!playerMotionEnabled()){finishClose();return;}
    modal.inert=true;
    modal.classList.add('is-closing');
    modal._finishClose=finishClose;
    modal.addEventListener('animationend',finishClose);
    // Recover if the browser suppresses animationend.
    inlinePlayerCloseTimer=setTimeout(finishClose,650);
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
    var entering=box.hidden && box.closest('.inline-player-backdrop');
    box.hidden=false;
    // Reveal the panel in place while the centered card grows around it.
    if(entering && box.animate && playerMotionEnabled()){
        box.animate([
            {height:'0px',paddingTop:'0px',paddingBottom:'0px',overflow:'hidden',opacity:0},
            {height:getComputedStyle(box).height,overflow:'hidden',opacity:1}
        ],{duration:340,easing:'cubic-bezier(.22,.7,.3,1)'});
    }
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
    clearTimeout(inlinePlayerCloseTimer);
    if(modal._finishClose){
        modal.removeEventListener('animationend',modal._finishClose);
        modal._finishClose=null;
    }
    modal.inert=false;
    modal.classList.remove('is-closing');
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
        if(modal.hidden||modal.inert)return;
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
'''

PLAYER_UI = f"<style>\n{PLAYER_CSS}\n</style>\n{PLAYER_MODAL_HTML}\n<script>\n{PLAYER_JS}\n</script>"
