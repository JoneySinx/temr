function gmChipsHtml(){
    return GM.actors.map(function(a,i){
        return '<span class="gm-chip">'+mediaEscape(a)+'<button type="button" aria-label="Remove actor" onclick="gmActorRemove('+i+')">&times;</button></span>';
    }).join('');
}
function gmActorRender(){var box=document.getElementById('gmActorChips');if(box)box.innerHTML=gmChipsHtml();}
function gmActorAdd(name) {
    const field = document.getElementById('gmActorInput');
    name = name?.trim();
    if (!name) return true;
    if (!GM.actors.some(actor => actor.toLowerCase() === name.toLowerCase())) {
        if (name.length > 120 || GM.actors.length >= 50) {
            showToast('Use up to 50 names of 120 characters each.', 'error');
            field?.focus();
            return false;
        }
        GM.actors.push(name);
        gmActorRender();
    }
    clearTimeout(gmSuggestTimer);
    gmSuggestAbort?.abort();
    ++gmSuggestSeq;
    gmSuggestHide();
    if (field) { field.value = ''; field.focus(); }
    return true;
}
function gmActorRemove(i){GM.actors.splice(i,1);gmActorRender();}
function gmActorPick(el){gmActorAdd(el.getAttribute('data-name'));gmSuggestHide();}
function gmActorKey(e){
    if(e.key==='Enter'){
        e.preventDefault();
        var box=document.getElementById('gmActorSuggest');
        var first=box&&!box.hidden?box.querySelector('.gm-suggest-item'):null;
        if(first){gmActorPick(first);}else{gmActorAdd((document.getElementById('gmActorInput')||{}).value||'');}
    }else if(e.key==='Backspace'){
        var i=document.getElementById('gmActorInput');
        if(i&&!i.value&&GM.actors.length){gmActorRemove(GM.actors.length-1);}
    }
}
var gmSuggestTimer=null,gmSuggestSeq=0,gmSuggestAbort=null;
function gmSuggestHide(){var box=document.getElementById('gmActorSuggest');if(box){box.hidden=true;box.innerHTML='';}}
function gmActorSuggestDebounced(){clearTimeout(gmSuggestTimer);gmSuggestTimer=setTimeout(gmActorSuggestRun,180);}
async function gmActorSuggestRun(){
    var inp=document.getElementById('gmActorInput');if(!inp)return;
    var q=(inp.value||'').trim(),seq=++gmSuggestSeq;
    if(gmSuggestAbort){try{gmSuggestAbort.abort();}catch(e){}}
    if(!q){gmSuggestHide();return;}
    var box=document.getElementById('gmActorSuggest');
    try{
        gmSuggestAbort=(window.AbortController)?new AbortController():null;
        var r=await fetch('/api/actor_suggest?q='+encodeURIComponent(q),gmSuggestAbort?{signal:gmSuggestAbort.signal}:undefined);
        var d=await r.json();
        if(seq!==gmSuggestSeq||!box)return;
        var items=(d&&d.items)||[];
        if(!items.length){gmSuggestHide();return;}
        box.innerHTML=items.map(function(it){
            return '<button type="button" class="gm-suggest-item" data-name="'+mediaEscape(it.name)+'" onclick="gmActorPick(this)">'+mediaEscape(it.name)+'</button>';
        }).join('');
        box.hidden=false;
    }catch(e){}
}
function editGroup(key){
    var g=GROUP_DATA[key];if(!g||g.read_only_group)return;
    openGroupModal({mode:g.manual?'edit':'create',gid:g.gid,num:g.num,name:unesc(g.title),
        episodeKey:g.episodeKey,defaultTitle:g.defaultTitle,
        files:g.variants.slice(),groupType:g.group_type||'quality',thumbFid:g.thumb_fid||'',custom:!!g.custom_thumb,
        actors:(g.actors||[]).slice(),caption:g.caption||''});
}

