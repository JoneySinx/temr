var hideSelFab=true;
var actorGalleryUrls=JSON.parse(actorPanel.dataset.gallery),actorLightboxIdx=-1;
document.addEventListener('keydown',function(e){
    var lb=document.getElementById('actorLightboxModal');
    if(lb&&lb.classList.contains('open')){
        if(e.key==='Escape'){e.preventDefault();closeLightbox();return;}
        if(e.key==='ArrowLeft'){e.preventDefault();stepLightbox(-1);return;}
        if(e.key==='ArrowRight'){e.preventDefault();stepLightbox(1);return;}
    }
    var focused=document.activeElement;
    if((e.key==='Enter'||e.key===' ')&&focused&&focused.classList&&focused.classList.contains('gallery-item-wrap')){
        e.preventDefault();openLightbox(focused.dataset.src,Number(focused.dataset.idx));return;
    }
    if(focused&&focused.classList&&focused.classList.contains('actor-tab')&&['ArrowLeft','ArrowRight','Home','End'].indexOf(e.key)>=0){
        e.preventDefault();
        var tabs=Array.prototype.slice.call(document.querySelectorAll('.actor-tab'));
        var idx=tabs.indexOf(focused);
        if(e.key==='Home')idx=0;
        else if(e.key==='End')idx=tabs.length-1;
        else idx=(idx+(e.key==='ArrowRight'?1:tabs.length-1))%tabs.length;
        var target=tabs[idx];
        if(target){activateActorTab(target.dataset.tab);target.focus();}
        return;
    }
});
document.addEventListener('pointerdown',function(e){
    var b=e.target.closest&&e.target.closest('.actor-btn');
    if(!b)return;
    if(window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;
    var r=b.getBoundingClientRect(),i=document.createElement('i'),d=Math.max(r.width,r.height);
    i.className='actor-rip';
    i.style.cssText='width:'+d+'px;height:'+d+'px;left:'+(e.clientX-r.left-d/2)+'px;top:'+(e.clientY-r.top-d/2)+'px';
    b.appendChild(i);setTimeout(function(){i.remove();},520);
});
var actorLightReturnFocus=null;
function syncLightboxNav(){
    var prev=document.getElementById('lbPrevBtn'),next=document.getElementById('lbNextBtn'),cnt=document.getElementById('lbCounter');
    var showNav=actorLightboxIdx>=0&&actorGalleryUrls.length>1;
    if(prev)prev.style.display=showNav?'grid':'none';
    if(next)next.style.display=showNav?'grid':'none';
    if(cnt){
        if(showNav){cnt.textContent=(actorLightboxIdx+1)+' / '+actorGalleryUrls.length;cnt.hidden=false;}
        else cnt.hidden=true;
    }
}
function openLightbox(s,idx){
    actorLightReturnFocus=document.activeElement;
    actorLightboxIdx=typeof idx==='number'?idx:-1;
    document.getElementById('lightboxTargetImg').src=s;
    syncLightboxNav();
    var lb=document.getElementById('actorLightboxModal');lb.style.display='flex';lb.classList.add('open');
}
function stepLightbox(delta,ev){
    if(ev)ev.stopPropagation();
    if(actorLightboxIdx<0||actorGalleryUrls.length<2)return;
    actorLightboxIdx=(actorLightboxIdx+delta+actorGalleryUrls.length)%actorGalleryUrls.length;
    document.getElementById('lightboxTargetImg').src=actorGalleryUrls[actorLightboxIdx];
    syncLightboxNav();
}
function closeLightbox(){
    var lb=document.getElementById('actorLightboxModal');
    lb.classList.remove('open');
    setTimeout(()=>{if(!lb.classList.contains('open'))lb.style.display='none';},200);
    if(actorLightReturnFocus&&actorLightReturnFocus.focus)actorLightReturnFocus.focus();
}
function animateActorGallery(){
    var grid=document.querySelector('#tab-gallery .gallery-grid');
    if(!grid)return;
    grid.querySelectorAll('img.gallery-item').forEach(function(img){
        if(img.complete&&img.naturalWidth)img.classList.add('on');
    });
    animateLibrary(grid);
}
var ACTOR_TAB_MAP={'overview':'tab-info','info':'tab-info','tab-info':'tab-info','videos':'tab-video','video':'tab-video','tab-video':'tab-video','gallery':'tab-gallery','tab-gallery':'tab-gallery'};
function activateActorTab(name,init){
    var tId=ACTOR_TAB_MAP[String(name||'').toLowerCase()]||'tab-info';
    if(tId!=='tab-video'&&selMode)toggleSelMode(false);
    document.querySelectorAll('.actor-panel').forEach(function(p){p.classList.toggle('active',p.id===tId);});
    var activeTabName='overview';
    document.querySelectorAll('.actor-tab').forEach(function(t){
        var panelId=ACTOR_TAB_MAP[t.dataset.tab]||'tab-info';
        var on=panelId===tId;
        t.classList.toggle('active',on);
        t.setAttribute('aria-pressed',String(on));
        t.setAttribute('aria-selected',String(on));
        t.tabIndex=on?0:-1;
        if(on&&t.dataset.tab)activeTabName=t.dataset.tab;
    });
    if(tId==='tab-video'){
        if(!videosLoaded)doSearch(0,true);
        else animateLibrary(document.getElementById('actor_video_results'));
    }
    if(tId==='tab-gallery')animateActorGallery();
    if(!init&&window.history&&window.history.replaceState){
        try{var u=new URL(location.href);u.searchParams.set('tab',activeTabName);history.replaceState(null,'',u.pathname+u.search);}catch(_){}
    }
}
function searchActorTag(tag){
    var aq=document.getElementById('actor_movie_q'),ac=document.getElementById('actMovieClear');
    if(aq){aq.value=String(tag||'');if(ac)ac.hidden=!aq.value.length;}

    videosLoaded=false;
    activateActorTab('videos');
    scrollActorVideoTop();
}
function switchActorTab(ev,tId){
    var name=(ev&&ev.currentTarget&&ev.currentTarget.dataset&&ev.currentTarget.dataset.tab)||tId;
    activateActorTab(name);
}
function openActorEditModal(){document.getElementById('actorEditModal').classList.add('open');document.querySelector('#actorEditModal .profile-edit-body').scrollTop=0;}
function closeActorEditModal(){var m=document.getElementById('actorEditModal'),f=m&&m.querySelector('form[data-profile-form]');if(f&&f.dataset.saving==='true'){showToast('Please wait for the save to finish.');return;}if(m)m.classList.remove('open');}
var actorAvatarInProgress=false;async function updateActorAvatar(aid,input){var field=input,f=field&&field.files[0];if(!f)return;if(actorAvatarInProgress){field.value='';showToast('Please wait for the current photo upload.');return;}actorAvatarInProgress=true;var save=document.querySelector('#actorEditModal button[type=submit]'),oldLabel=save&&save.textContent;if(save){save.disabled=true;save.textContent='Uploading photo…';}var fd=new FormData();fd.append('actor_id',aid);fd.append('photo',f);field.disabled=true;try{var r=await fetch('/api/actor/update_avatar',{method:'POST',body:fd}),d=await r.json();if(!r.ok||!d.success)throw new Error(d.error||'Upload failed');var src='/api/actor/photo?id='+encodeURIComponent(aid)+'&v='+encodeURIComponent(d.photo_revision||Date.now());document.getElementById('actorMasterAvatarImage').src=src;var preview=document.getElementById('actorEditPreview');if(preview)preview.src=src;showToast('Profile photo updated.');}catch(e){showToast(e.message||'Network update error','error');}finally{field.value='';field.disabled=false;actorAvatarInProgress=false;if(save){save.disabled=false;save.textContent=oldLabel;}}}
async function deleteGalleryImage(aid,idx,e){if(e)e.stopPropagation();if(!await appConfirm('Delete photo', "Delete this photo from gallery permanently?"))return;try{var r=await fetch('/api/actor/gallery_delete',{method:'POST',body:JSON.stringify({actor_id:aid,index:idx}),headers:{'Content-Type':'application/json'}}),d=await r.json();if(d.success){window.location.reload();}else showToast(d.error||"Delete failed!",'error');}catch(e){showToast("Network deletion error!",'error');}}
async function deleteActorProfile(id){if(!await appConfirm('Delete profile', "Are you sure you want to permanently delete this profile?"))return;try{var r=await fetch('/api/actor/delete?id='+id,{method:'POST'}),d=await r.json();if(d.success){window.location.href='/actors';}else showToast(d.error||"Deletion failed!",'error');}catch(e){showToast("Network communication error!",'error');}}
function scrollActorVideoTop(){var bar=document.querySelector('.actor-tab-bar')||document.getElementById('tab-video');if(bar&&bar.scrollIntoView)bar.scrollIntoView({behavior:window.matchMedia?.('(prefers-reduced-motion: reduce)').matches?'instant':'smooth',block:'start'});}
(function(){
    document.querySelectorAll('#tab-gallery img.gallery-item').forEach(function(im){if(im.complete&&im.naturalWidth)im.classList.add('on');});
    var initTab=new URLSearchParams(location.search).get('tab');
    if(initTab)activateActorTab(initTab,true);
})();
