(function(){
 const $=id=>document.getElementById(id), list=$('plList'), results=$('plResults'), search=$('plSearch');
 let current=null, items=[], listed=[], next=null, busy=false, expanded=false, viewMode=MediaView.media(), searchToken=0, searchTimer=null, searchOffset='', searchQuery='', activePlayback=null, listToken=0, listTimer=null, listLoading=false;
 const seenPlaylists=new Set(), seenVideos=new Set();
 function report(msg){$('plNotice').textContent=msg||'';}
 function reveal(element,block){if(!element||typeof element.scrollIntoView!=='function')return;let reduced=typeof window.matchMedia==='function'&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;element.scrollIntoView({behavior:reduced?'auto':'smooth',block:block});}
 function button(label,callback,classes){let b=document.createElement('button');b.type='button';b.className='pl-btn'+(classes?' '+classes:'');b.textContent=label;b.disabled=busy;b.addEventListener('click',callback);return b;}
 function renderList(){
   stopLibraryAnimation(list);$('plListSearch').disabled=busy;$('plListSearchRow').classList.toggle('loading',listLoading);$('plGrid').classList.toggle('mode-none',viewMode==='none');list.replaceChildren();
   if(!listed.length){let p=document.createElement('p');p.className='pl-list-empty';p.textContent=listLoading?'Searching…':$('plListSearch').value.trim()?'No matching playlists found.':'No playlists yet. Select New playlist to create one.';list.appendChild(p);}
   let selected=-1;
   listed.forEach((p,index)=>{
     let active=!!(expanded&&current&&current.id===p.id);if(active)selected=index;
     let entry=document.createElement('div');entry.className='pl-entry'+(active?' active':'');entry.dataset.playlistId=p.id;entry.style.order=String(index*2);entry._playlistEntranceKey=p.id;
     let b=document.createElement('button');b.type='button';b.className='pl-choice';b.disabled=busy;b.setAttribute('aria-label',p.name+', '+p.count+(p.count===1?' video':' videos'));b.setAttribute('aria-expanded',active?'true':'false');b.setAttribute('aria-controls','plDetail');
     let cover=document.createElement('span');cover.className='pl-cover';
     let icon=document.createElement('span');icon.className='pl-choice-icon';icon.setAttribute('aria-hidden','true');
     icon.innerHTML='<svg viewBox="0 0 24 24"><path d="M4 6h11M4 11h11M4 16h7"/><path d="m16 14 4 2.5-4 2.5z"/></svg>';cover.appendChild(icon);
     if(typeof p.cover==='string'&&p.cover.startsWith('/api/thumb?')){let img=document.createElement('img');img.alt='';img.loading='lazy';img.decoding='async';img.addEventListener('error',()=>img.remove());img.src=p.cover;cover.appendChild(img);}
     let badge=document.createElement('span');badge.className='pl-cover-count';badge.setAttribute('aria-hidden','true');badge.innerHTML='<svg viewBox="0 0 24 24"><path d="M4 6h11M4 11h11M4 16h7"/><path d="m16 14 4 2.5-4 2.5z"/></svg>';let number=document.createElement('span');number.textContent=String(p.count);badge.appendChild(number);cover.appendChild(badge);
     let copy=document.createElement('span');copy.className='pl-choice-copy';let name=document.createElement('span');name.className='pl-choice-name';name.textContent=p.name;
     copy.appendChild(name);let textCount=document.createElement('span');textCount.className='pl-text-count';textCount.setAttribute('aria-hidden','true');textCount.textContent=String(p.count);
     b.append(cover,copy,textCount);b.addEventListener('click',()=>openPlaylist(p.id));entry.appendChild(b);list.appendChild(entry);
   });
   animateLibrary(list,seenPlaylists);
   $('plDetail').style.order=String(selected<0?-1:selected*2+1);
   $('plMore').hidden=next===null;$('plMore').disabled=busy;
 }
 let listRequest, videoRequest;
 function cancelVideoSearch(){
   clearTimeout(searchTimer);
   ++searchToken;
   if(videoRequest)videoRequest.abort();
 }
 function syncHits(){
   const included=new Set(items.map(item=>item.file_id));
   results.querySelectorAll('button').forEach(b=>{
     const added=included.has(b.dataset.videoId);
     if(b.dataset.videoId)b.textContent=added?'Added':'＋ Add';
     b.disabled=busy||added;
   });
 }
 async function loadList(append){
   clearTimeout(listTimer);
   if(listRequest)listRequest.abort();
   let offset=append?next:0;if(offset===null)return;
   let token=++listToken,q=$('plListSearch').value.trim();
   const request=listRequest=new AbortController();
   request.firstQuery=append?null:q;
   try{let data=await apiJSON('/api/playlists?offset='+encodeURIComponent(offset)+'&q='+encodeURIComponent(q),{signal:listRequest.signal});if(token!==listToken)return;if(append){
     const seen=new Set(listed.map(p=>p.id));
     for(const entry of data.playlists){if(!seen.has(entry.id)){listed.push(entry);seen.add(entry.id);}}
   }else listed=data.playlists;next=data.next_offset;listLoading=false;renderList();}catch(e){if(token!==listToken)return;listLoading=false;renderList();throw e;}finally{if(listRequest===request)listRequest=null;}}
 function searchPlaylists(){clearTimeout(listTimer);++listToken;if(listRequest)listRequest.abort();listed=[];next=null;listLoading=true;expanded=false;cancelVideoSearch();results.hidden=true;report('');paintDetail();listTimer=setTimeout(()=>loadList(false).catch(e=>report(e.message)),300);}
 $('plListSearch').addEventListener('input',searchPlaylists);
 $('plListSearch').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();clearTimeout(listTimer);if(listRequest&&!listRequest.signal.aborted&&listRequest.firstQuery===e.target.value.trim())return;loadList(false).catch(err=>report(err.message));}});
 function paintDetail(){
   $('plEmpty').hidden=!!(current&&expanded);$('plDetail').hidden=!(current&&expanded);renderList();
   $('plDelete').disabled=busy;search.disabled=busy;$('plCreateToggle').disabled=busy;$('plCreateSubmit').disabled=busy;$('plCreateCancel').disabled=busy;$('plName').disabled=busy;
   syncHits();
   stopLibraryAnimation($('plVideos'));
   if(!current||!expanded){$('plVideos').replaceChildren();return;}
   $('plTitle').textContent=current.name;$('plTitle').setAttribute('aria-label','Close playlist '+current.name);$('plMeta').textContent=items.length+' / 500 videos · Shared with admins';$('plPlayAll').disabled=busy||!items.some(x=>x.available);
   let videos=$('plVideos');videos.replaceChildren();videos.classList.toggle('mode-none',viewMode==='none');if(!items.length){let p=document.createElement('div');p.className='pl-placeholder';p.textContent='No videos yet. Search above to add one.';videos.appendChild(p);return;}
   items.forEach((item,index)=>{
     if(!item.available){let card=document.createElement('div');card.className='file-card pl-unavailable';card._playlistEntranceKey=JSON.stringify([current.id,item.file_id]);let body=document.createElement('div');body.className='fc-body';let title=document.createElement('strong');title.textContent='Unavailable video';let note=document.createElement('small');note.className='pl-muted';note.textContent='No longer in library — remove or restore it.';let actions=document.createElement('div');actions.className='pl-unavailable-actions';let up=button('↑',()=>move(index,-1)),down=button('↓',()=>move(index,1)),remove=button('Remove',()=>mutate({action:'remove',file_id:item.file_id}),'danger');up.disabled=busy||index===0;down.disabled=busy||index===items.length-1;up.setAttribute('aria-label','Move unavailable video up');down.setAttribute('aria-label','Move unavailable video down');actions.append(up,down,remove);body.append(title,note,actions);card.appendChild(body);videos.appendChild(card);return;}
     let disabled=busy?' disabled':'';
     let actions='<button type="button" class="btn-edit" data-pl-action="up" onclick="playlistCardAction(this,event)"'+(busy||index===0?' disabled':'')+'>↑</button>'+
       '<button type="button" class="btn-edit" data-pl-action="down" onclick="playlistCardAction(this,event)"'+(busy||index===items.length-1?' disabled':'')+'>↓</button>'+
       '<button type="button" class="btn-del" data-pl-action="remove" onclick="playlistCardAction(this,event)"'+disabled+'>Remove</button>';
     let holder=document.createElement('div');holder.innerHTML=renderMediaFile(item,viewMode,{nested:true,admin:true,actions:actions,play:"playlistCardPlay(this.closest('.file-card'))"});let card=holder.firstElementChild;card._playlistEntranceKey=JSON.stringify([current.id,item.file_id]);
     card.querySelectorAll('[data-pl-action="up"]').forEach(b=>b.setAttribute('aria-label','Move '+item.name+' up'));
     card.querySelectorAll('[data-pl-action="down"]').forEach(b=>b.setAttribute('aria-label','Move '+item.name+' down'));
     videos.appendChild(card);
   });
   animateLibrary(videos,seenVideos);
 }
 function closePlaylist(){if(busy||!expanded)return;let id=current&&current.id;expanded=false;cancelVideoSearch();results.hidden=true;paintDetail();let entry=Array.from(list.querySelectorAll('.pl-entry')).find(el=>el.dataset.playlistId===id);let choice=entry&&entry.querySelector('.pl-choice');if(choice)choice.focus();}
 async function openPlaylist(id){if(busy)return;if(current&&current.id===id&&expanded){closePlaylist();return;}let same=current&&current.id===id,opened=false,focusTitle=!!(document.activeElement&&document.activeElement.classList.contains('pl-choice'));busy=true;if(!same)activePlayback=null;cancelVideoSearch();search.value='';results.hidden=true;renderList();try{let data=await apiJSON('/api/playlists/'+encodeURIComponent(id));current=data.playlist;items=data.items;expanded=true;opened=true;report('');}catch(e){report(e.message);}finally{busy=false;paintDetail();if(opened&&focusTitle)$('plTitle').focus({preventScroll:true});if(opened&&typeof window.matchMedia==='function'&&window.matchMedia('(max-width: 700px)').matches)reveal($('plDetail'),'start');}return opened;}
 window.playlistCardPlay=function(card){if(card&&!busy)playFrom(card.dataset.fid);};
 window.playlistCardAction=function(button,event){if(event)event.stopPropagation();if(busy)return;let card=button.closest('.file-card'),index=card&&items.findIndex(i=>i.file_id===card.dataset.fid);if(index==null||index<0)return;let action=button.dataset.plAction;if(action==='up')move(index,-1);else if(action==='down')move(index,1);else if(action==='remove')mutate({action:'remove',file_id:card.dataset.fid});};
 $('plTitle').addEventListener('click',closePlaylist);
 function setCreateOpen(open){$('plCreate').hidden=!open;$('plCreateToggle').setAttribute('aria-expanded',open?'true':'false');if(open)$('plName').focus();}
 $('plCreateToggle').addEventListener('click',()=>{if(!busy)setCreateOpen($('plCreate').hidden);});
 $('plCreateCancel').addEventListener('click',()=>{if(!busy){setCreateOpen(false);$('plCreateToggle').focus();}});
 bindMediaFilters(null,mode=>{
   viewMode=mode;
   paintDetail();
   animateModeSwitch($('plVideos'));
 });
 async function refresh(id){
   const [detail,list]=await Promise.allSettled([apiJSON('/api/playlists/'+encodeURIComponent(id)),loadList(false)]);
   if(detail.status==='rejected')throw detail.reason;
   current=detail.value.playlist;items=detail.value.items;paintDetail();
   if(list.status==='rejected')throw Error('Playlist refreshed. Reload to update the list.');
 }
 async function mutate(change){if(!current||busy)return;let id=current.id;busy=true;paintDetail();try{await apiJSON('/api/playlists/'+encodeURIComponent(id),{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.assign({version:current.version},change))});if(change.action==='add'&&typeof window.notifyPlaylistAdded==='function')window.notifyPlaylistAdded(current.name);await refresh(id);report('Saved.');}catch(e){report(e.message);if(e.status===409){try{await refresh(id);}catch(_){} }}finally{busy=false;paintDetail();}}
 function move(index,delta){let order=items.map(x=>x.file_id),target=index+delta;if(target<0||target>=order.length)return;[order[index],order[target]]=[order[target],order[index]];mutate({action:'reorder',file_ids:order});}
 function playFrom(id){let item=items.find(x=>x.file_id===id);if(!item||!item.available)return;activePlayback={playlist:current.id,file:id};openInlinePlayer(id,item.name);}
 $('plPlayAll').addEventListener('click',()=>{let first=items.find(x=>x.available);if(first)playFrom(first.file_id);});
 document.addEventListener('DOMContentLoaded',()=>{let video=$('inlinePlayerVideo');if(!video)return;video.addEventListener('ended',()=>{let modal=$('inlinePlayer');if(!$('plAutoplay').checked||!activePlayback||!current||activePlayback.playlist!==current.id||!modal||modal.hidden||typeof inlinePlayerFileId==='undefined'||inlinePlayerFileId!==activePlayback.file)return;let index=items.findIndex(x=>x.file_id===activePlayback.file),following=items[index+1];if(index<0||!following){activePlayback=null;return;}if(!following.available){activePlayback=null;report('The next video is unavailable. Restore or remove it to continue.');return;}playFrom(following.file_id);});});
 $('plCreate').addEventListener('submit',async e=>{e.preventDefault();if(busy)return;let name=$('plName').value.trim();if(!name){report('Enter a playlist name.');return;}busy=true;paintDetail();try{let data=await apiJSON('/api/playlists',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});$('plName').value='';setCreateOpen(false);clearTimeout(listTimer);$('plListSearch').value='';await loadList(false);busy=false;if(await openPlaylist(data.playlist.id))report('Playlist created.');}catch(error){report(error.message);}finally{busy=false;paintDetail();}});
 $('plDelete').addEventListener('click',async()=>{if(!current||busy||!await appConfirm('Delete playlist', 'Delete this playlist? Videos in the library will not be deleted.'))return;let id=current.id,version=current.version;busy=true;paintDetail();try{await apiJSON('/api/playlists/'+encodeURIComponent(id),{method:'DELETE',headers:{'Content-Type':'application/json'},body:JSON.stringify({version})});current=null;items=[];expanded=false;activePlayback=null;cancelVideoSearch();results.hidden=true;await loadList(false);report('Playlist deleted. Library videos were not deleted.');}catch(e){report(e.message);if(e.status===409){try{await refresh(id);}catch(_){}}}finally{busy=false;paintDetail();}});
 $('plMore').addEventListener('click',async()=>{if(busy)return;busy=true;paintDetail();try{await loadList(true);}catch(e){report(e.message);}finally{busy=false;paintDetail();}});
 function message(text){results.replaceChildren();let p=document.createElement('div');p.className='pl-placeholder';p.textContent=text;results.appendChild(p);results.hidden=false;}
 async function findVideos(more){let q=search.value.trim();if(!current||q.length<2){++searchToken;results.hidden=true;return;}if(!more||q!==searchQuery){searchQuery=q;searchOffset='';more=false;}if(videoRequest)videoRequest.abort();
   videoRequest=new AbortController();
   let token=++searchToken,id=current.id;if(!more)message('Searching…');try{let data=await apiJSON(librarySearchUrl(q,more?searchOffset:0,'all',{pickerMode:'tg'}),{signal:videoRequest.signal});if(token!==searchToken||!current||current.id!==id)return;if(!more)results.replaceChildren();else{let old=results.querySelector('.pl-more');if(old)old.remove();}let files=data.results||[];if(!more&&!files.length){message('No matching videos found.');return;}const included=new Set(items.map(item=>item.file_id));files.forEach(file=>{let row=document.createElement('div');row.className='pl-hit';let thumb=document.createElement('div');thumb.className='pl-thumb';thumb.setAttribute('aria-hidden','true');thumb.textContent='▶';if(typeof file.tg_thumb==='string'&&file.tg_thumb.startsWith('/api/thumb?')){let img=document.createElement('img');img.alt='';img.loading='lazy';img.addEventListener('error',()=>img.remove());img.src=file.tg_thumb;thumb.appendChild(img);}let copy=document.createElement('div');copy.className='pl-copy';let title=document.createElement('strong');title.textContent=file.name||'Untitled video';let meta=document.createElement('small');meta.textContent=[file.res,file.duration,file.size].filter(Boolean).join(' · ');copy.append(title,meta);let exists=included.has(file.file_id);let add=button(exists?'Added':'＋ Add',()=>mutate({action:'add',file_id:file.file_id}),'primary');add.dataset.videoId=file.file_id;add.disabled=busy||exists;row.append(thumb,copy,add);results.appendChild(row);});searchOffset=data.next_offset||'';if(searchOffset){let moreBtn=button('Load more',()=>findVideos(true));moreBtn.classList.add('pl-more');results.appendChild(moreBtn);}results.hidden=false;}catch(e){if(token!==searchToken)return;
   if(more){report(e.message);return;}
   message(e.message);}}
 search.addEventListener('input',()=>{cancelVideoSearch();results.hidden=true;if(search.value.trim().length<2)return;searchTimer=setTimeout(()=>findVideos(false),350);});search.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();clearTimeout(searchTimer);findVideos(false);}});

 loadList(false).catch(e=>report(e.message));
})();