async function ungroup(gid){
    if(!await appConfirm('Ungroup', 'Ungroup these files? The files will be kept and excluded from automatic grouping. You can group them manually later.'))return false;
    try{await grpPost('/api/group/delete',{group_id:gid});showToast('Group removed');refreshGridAfterEdit();return true;}
    catch(e){showToast(e.message,'error');return false;}
}
async function gmUngroup(){if(await ungroup(GM.gid))closeGroupModal();}
async function removeFromGroup(gid,fid){
    if(!await appConfirm('Remove file', 'Remove this file from the group?'))return;
    try{await grpPost('/api/group/remove_file',{group_id:gid,file_id:fid});showToast('File removed from group');refreshGridAfterEdit();}
    catch(e){showToast(e.message,'error');refreshGridAfterEdit();}
}

var GM={},gmCropper=null,gmSaveInProgress=false,gmImageReading=false,gmPickRequest=0,gmPickAbort=null;
function gmSetBusy(busy){
    var modal=document.getElementById('grpModal');if(!modal)return;
    modal.classList.toggle('gm-saving',busy);modal.setAttribute('aria-busy',busy?'true':'false');
    modal.querySelectorAll('button,input,select,textarea').forEach(function(el){
        if(busy){el.setAttribute('data-gm-was-disabled',el.disabled?'1':'0');el.disabled=true;}
        else if(el.hasAttribute('data-gm-was-disabled')){el.disabled=el.getAttribute('data-gm-was-disabled')==='1';el.removeAttribute('data-gm-was-disabled');}
    });
}
function gmCancelPickLookup(){++gmPickRequest;if(gmPickAbort){gmPickAbort.abort();gmPickAbort=null;}}
function closeGroupModal(){if(gmSaveInProgress){showToast('Please wait for the save to finish.');return;}clearTimeout(gmSearchTimer);++gmSearchRequest;gmCancelPickLookup();if(gmCropper){gmCropper.destroy();gmCropper=null;}var m=document.getElementById('grpModal');if(m)m.remove();}
function gmThumbUrl(f){
    if(typeof f.tg_thumb==='string'&&f.tg_thumb.startsWith('/api/thumb?'))return mediaEscape(f.tg_thumb);
    return '/api/thumb?file_id='+encodeURIComponent(f.file_id)+'&col='+encodeURIComponent(f.raw_collection||'primary')+'&v='+encodeURIComponent(GM.ts);
}
function openGroupModal(o){
    if(gmSaveInProgress)return;
    gmImageReading=false;
    var mode0=o.custom?'custom':(o.thumbFid?'member':'auto');
    GM={mode:o.mode,episodeKey:o.episodeKey,defaultTitle:o.defaultTitle,gid:o.gid||'',num:o.num||'',files:(o.files||[]).map(function(f){return Object.assign({},f,{originalLabel:f.episode_custom_label||''});}),
        type:o.groupType==='series'?'series':'quality',seriesOrdered:o.groupType==='series',thumbFid:o.thumbFid||'',thumbMode:mode0,
        hasCustom:!!o.custom,actors:(o.actors||[]).filter(function(a){return !!a;}).slice(),caption:String(o.caption||''),
        pick:null,pickTarget:null,pickConfirmed:false,savedGid:'',ts:Date.now()+'-'+Math.random().toString(36).slice(2)};
    closeGroupModal();
    var edit=o.mode==='edit';
    var h='<div class="edit-modal open" id="grpModal" role="dialog" aria-modal="true" aria-label="Group editor" onclick="if(event.target===this)closeGroupModal()"><div class="em-card gm-card">'+
        '<div class="gm-heading"><span class="gm-symbol"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/></svg></span><div><div class="gm-title">'+(GM.episodeKey?'Edit episode · '+mediaEscape(GM.episodeKey):edit?'Edit group #'+mediaEscape(GM.num):'Create a group')+'</div>'+
        '<div class="gm-sub"><span id="gmFileCount" aria-live="polite"></span> · '+(GM.episodeKey?'Changes apply to this episode only.':'Details and artwork')+'</div></div>'+
        '<button class="gm-close" aria-label="Close group editor" onclick="closeGroupModal()">&times;</button></div>';
    h+='<div class="gm-body"><div class="gm-label">Group name</div><input class="gm-input" id="gmName" value="'+mediaEscape(o.name||'')+'" placeholder="e.g. The Last Story">';
    h+='<div class="gm-label">Actors</div>'+
       '<div class="gm-chips" id="gmActorChips">'+gmChipsHtml()+'</div>'+
       '<div class="gm-actor-wrap"><input class="gm-input" id="gmActorInput" autocomplete="off" placeholder="Type an actor name, Enter to add..." oninput="gmActorSuggestDebounced()" onkeydown="gmActorKey(event)" onblur="setTimeout(gmSuggestHide,180)">'+
       '<div class="gm-suggest" id="gmActorSuggest" hidden></div></div>'+
       '<div class="gm-label">Search tags / caption</div>'+
       '<input class="gm-input" id="gmCaption" value="'+mediaEscape(GM.caption||'')+'" placeholder="romantic, 2019, dual audio...">';
    if(!edit){
        h+='<div class="gm-label">Add to an existing group <span style="font-weight:500">(optional)</span></div>'+
           '<input class="gm-input" id="gmSearch" placeholder="Search by group name or number" oninput="gmSearchGroups(this.value)">'+
           '<div id="gmGroupList"></div><div id="gmPickStatus" class="gm-note" role="status" aria-live="polite"></div>'+
           '<div id="gmPickNote" class="gm-note gm-join-note" role="region" aria-label="Destination group details" style="display:none"></div>';
    }
    if(!GM.episodeKey)h+='<div id="gmTypeSection"><div class="gm-label">Group type</div><fieldset class="gm-type-grid" aria-label="Group type">'+
       '<label><input type="radio" name="gmType" value="quality"'+(GM.type==='quality'?' checked':'')+' onchange="gmChangeType(this.value)">'+
       '<span class="gm-type-option"><strong>Quality versions</strong></span></label>'+
       '<label><input type="radio" name="gmType" value="series"'+(GM.type==='series'?' checked':'')+' onchange="gmChangeType(this.value)">'+
       '<span class="gm-type-option"><strong>Series / episodes</strong></span></label></fieldset>'+
       '</div>';
    h+='<div class="gm-label">Cover image</div><div class="gm-thumbs" id="gmThumbs"></div>'+
       '<input type="file" id="gmFile" accept="image/*" style="display:none" onchange="gmLocalPreview(this)">'+
       '<div id="gmCropWrap" class="cropper-container-box" style="display:none;margin-top:10px"></div>';
    h+='<div class="gm-label" id="gmMembersLabel">FILES</div><div id="gmMemberHint" class="gm-note"></div><div id="gmMembers"></div></div>';
    h+='<div class="gm-row"><button class="gm-btn alt" onclick="closeGroupModal()">Cancel</button>'+
       (edit&&!GM.episodeKey?'<button class="gm-btn" style="background:rgba(160,8,8,.85)" onclick="gmUngroup()">Ungroup</button>':'')+
       '<button class="gm-btn" id="gmSave" onclick="saveGroupModal()">Save group</button></div>';
    h+='</div></div>';
    document.body.insertAdjacentHTML('beforeend',h);
    if(GM.episodeKey){
        var nameInput=document.getElementById('gmName');
        nameInput.placeholder=GM.defaultTitle;
        nameInput.maxLength=Math.max(80,GM.defaultTitle.length);
    }
    gmRenderThumbs();gmRenderMembers();
    if(!edit)gmSyncSaveButton();
}
function gmChangeType(type){
    if(type==='series'&&!GM.seriesOrdered){
        GM.files.sort(function(a,b){return (a.episode_position||999999)-(b.episode_position||999999);});
        GM.seriesOrdered=true;
    }
    GM.type=type==='series'?'series':'quality';
    gmRenderMembers();gmRenderThumbs();
}

