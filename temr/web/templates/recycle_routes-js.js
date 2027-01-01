<script>
(function(){
  var offset=0,limit=24,total=0,query='',collection='all',busy=false,pending=false,actionBusy=false,selected=new Set(),visibleVersions={},selectedVersions={};
  var grid=document.getElementById('rbGrid'),status=document.getElementById('rbStatus');
  var count=document.getElementById('rbCount'),page=document.getElementById('rbPage');
  var prev=document.getElementById('rbPrev'),next=document.getElementById('rbNext');
  var search=document.getElementById('rbSearch'),viewFilter=document.getElementById('rbViewFilter'),copyScope=document.getElementById('rbCopyScope');
  var viewMode=viewFilter?'bin':'failed';
  var colLabel=document.getElementById('rbColLabel'),colBtn=document.getElementById('rbColBtn');
  var modeLabel=document.getElementById('rbModeLabel'),modeBtn=document.getElementById('rbModeBtn');
  var conflict=document.getElementById('rbConflict'),conflictId='',conflictRevision='',conflictBusy=false,conflictReturn=null;
  var conflictReplace=document.getElementById('rbConflictReplace'),conflictPurge=document.getElementById('rbConflictPurge'),conflictCancel=document.getElementById('rbConflictCancel');
  var mode=(typeof MediaView!=='undefined')?MediaView.get('__DEFAULT_VIEW_MODE__'):'__DEFAULT_VIEW_MODE__';
  function esc(v){return String(v==null?'':v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');}
  function setStatus(text,error){status.textContent=text||'';status.classList.toggle('error',!!error);}
  function dateText(ts){if(!ts)return 'Unknown date';try{return new Date(Number(ts)*1000).toLocaleString();}catch(e){return 'Unknown date';}}
  function closeFilterMenus(except){
    document.querySelectorAll('.rb-filters .cdd-wrap.open').forEach(function(w){
      if(w===except)return;
      w.classList.remove('open');
      var b=w.querySelector('.cdd-btn');if(b)b.setAttribute('aria-expanded','false');
    });
  }
  function closeMenus(except){
    document.querySelectorAll('.rb-card.rb-active').forEach(function(c){
      if(c===except)return;
      c.classList.remove('rb-active');
      c.querySelectorAll('[data-menu]').forEach(function(b){b.setAttribute('aria-expanded','false');});
    });
  }
  function setMode(value,save){
    var changed=mode!==value;
    mode=(value==='text')?'text':'poster';
    grid.classList.toggle('mode-text',mode==='text');
    grid.classList.toggle('mode-poster',mode==='poster');
    if(changed&&grid.childElementCount)animateLibrary(grid,null,true);
    modeLabel.textContent=mode==='text'?'📄 Text':'🖼️ Poster';
    modeBtn.setAttribute('aria-label','View mode filter: '+(mode==='text'?'Text':'Poster'));
    document.querySelectorAll('#rbModeMenu .cdd-item').forEach(function(i){
      i.classList.toggle('selected',i.dataset.val===mode);
    });
    if(save&&typeof MediaView!=='undefined')MediaView.set(mode);
  }
  function selectFilter(menu,val){
    menu.querySelectorAll('.cdd-item').forEach(function(i){i.classList.toggle('selected',i.dataset.val===val);});
  }
  function thumbnailImage(item){
    var url=String(item.thumb||'');
    if(!new RegExp('^(https?://|/)','i').test(url))return '🎬';
    return '<img src="'+esc(url)+'" alt="" loading="lazy" onerror="this.parentNode.textContent=&#39;🎬&#39;">';
  }
  function thumb(item){
    return '<div class="rb-thumb-wrap"><div class="rb-thumb">'+thumbnailImage(item)+'</div>'+
      '<button type="button" class="rb-thumb-trigger" data-menu aria-expanded="false" aria-label="Show restore and delete options for this file"></button></div>';
  }
  function card(item){
    var col=String(item.collection||'primary').toLowerCase(),gid= String(item.group_id||'');
    var playable=item.playable?'1':'0';
    return '<article class="rb-card" data-id="'+esc(item.id)+'"><label class="rb-select"><input type="checkbox" data-select-id="'+esc(item.id)+'" '+(selected.has(item.id)?'checked':'')+' aria-label="Select '+esc(item.file_name||'deleted file')+'">Select</label>'+thumb(item)+
      '<div class="rb-body">'+
      '<button type="button" class="rb-name" data-play data-id="'+esc(item.id)+'" data-name="'+esc(item.file_name||'Deleted file')+'" data-playable="'+playable+'" title="'+esc(item.file_name||'Deleted file')+'" aria-label="Play '+esc(item.file_name||'this file')+'">'+esc(item.file_name||'Deleted file')+'</button>'+
      '<button type="button" class="rb-more" data-menu aria-expanded="false" aria-label="Show restore and delete options">&#8942;</button>'+
      '<div class="rb-meta"><span class="rb-chip '+esc(col)+'">'+esc(col.toUpperCase())+'</span>'+
      (item.file_size?'<span class="rb-chip">'+esc(item.file_size)+'</span>':'')+
      (gid?'<span class="rb-chip">GROUP #'+esc(gid)+'</span>':'')+'</div>'+
      '<div class="rb-date">Deleted '+esc(dateText(item.deleted_at))+(item.deleted_by?' · by #'+esc(item.deleted_by):'')+'</div>'+
      '<div class="rb-actions" role="menu" aria-label="Recycle Bin actions">'+
      '<button type="button" class="rb-btn restore" role="menuitem" data-action="restore" data-id="'+esc(item.id)+'">♻️ Restore</button>'+
      '<button type="button" class="rb-btn purge" role="menuitem" data-action="purge" data-id="'+esc(item.id)+'">🗑 Delete forever</button></div>'+
      '</div></article>';
  }
  function activeName(item){
    var id=esc(item.id),name=esc(item.file_name||'Untitled file');
    return '<button type="button" class="rb-name" data-play data-id="'+id+'" data-name="'+name+'" data-active-collection="'+esc(item.collection||'')+'" title="'+name+'" aria-label="Play '+name+'">'+name+'</button>';
  }
  function activeCard(item){
    var id=esc(item.id),name=esc(item.file_name||'Untitled file'),col=esc(String(item.collection||'').toUpperCase());
    return '<article class="rb-card" data-id="'+id+'"><label class="rb-select"><input type="checkbox" data-select-id="'+id+'" '+(selected.has(item.id)?'checked':'')+' aria-label="Select '+name+'">Select</label><div class="rb-active-thumb">'+thumbnailImage(item)+'</div><div class="rb-body">'+activeName(item)+'<div class="rb-meta"><span class="rb-chip">'+col+'</span>'+(item.file_size?'<span class="rb-chip">'+esc(item.file_size)+'</span>':'')+'</div></div></article>';
  }
  function failureAdvice(stage){
    if(stage==='Resolution')return 'Set Quality in Edit file or retry the video check. A poster is optional.';
    if(stage.startsWith('Thumbnail'))return 'Upload a replacement image in Edit file or retry the thumbnail.';
    if(stage==='Cover sync')return 'Retry to refresh the group cover from the saved thumbnail.';
    if(stage.startsWith('Telegram'))return 'Check playback and retry when Telegram is available.';
    return 'Retry the repair. If you fixed this file manually, mark it resolved.';
  }
  function reviewCard(item){
    var id=esc(item.id),name=esc(item.file_name||'Untitled file');
    var details=(item.failures||[]).map(function(issue){
      var when=issue.at?' · '+dateText(issue.at):'';
      return '<div class="rb-issue"><strong>'+esc(issue.stage)+'</strong>'+esc(issue.reason)+
        '<small>'+esc(issue.copies.join(' · ').toUpperCase()+when)+'</small></div>'+
        '<div class="rb-advice">'+esc(failureAdvice(issue.stage))+'</div>';
    }).join('');
    var actions=details?'<button type="button" class="rb-btn" data-repair="retry">Retry repair</button>'+
      (item.failures.some(function(issue){return issue.stage==='Resolution';})?'':
        '<button type="button" class="rb-btn" data-repair="resolve">Mark resolved</button>')+
      '<button type="button" class="rb-btn purge" data-repair="delete" data-copies="'+
      esc(item.delete_sources.join(', ').toUpperCase())+'">Delete</button>':'';
    return '<article class="rb-card" data-id="'+id+'" data-revision="'+esc(item.revision)+'"><div class="rb-active-thumb">'+thumbnailImage(item)+'</div><div class="rb-body"><div>'+activeName(item)+'<div class="rb-meta"><span class="rb-chip">'+
      esc(String(item.collection||'').toUpperCase())+'</span>'+(item.file_size?'<span class="rb-chip">'+esc(item.file_size)+'</span>':'')+
      (item.duration?'<span class="rb-chip" aria-label="Duration '+esc(item.duration)+'">'+esc(item.duration)+'</span>':'')+
      '</div></div>'+(details?'<div>'+details+'</div>':'')+
      '<div class="rb-fixes"><button type="button" class="rb-btn'+(details?' primary':'')+'" data-edit-failed data-id="'+id+
      '" data-col="'+esc(item.collection)+'" data-name="'+name+'" data-caption="'+esc(item.caption||'')+
      '">Edit file</button>'+actions+'</div></div></article>';
  }
  function clearSelection(){selected.clear();selectedVersions={};grid.querySelectorAll('[data-select-id]').forEach(function(c){c.checked=false;});updateSelection();}
  var retry=document.getElementById('rbRetry');
  retry.onclick=function(){if(!busy&&!actionBusy)load();};
  function updateSelection(){
    var locked=busy||actionBusy||!retry.hidden||search.value.trim()!==query;
    grid.inert=locked;
    search.disabled=actionBusy;
    if(viewFilter){
      document.getElementById('rbBulk').hidden=viewMode==='short';
      document.getElementById('rbShortHelp').hidden=viewMode!=='short';
      document.getElementById('rbSelected').textContent=selected.size+' selected';
      ['rbBulkRestore','rbBulkPurge','rbBulkMove'].forEach(function(id){document.getElementById(id).disabled=!selected.size||locked;});
      document.getElementById('rbClearSelection').disabled=!selected.size||actionBusy;
      document.getElementById('rbBulkRestore').hidden=viewMode!=='bin';document.getElementById('rbBulkPurge').hidden=viewMode!=='bin';
      document.getElementById('rbBulkMove').hidden=viewMode!=='delete';copyScope.hidden=viewMode!=='delete'||collection!=='all';
      document.getElementById('rbSelectAll').disabled=locked;viewFilter.disabled=actionBusy;copyScope.disabled=actionBusy;
    }
    document.querySelectorAll('.rb-filters button,[data-select-id]').forEach(function(el){el.disabled=actionBusy;});
    if(locked){prev.disabled=true;next.disabled=true;}else{prev.disabled=offset<=0;next.disabled=offset+limit>=total;}
  }
  var listRequest=null;
  async function load(force=false){
    clearTimeout(searchTimer);
    if(search.value.trim()!==query){query=search.value.trim();offset=0;}
    var viewKey=JSON.stringify([viewMode,collection,query,offset]);
    if(!force&&busy&&!pending&&listRequest&&listRequest.viewKey===viewKey)return;
    if(grid.dataset.viewKey!==viewKey){
      grid.dataset.viewKey=viewKey;
      grid.replaceChildren();visibleVersions={};
    }
    grid.setAttribute('aria-busy','true');
    if(busy){pending=true;if(listRequest)listRequest.abort();return;}
    listRequest=new AbortController();listRequest.viewKey=viewKey;
    busy=true;pending=false;retry.hidden=true;updateSelection();
    var loadingView=viewMode;setStatus(viewMode==='bin'?'Loading Recycle Bin…':viewMode==='failed'?'Loading failed files…':viewMode==='short'?'Loading short files…':'Loading active files…');prev.disabled=true;next.disabled=true;
    try{
      var endpoint=loadingView==='bin'?'/api/recycle/list':loadingView==='failed'?'/api/failed-files':loadingView==='short'?'/api/recycle/short-duration':'/api/recycle/active-list';
      var r=await fetch(endpoint+'?offset='+offset+'&limit='+limit+'&q='+encodeURIComponent(query)+'&col='+encodeURIComponent(collection),{cache:'no-store',signal:listRequest.signal});
      var d=await r.json();
      if(pending||loadingView!==viewMode){pending=true;return;}
      if(!r.ok)throw new Error(d.error||'Could not load files.');
      total=Number(d.total)||0;
      if(offset>0&&offset>=total){
        offset=Math.max(0,Math.floor((total-1)/limit)*limit);
        pending=true;return;
      }
      visibleVersions={};if(loadingView==='delete')(d.items||[]).forEach(function(item){visibleVersions[item.id]=item.revision;});
      count.textContent=total+(total===1?' item':' items');
      page.textContent='Page '+(Math.floor(offset/limit)+1);
      grid.innerHTML=(d.items&&d.items.length)?d.items.map(loadingView==='bin'?card:(loadingView==='failed'||loadingView==='short')?reviewCard:activeCard).join(''):'<div class="rb-empty"><b>'+(query||collection!=='all'?'No files match these filters':loadingView==='bin'?'Recycle Bin is empty':loadingView==='failed'?'No failed files':loadingView==='short'?'No short files found':'No active files')+'</b>'+(loadingView==='bin'?'Deleted files will appear here for admin restore.':loadingView==='failed'?'Failures recorded by repair will appear here.':loadingView==='short'?'Files with a stored duration under two minutes, including zero, appear here.':'Search for active files to move to the Recycle Bin.')+'</div>';
      animateLibrary(grid);
      prev.disabled=offset<=0;next.disabled=offset+limit>=total;updateSelection();
      setStatus('');
    }catch(e){if(!pending){setStatus(e.message||'Could not load files.',true);grid.replaceChildren();count.textContent='';page.textContent='';retry.hidden=false;}}
    finally{
      listRequest=null;busy=false;updateSelection();
      if(pending){pending=false;await load(true);}
      else grid.setAttribute('aria-busy','false');
    }
  }
  async function post(path,payload){
    var r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    var d=await r.json().catch(function(){return {};});
    if(!r.ok||!d.success){var err=new Error(d.error||'The operation failed.');err.data=d;err.status=r.status;throw err;}
    return d;
  }
  function confirmRecycle(title,message,action){
    return new Promise(function(resolve){
      var dialog=document.getElementById('rbConfirm'),previous=document.activeElement;
      var cancel=document.getElementById('rbConfirmCancel'),ok=document.getElementById('rbConfirmGo');
      document.getElementById('rbConfirmTitle').textContent=title;
      document.getElementById('rbConfirmMessage').textContent=message;
      ok.textContent=action;dialog.hidden=false;cancel.focus();
      function finish(value){dialog.hidden=true;document.removeEventListener('keydown',key,true);cancel.onclick=null;ok.onclick=null;dialog.onclick=null;if(previous&&previous.isConnected)previous.focus();resolve(value);}
      function key(e){if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();finish(false);}else if(e.key==='Tab'){if((e.shiftKey&&document.activeElement===cancel)||(!e.shiftKey&&document.activeElement===ok)){e.preventDefault();(e.shiftKey?ok:cancel).focus();}}}
      document.addEventListener('keydown',key,true);cancel.onclick=function(){finish(false);};ok.onclick=function(){finish(true);};dialog.onclick=function(e){if(e.target===dialog)finish(false);};
    });
  }
  function showConflict(id,data,returnTo){
    conflictId=id;conflictRevision=data.revision||'';
    if(returnTo)conflictReturn=returnTo;
    document.getElementById('rbConflictCollection').textContent=String(data.collection||'').toUpperCase();
    document.getElementById('rbConflictName').textContent=data.current_name||'Untitled file';
    document.getElementById('rbConflictError').textContent='';
    conflict.hidden=false;conflictReplace.focus();
  }
  function closeConflict(){
    if(conflictBusy)return;
    conflict.hidden=true;conflictId='';conflictRevision='';
    if(conflictReturn&&conflictReturn.isConnected)conflictReturn.focus();
    conflictReturn=null;
  }
  async function resolveConflict(action){
    if(conflictBusy||!conflictId)return;
    var replace=action==='replace';
    conflictBusy=true;
    if(!await confirmRecycle(replace?'Replace existing file?':'Delete from Recycle Bin?',replace?'The current library record will be replaced by the Recycle Bin version. Its current admin-set thumbnail will be kept.':'Only this Recycle Bin entry will be permanently deleted. The active file stays unchanged.',replace?'Replace':'Delete forever')){conflictBusy=false;return;}
    [conflictReplace,conflictPurge,conflictCancel].forEach(function(b){b.disabled=true;});
    document.getElementById('rbConflictError').textContent='';
    try{
      await post(replace?'/api/recycle/restore':'/api/recycle/purge',replace?{id:conflictId,replace:true,revision:conflictRevision}:{id:conflictId});
      selected.delete(conflictId);conflictBusy=false;closeConflict();await load(true);
      if(!status.classList.contains('error'))setStatus(replace?'Existing file replaced with the Recycle Bin version.':'Recycle Bin entry permanently deleted. The active file was not deleted.');
    }catch(e){
      if(e.data&&e.data.conflict){showConflict(conflictId,e.data,null);document.getElementById('rbConflictError').textContent='The existing file changed. Review it before choosing again.';}
      else document.getElementById('rbConflictError').textContent=e.message||'The operation failed.';
    }finally{conflictBusy=false;[conflictReplace,conflictPurge,conflictCancel].forEach(function(b){b.disabled=false;});}
  }
  conflictReplace?.addEventListener('click',function(){resolveConflict('replace');});
  conflictPurge?.addEventListener('click',function(){resolveConflict('purge');});
  conflictCancel?.addEventListener('click',closeConflict);
  function toggleMenu(card,trigger){
    if(!card)return;
    var was=card.classList.contains('rb-active');
    closeMenus(card);
    if(was){card.classList.remove('rb-active');trigger.setAttribute('aria-expanded','false');return;}
    card.classList.add('rb-active');trigger.setAttribute('aria-expanded','true');
  }
  function pickFilter(item){
    var wrap=item.closest('.cdd-wrap'),which=wrap&&wrap.dataset.filter,val=item.dataset.val||'';
    if(which==='col'){
      if(collection!==val){clearSelection();}collection=val;if(copyScope)copyScope.value='';updateSelection();colLabel.textContent=item.dataset.label||val;colBtn.setAttribute('aria-label','Collection filter: '+(item.dataset.label||val));
      selectFilter(document.getElementById('rbColMenu'),val);offset=0;closeFilterMenus();load();return;
    }
    setMode(val,true);closeFilterMenus();
  }
  grid.addEventListener('change',function(event){var box=event.target.closest('[data-select-id]');if(!box)return;if(box.checked){selected.add(box.dataset.selectId);if(viewMode==='delete')selectedVersions[box.dataset.selectId]=visibleVersions[box.dataset.selectId];}else{selected.delete(box.dataset.selectId);delete selectedVersions[box.dataset.selectId];}updateSelection();});
  grid.addEventListener('click',async function(event){
    closeFilterMenus();
    var control=event.target.closest('[data-repair]');
    if(control&&viewMode==='failed'&&!busy&&!actionBusy){
      event.preventDefault();
      var row=control.closest('.rb-card'),title=row.querySelector('.rb-name').textContent;
      var task=control.dataset.repair,payload={id:row.dataset.id,col:collection,revision:row.dataset.revision};
      actionBusy=true;updateSelection();
      try{
        if(task==='resolve'&&!await confirmRecycle('Mark as resolved?',title+' will leave Failed Files for the copies shown. It stays in the library and will be skipped by repair.','Mark resolved'))return;
        if(task==='delete'&&!await confirmRecycle('Move to Recycle Bin?',title+' — '+control.dataset.copies+
          '. You can restore the selected copies from the Recycle Bin.','Move to Recycle Bin'))return;
        if(task==='retry'){control.textContent='Repairing…';setStatus('Retrying '+title+'…');}
        var result=await post('/api/failed-files/'+task,payload);
        await load(true);
        if(!retry.hidden)return;
        if(task==='retry')setStatus(result.resolved?'Repair complete.':'Repair still needs attention. Review the updated reason.',!result.resolved);
        else setStatus(task==='delete'?'Moved to Recycle Bin.':'Resolved. The file is still in your library.');
      }catch(e){
        await load(true);
        setStatus(e.message||'Could not update this file.',true);
      }finally{actionBusy=false;updateSelection();}
      return;
    }
    var edit=event.target.closest('[data-edit-failed]');
    if(edit&&(viewMode==='failed'||viewMode==='short')){
      event.preventDefault();
      if(typeof editFile==='function')editFile(edit.dataset.id,edit.dataset.col,encodeURIComponent(edit.dataset.name||''),encodeURIComponent(edit.dataset.caption||''));
      return;
    }
    var trigger=event.target.closest('[data-menu]');
    if(trigger){event.preventDefault();event.stopPropagation();toggleMenu(trigger.closest('.rb-card'),trigger);return;}
    var name=event.target.closest('[data-play]');
    if(name){
      event.preventDefault();closeMenus();
      var activeCol=name.dataset.activeCollection;
      if(!activeCol&&name.dataset.playable!=='1'){setStatus('This record has no Telegram media reference to play.',true);return;}
      if(typeof openInlinePlayer==='function')openInlinePlayer(name.dataset.id,name.dataset.name||name.textContent,!activeCol,activeCol);
      else setStatus('The video player is not available on this page.',true);
      return;
    }
    var button=event.target.closest('button[data-action]');if(!button||busy||actionBusy)return;
    event.preventDefault();event.stopPropagation();
    var action=button.dataset.action,id=button.dataset.id;
    actionBusy=true;updateSelection();
    if(action==='purge'&&!await confirmRecycle('Delete from Recycle Bin?','This entry will be permanently deleted and cannot be restored from the Recycle Bin. Active files are not deleted.','Delete forever')){actionBusy=false;updateSelection();return;}
    var card=button.closest('.rb-card'),returnTo=card&&card.querySelector(mode==='text'?'.rb-more':'.rb-thumb-trigger');
    closeMenus();
    button.disabled=true;setStatus(action==='restore'?'Restoring file…':'Deleting file permanently…');
    try{
      await post(action==='restore'?'/api/recycle/restore':'/api/recycle/purge',{id:id});
      selected.delete(id);await load(true);
      if(!status.classList.contains('error'))setStatus(action==='restore'?'File restored successfully.':'Recycle Bin entry permanently deleted.');
    }catch(e){
      button.disabled=false;
      if(action==='restore'&&e.data&&e.data.conflict){setStatus('');showConflict(id,e.data,returnTo);}
      else setStatus(e.message||'The operation failed.',true);
    }finally{actionBusy=false;updateSelection();}
  });
  document.addEventListener('click',function(event){
    closeMenus();
    var item=event.target.closest('.rb-filters .cdd-item');
    if(item){event.preventDefault();pickFilter(item);return;}
    var wrap=event.target.closest('.rb-filters .cdd-wrap');
    if(wrap){
      event.preventDefault();var was=wrap.classList.contains('open');closeFilterMenus(wrap);
      if(!was){wrap.classList.add('open');var b=wrap.querySelector('.cdd-btn');if(b)b.setAttribute('aria-expanded','true');}
      return;
    }
    closeFilterMenus();
    if(!event.target.closest('.rb-card'))closeMenus();
  });
  document.addEventListener('keydown',function(event){
    if(conflict&&!conflict.hidden){
      if(event.key==='Escape'){event.preventDefault();closeConflict();return;}
      if(event.key==='Tab'&&!conflictBusy){
        var buttons=[conflictReplace,conflictPurge,conflictCancel],i=buttons.indexOf(document.activeElement);
        if((event.shiftKey&&i<=0)||(!event.shiftKey&&(i===buttons.length-1||i<0))){event.preventDefault();buttons[event.shiftKey?buttons.length-1:0].focus();}
      }
      return;
    }
    if(event.key==='Escape'){closeFilterMenus();closeMenus();}
  });
  var searchTimer;
  function runSearch(){
    clearTimeout(searchTimer);
    query=search.value.trim();offset=0;load();
  }
  search.addEventListener('input',function(){
    clearSelection();
    clearTimeout(searchTimer);
    searchTimer=setTimeout(runSearch,300);
  });
  search.addEventListener('keydown',function(event){
    if(event.key==='Enter'){event.preventDefault();runSearch();}
  });
  prev.addEventListener('click',function(){if(offset>0&&!busy){offset=Math.max(0,offset-limit);load();}});
  next.addEventListener('click',function(){if(!busy&&offset+limit<total){offset+=limit;load();}});
  window.recycleRefreshAfterEdit=function(){load(true);};
  if(viewFilter){
    document.getElementById('rbClearSelection').onclick=clearSelection;
    viewFilter.addEventListener('change',function(){viewMode=viewFilter.value;clearSelection();offset=0;copyScope.value='';search.placeholder=viewMode==='bin'?'Search deleted file names…':'Search active names or captions…';search.setAttribute('aria-label',viewMode==='bin'?'Search deleted files':'Search active files');updateSelection();load();});
    document.getElementById('rbSelectAll').onclick=async function(){
      if(viewMode==='failed'||viewMode==='short'||busy||actionBusy)return;if(search.value.trim()!==query){setStatus('Wait for the current search to finish.',true);return;}actionBusy=true;updateSelection();setStatus('Selecting all matching entries…');
      try{var r=await fetch((viewMode==='bin'?'/api/recycle/select-all':'/api/recycle/active-select-all')+'?q='+encodeURIComponent(query)+'&col='+encodeURIComponent(collection),{cache:'no-store'}),d=await r.json();if(!r.ok)throw new Error(d.error||'Selection failed.');selectedVersions={};if(viewMode==='bin')selected=new Set(d.ids);else{selected=new Set((d.items||[]).map(function(i){selectedVersions[i.id]=i.revision;return i.id;}));}grid.querySelectorAll('[data-select-id]').forEach(function(c){c.checked=selected.has(c.dataset.selectId);});setStatus(selected.size+' entries selected across all pages.');}
      catch(e){setStatus(e.message||'Selection failed.',true);}finally{actionBusy=false;updateSelection();}
    };
    async function bulkRecycle(action){
      if(actionBusy||busy||!selected.size)return;actionBusy=true;updateSelection();
      var ids=Array.from(selected),purge=action==='purge';
      if(!await confirmRecycle(purge?'Permanently delete selected entries?':'Restore selected entries?',purge?('Permanently delete '+ids.length+' selected Recycle Bin entries? This cannot be undone. Active files and Telegram media are not deleted. Bulk deletion does not send files to the Delete Channel.'):('Restore '+ids.length+' selected entries? Existing library copies will not be overwritten; conflicts will stay in the bin.'),purge?'Delete forever':'Restore')){actionBusy=false;updateSelection();return;}
      var ok=0,failed=0,conflicts=0,uncertain=false;
      for(var i=0;i<ids.length;i++){
        setStatus((purge?'Deleting ':'Restoring ')+(i+1)+' / '+ids.length+'…');
        try{await post('/api/recycle/'+action,purge?{id:ids[i],bulk:true}:{id:ids[i]});selected.delete(ids[i]);ok++;}
        catch(e){if(!e.data||e.status>=500){uncertain=true;break;}if(e.data.conflict)conflicts++;else failed++;}
      }
      await load(true);actionBusy=false;updateSelection();
      if(!retry.hidden)return;
      setStatus(ok+' completed; '+conflicts+' conflicts skipped; '+failed+' failed.'+(uncertain?' Connection interrupted: check the library and Recycle Bin before retrying.':''),!!(failed||conflicts||uncertain));
    }
    async function bulkMove(){
      if(actionBusy||busy||!selected.size)return;
      var scope=collection==='all'?copyScope.value:collection;
      if(!scope){setStatus('Choose whether to hide from All or move every source copy.',true);copyScope.focus();return;}
      actionBusy=true;updateSelection();
      var ids=Array.from(selected),preview;
      try{preview=await post('/api/recycle/active-preview',{view:collection,scope:scope,items:ids.map(function(id){return {id:id,revision:selectedVersions[id]};})});}
      catch(e){actionBusy=false;updateSelection();setStatus(e.message||'Could not prepare preview.',true);return;}
      var desc=scope==='master'?'Hide these files from All only; source copies stay in their collections.':scope==='all'?'Move the captured copies from Primary, Cloud and Archive to the Recycle Bin.':'Move only the '+scope.toUpperCase()+' copies to the Recycle Bin. Other collections stay unchanged.';
      if(!await confirmRecycle('Move selected files?',preview.files+' selected files, '+preview.copies+' captured copies. '+desc+' Existing Recycle Bin entries will not be overwritten.','Move to Recycle Bin')){actionBusy=false;updateSelection();return;}
      var ok=0,failed=0,uncertain=false;
      for(var i=0;i<ids.length;i++){
        setStatus('Moving '+(i+1)+' / '+ids.length+'…');
        try{await post('/api/recycle/active-execute',{token:preview.token,id:ids[i]});selected.delete(ids[i]);delete selectedVersions[ids[i]];ok++;}
        catch(e){if(!e.data||e.status>=500||e.data.code==='preview_expired'){uncertain=true;break;}failed++;}
      }
      await load(true);actionBusy=false;updateSelection();
      if(!retry.hidden)return;
      setStatus(ok+' files completed; '+failed+' need attention.'+(failed||uncertain?' Check the library and Recycle Bin before retrying.':''),!!(failed||uncertain));
    }
    document.getElementById('rbBulkMove').onclick=bulkMove;
    document.getElementById('rbBulkRestore').onclick=function(){bulkRecycle('restore');};
    document.getElementById('rbBulkPurge').onclick=function(){bulkRecycle('purge');};
  }
  if(typeof MediaView!=='undefined'&&MediaView.subscribe){
    MediaView.subscribe(function(value){if(value==='text'||value==='poster')setMode(value,false);});
  }
  setMode(mode,false);
  load();
})();
</script>