function gmRenderThumbs(){
    var tm=GM.thumbMode;
    var h='<button type="button" class="gm-th gm-auto'+(tm==='auto'?' on':'')+'" onclick="gmPickThumb(\'auto\',\'\')"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="M10 3l2.5 7L20 12l-7.5 2.5L10 22l-2.5-7.5L1 12l6.5-2zM19 2v5M16.5 4.5h5"/></svg>Auto</button>';
    if(GM.hasCustom){
        h+='<div class="gm-th'+(tm==='custom'?' on':'')+'" onclick="gmPickThumb(\'custom\',\'\')"><img src="/api/group/thumb?gid='+encodeURIComponent(GM.gid)+(GM.episodeKey?'&episode='+encodeURIComponent(GM.episodeKey):'')+'&v='+GM.ts+'"><em>CUSTOM</em></div>';
    }
    h+='<button type="button" class="gm-th gm-auto'+(tm==='newupload'?' on':'')+'" onclick="document.getElementById(\'gmFile\').click()"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="M12 16V3M6 9l6-6 6 6M3 15v6h18v-6"/></svg>Upload</button>';
    GM.files.forEach(function(f,i){
        var label=GM.type==='series'?(f.episode_custom_label||f.episode_detected_label||('File '+(i+1))):gmQualityLabel(f);
        h+='<div class="gm-th'+(tm==='member'&&GM.thumbFid===f.file_id?' on':'')+'" data-fid="'+mediaEscape(f.file_id)+'" onclick="gmPickThumb(\'member\',this.dataset.fid)">'+
           '<img src="'+gmThumbUrl(f)+'" loading="lazy"><em id="gmThumbLabel'+i+'">'+mediaEscape(label)+'</em></div>';
    });
    var el=document.getElementById('gmThumbs');if(el)el.innerHTML=h;
}
function gmPickThumb(mode,fid){
    GM.thumbMode=mode;GM.thumbFid=(mode==='member')?fid:'';
    if(mode!=='newupload'){
        gmImageReading=false;
        if(gmCropper){gmCropper.destroy();gmCropper=null;}
        var w=document.getElementById('gmCropWrap');if(w){w.style.display='none';w.innerHTML='';}
        var fi=document.getElementById('gmFile');if(fi)fi.value='';
    }
    gmRenderThumbs();
}
function gmLocalPreview(input){
    if(!input.files||!input.files[0])return;
    var selected=input.files[0],reader=new FileReader();gmImageReading=true;
    GM.thumbMode='newupload';GM.thumbFid='';gmRenderThumbs();
    reader.onload=function(e){
        if(!input.isConnected||!input.files||input.files[0]!==selected)return;
        gmImageReading=false;
        if(gmCropper){gmCropper.destroy();gmCropper=null;}
        var w=document.getElementById('gmCropWrap');if(!w)return;
        var img=document.createElement('img');img.id='gmCropImg';img.alt='Selected group cover';img.style.maxWidth='100%';img.style.display='block';img.src=e.target.result;
        w.style.display='block';w.replaceChildren(img);
        if(window.Cropper&&typeof window.Cropper.Cropper==='function')gmCropper=createThumbCropper(img);
    };
    reader.onerror=function(){if(input.isConnected&&input.files&&input.files[0]===selected){gmImageReading=false;input.value='';GM.thumbMode='auto';gmRenderThumbs();showToast('Could not read the selected image.','error');}};
    reader.readAsDataURL(selected);
}
function gmUpdateCount(){
    var count=document.getElementById('gmFileCount');
    if(!count)return;
    var text=GM.files.length+(GM.files.length===1?' File':' Files');
    if(GM.type==='series'&&!GM.pick){
        var keys=new Set(GM.files.map(function(f){
            var value=(f.episode_custom_label||'').trim(),old=f.originalLabel||'';
            if(!value&&old)return f.episode_hint||('file:'+f.file_id);
            var code=mediaEpisodeCode(value);
            if(value!==old&&code)return code;
            return f.episode_detected_label||code||f.episode_hint||('file:'+f.file_id);
        }));
        text=keys.size+(keys.size===1?' Episode':' Episodes')+' · '+text;
    }
    count.textContent=text;
}
function gmRenderMembers(){
    gmUpdateCount();
    var series=GM.type==='series'&&!GM.pick,h='';
    var label=document.getElementById('gmMembersLabel'),hint=document.getElementById('gmMemberHint');
    if(label)label.textContent=series?'SERIES FILES & EPISODE ORDER':GM.pick?'FILES':'FILES & QUALITY LABELS';
    if(hint)hint.textContent=series?'Use the same label for each quality, e.g. E01 or BTS. Use S01E01 for seasons. Clear a label to use the filename.':GM.pick?'Review the files to add.':'Set a label for each thumbnail. Leave blank to use the original quality.';
    GM.files.forEach(function(f,i){
        var input=series?'<input class="gm-episode-input" maxlength="80" aria-label="Episode label for file '+(i+1)+'" placeholder="'+mediaEscape(f.episode_hint||f.episode_detected_label||'e.g. S01E01 or Episode 1')+'" value="'+mediaEscape(f.episode_custom_label||'')+'" oninput="gmSetEpisodeLabel('+i+',this.value)">':'';
        if(!series&&!GM.pick)input='<input class="gm-episode-input gm-quality-input" maxlength="32" aria-label="Quality label for file '+(i+1)+'" placeholder="'+mediaEscape(gmDefaultQuality(f))+'" value="'+mediaEscape(f.quality_custom_label||'')+'" oninput="gmSetQualityLabel('+i+',this.value)">';
        var arrows=series?'<button type="button" aria-label="Move file up" onclick="gmMoveMember('+i+',-1)"'+(i===0?' disabled':'')+'>&uarr;</button>'+
                          '<button type="button" aria-label="Move file down" onclick="gmMoveMember('+i+',1)"'+(i===GM.files.length-1?' disabled':'')+'>&darr;</button>':'';
        h+='<div class="gm-mem"><b>'+mediaEscape(series?String(i+1).padStart(2,'0'):gmDefaultQuality(f))+'</b><div class="gm-mem-main">'+
           '<span class="gm-mem-name" title="'+mediaEscape(f.name||'')+'">'+mediaEscape(f.name||'Unknown file')+'</span>'+input+'</div>'+
           '<div class="gm-mem-actions">'+arrows+'<button type="button" class="gm-remove" aria-label="Remove file" onclick="gmRemoveMember('+i+')">&times;</button></div></div>';
    });
    var el=document.getElementById('gmMembers');if(el)el.innerHTML=h;
}
function gmDefaultQuality(f){return f.quality_default||qlabel(f);}
function gmQualityLabel(f){return (f.quality_custom_label||'').trim()||gmDefaultQuality(f);}
function gmSetQualityLabel(i,value){
    var f=GM.files[i];if(!f)return;
    f.quality_default=gmDefaultQuality(f);
    f.quality_custom_label=value;
    f.qualityEdited=true;
    var badge=document.getElementById('gmThumbLabel'+i);
    if(badge)badge.textContent=gmQualityLabel(f);
}
function gmSetEpisodeLabel(i,value){if(GM.files[i]){GM.files[i].episode_custom_label=value;gmUpdateCount();}}
function gmMoveMember(i,direction){
    var j=i+direction;if(j<0||j>=GM.files.length)return;
    var tmp=GM.files[i];GM.files[i]=GM.files[j];GM.files[j]=tmp;
    gmRenderMembers();gmRenderThumbs();
}
async function gmRemoveMember(i){
    var f=GM.files[i];if(!f||gmSaveInProgress)return;
    var dissolved=false;
    if(GM.mode==='edit'){
        if(!await appConfirm('Remove file', GM.episodeKey?'Remove this file from the series? The file stays in the library.':GM.files.length<=2?'A group needs at least 2 files. Removing this file will dissolve the group, not delete its files. Continue?':'Remove this file from the group?'))return;
        gmSaveInProgress=true;gmSetBusy(true);
        try{var result=await grpPost('/api/group/remove_file',{group_id:GM.gid,file_id:f.file_id});dissolved=!!result.group_deleted;}
        catch(e){showToast(e.message,'error');refreshGridAfterEdit();return;}
        finally{gmSaveInProgress=false;gmSetBusy(false);}
    }
    var index=GM.files.indexOf(f);
    if(index<0){refreshGridAfterEdit();return;}
    GM.files.splice(index,1);
    if(GM.thumbFid===f.file_id){GM.thumbFid='';GM.thumbMode='auto';}
    gmRenderThumbs();gmRenderMembers();
    if(GM.mode==='edit'){
        showToast(dissolved?'Group dissolved; files were kept':'File removed from group');
        if(dissolved||!GM.files.length)closeGroupModal();
        refreshGridAfterEdit();
    }
}

var gmSearchTimer,gmSearchRequest=0;
function gmSyncSaveButton(){
    var btn=document.getElementById('gmSave');if(!btn||gmSaveInProgress)return;
    var search=document.getElementById('gmSearch'),searching=GM.mode==='create'&&search&&search.value.trim()&&!GM.pick;
    btn.disabled=!!searching||!!(GM.pick&&(!GM.pickTarget||!GM.pickConfirmed));
}
function gmPickStatus(text,error){
    var el=document.getElementById('gmPickStatus');if(el){el.textContent=text||'';el.classList.toggle('target-error',!!error);}
}
function gmSearchGroups(q){
    clearTimeout(gmSearchTimer);gmCancelPickLookup();
    GM.pick=null;GM.pickTarget=null;GM.pickConfirmed=false;
    var section=document.getElementById('gmTypeSection'),note=document.getElementById('gmPickNote'),list=document.getElementById('gmGroupList');
    if(section)section.style.display='';if(note){note.style.display='none';note.innerHTML='';}
    q=q.trim();
    if(list)list.innerHTML=q?'<div class="gm-note">Searching groups...</div>':'';
    gmPickStatus(q?'Select a destination below, or clear the search to create a new group.':'');
    gmRenderMembers();gmSyncSaveButton();
    var request=++gmSearchRequest;
    if(!q)return;
    gmSearchTimer=setTimeout(async function(){
        try{
            var r=await fetch('/api/group/list?q='+encodeURIComponent(q||''),{cache:'no-store'}),d=await r.json(),h='';
            if(request!==gmSearchRequest||!document.getElementById('grpModal'))return;
            if(!r.ok||d.error)throw new Error(d.error||'Could not search groups.');
            (d.groups||[]).forEach(function(g){
                h+='<button type="button" class="gm-pick" data-gid="'+mediaEscape(g.id)+'" aria-pressed="false" onclick="gmPickGroup(this)"><span>#'+mediaEscape(g.num||g.id)+' '+mediaEscape(g.name)+'</span><span>'+mediaEscape(g.group_type==='series'?'SERIES':'QUALITY')+' · '+mediaEscape(g.count)+' files</span></button>';
            });
            const el=document.getElementById('gmGroupList');if(el)el.innerHTML=h||'<div class="gm-note">No matching groups.</div>';
        }catch(e){
            if(request!==gmSearchRequest||!document.getElementById('grpModal'))return;
            const el=document.getElementById('gmGroupList');if(el)el.innerHTML='';
            gmPickStatus(e.message||'Could not search groups.',true);
        }
    },250);
}
function gmPickGroup(el){
    var id=el.getAttribute('data-gid'),same=(GM.pick===id);
    gmCancelPickLookup();GM.pick=same?null:id;GM.pickTarget=null;GM.pickConfirmed=false;
    document.querySelectorAll('#gmGroupList .gm-pick').forEach(function(x){x.classList.remove('on');x.setAttribute('aria-pressed','false');});
    if(!same){el.classList.add('on');el.setAttribute('aria-pressed','true');}
    var section=document.getElementById('gmTypeSection'),note=document.getElementById('gmPickNote');
    if(section)section.style.display=same?'':'none';
    if(note){note.style.display='none';note.innerHTML='';}
    gmRenderMembers();gmSyncSaveButton();
    if(same){gmPickStatus((document.getElementById('gmSearch').value||'').trim()?'Select a destination, or clear the search to create a group.':'');}
    else gmLoadPick(id);
}
async function gmLoadPick(id,notice){
    gmCancelPickLookup();var request=gmPickRequest,state=GM,controller=new AbortController();gmPickAbort=controller;
    state.pickTarget=null;state.pickConfirmed=false;gmSyncSaveButton();
    var note=document.getElementById('gmPickNote');if(note){note.style.display='none';note.innerHTML='';}
    gmPickStatus('Looking up group #'+id+'...');
    try{
        var group=await fetchGroupPreview(id,controller.signal);
        if(GM!==state||request!==gmPickRequest||GM.pick!==id||!document.getElementById('grpModal'))return;
        state.pickTarget=group;
        note=document.getElementById('gmPickNote');
        note.innerHTML='<strong>Check the destination before joining.</strong>'+targetPreviewHtml(group)+
            '<label class="target-confirm"><input type="checkbox" id="gmConfirmTarget" onchange="gmConfirmPick(this.checked)">'+
            '<span>I checked this destination group. Its existing type and episode order will be kept.</span></label>';
        note.style.display='block';gmPickStatus(notice||'Confirm the selected group below.');gmSyncSaveButton();
    }catch(e){
        if(e.name==='AbortError'||GM!==state||request!==gmPickRequest||!document.getElementById('grpModal'))return;
        gmPickStatus(e.message||'Could not load the group. Try again.',true);
        note=document.getElementById('gmPickNote');if(note){note.style.display='block';note.innerHTML='<button type="button" class="gm-btn alt" onclick="gmRetryPick()">Retry group lookup</button>';}
    }finally{if(gmPickAbort===controller)gmPickAbort=null;}
}
function gmRetryPick(){if(GM.pick)gmLoadPick(GM.pick);}
function gmConfirmPick(checked){GM.pickConfirmed=!!checked;gmSyncSaveButton();}

async function saveGroupModal(){
    if(gmSaveInProgress)return;
    if(gmImageReading){showToast('Please wait for the image to load.','error');return;}
    var btn=document.getElementById('gmSave');
    var name=(document.getElementById('gmName').value||'').trim();
    var create=(GM.mode==='create'),joining=create&&!!GM.pick;
    var search=document.getElementById('gmSearch');
    if(create&&!joining&&search&&search.value.trim()){showToast('Select a destination or clear the group search.','error');return;}
    if(joining&&(!GM.pickTarget||!GM.pickConfirmed||GM.pickTarget.id!==GM.pick)){showToast('Please review and confirm the destination group.','error');return;}
    if(!joining&&!name&&!GM.episodeKey){showToast('Enter a group name','error');return;}
    if(create&&!joining&&GM.files.length<2){showToast('Select at least two files','error');return;}
    if(!GM.files.length){showToast('Select a file','error');return;}
    // Saving directly must also commit the last name typed on the mobile keyboard.
    if (!joining && !gmActorAdd(document.getElementById('gmActorInput')?.value)) return;
    var episodes=GM.type==='series'?{
        episode_order:GM.files.map(function(f){return f.file_id;}),
        episode_labels:GM.files.filter(function(f){return (f.episode_custom_label||'').trim();}).map(function(f){return {id:f.file_id,label:f.episode_custom_label.trim()};})
    }:{};
    if(GM.type==='quality'&&!joining){
        episodes.quality_labels=GM.files.filter(f=>f.qualityEdited).map(f=>({id:f.file_id,label:f.quality_custom_label.trim()}));
    }
    gmSaveInProgress=true;gmSetBusy(true);btn.textContent='Saving...';
    var savedAny=false,gid=GM.gid,num=GM.num,tm=GM.thumbMode,blob=null;
    try{
        if(tm==='newupload'){
            var fi=document.getElementById('gmFile'),file=fi&&fi.files&&fi.files[0];
            blob=gmCropper?await exportThumbCrop(gmCropper):file;
            if(!blob)throw new Error('Could not prepare the group cover');
        }
        var upd={group_id:gid};
        if(!joining){upd.name=name;upd.group_type=GM.type;Object.assign(upd,episodes);
            upd.actors=GM.actors.slice();upd.caption=(document.getElementById('gmCaption')||{}).value||'';}
        if(tm==='member'){
            var tf=GM.files.filter(function(f){return f.file_id===GM.thumbFid;})[0];
            upd.thumb_file_id=GM.thumbFid;upd.thumb_col=(tf&&tf.raw_collection)||'primary';upd.clear_custom=true;
        }else if(tm==='auto'){
            if(!joining){upd.thumb_file_id='';upd.clear_custom=true;}
        }else if(tm==='newupload'){
            upd.thumb_file_id='';
        }
        if(GM.episodeKey){
            var change={quality_labels:episodes.quality_labels||[],key:GM.episodeKey,label:name===GM.defaultTitle?'':name,actors:upd.actors,caption:upd.caption};
            if(tm==='auto'||tm==='member')change.thumb_file_id=upd.thumb_file_id;
            upd={group_id:gid,rename_episode:change};
        }
        if(create){
            var body=Object.assign({},upd,{items:GM.files.map(f=>({id:f.file_id})),group_id:GM.pick||''});
            if(joining)body.expected_target=GM.pickTarget.signature;
            var d=await grpPost('/api/group/save',body);
            gid=d.group_id;num=d.num;GM.savedGid=gid;
            reconcileMovedFiles(GM.files.map(f=>f.file_id),gid);
        }else{
            await grpPost('/api/group/update',upd);
        }
        savedAny=true;
        if(tm==='newupload'){
            if(blob){
                showToast('Uploading thumbnail…');
                var fd=new FormData();fd.append('group_id',gid);if(GM.episodeKey)fd.append('episode',GM.episodeKey);fd.append('image',blob,'group.jpg');
                var ur=await fetch('/api/group/upload_thumb',{method:'POST',body:fd}),ud={};
                try{ud=await ur.json();}catch(e){}
                if(!ur.ok||ud.error){throw new Error(ud.error||'Thumbnail upload failed');}
            }
        }
        showToast(GM.episodeKey?'Episode saved':'Group #'+num+' saved');
        gmSaveInProgress=false;closeGroupModal();
        toggleSelMode(false);
        refreshGridAfterEdit();
    }catch(e){
        gmSaveInProgress=false;gmSetBusy(false);
        if(joining&&!savedAny&&!GM.savedGid){
            if(e.code!=='target_changed')refreshGridAfterEdit();
            btn.textContent='Save group';
            gmLoadPick(GM.pick,e.code==='target_changed'?'Destination changed. Please review it again.':
                'The move did not finish: '+e.message+'. Check the latest destination before retrying.');
            return;
        }
        if(savedAny||GM.savedGid){
            showToast('Group #'+(num||gid)+' saved, but '+e.message+'. Please retry the remaining changes.','error');
        }else{showToast(e.message,'error');}


        refreshGridAfterEdit();
        if(GM.savedGid){closeGroupModal();toggleSelMode(false);}
        else{btn.disabled=false;btn.textContent='Save group';gmSyncSaveButton();}
    }
}
