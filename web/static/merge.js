var MERGE=null,mergeTimer=null,mergeSeq=0,mergeAbort=null;
function closeMergeModal(force){
    if(MERGE&&MERGE.saving&&!force){showToast('Please wait for the move to finish.');return;}
    clearTimeout(mergeTimer);++mergeSeq;if(mergeAbort){mergeAbort.abort();mergeAbort=null;}
    var previous=MERGE&&MERGE.returnFocus;MERGE=null;
    var modal=document.getElementById('mergeModal');if(modal)modal.remove();
    if(previous&&previous.isConnected)previous.focus();
}
function mergeModalKey(e){
    if(e.key==='Escape'){e.preventDefault();closeMergeModal();return;}
    if(e.key!=='Tab')return;
    var modal=document.getElementById('mergeModal');if(!modal)return;
    var controls=Array.from(modal.querySelectorAll('button:not([disabled]),input:not([disabled]),select:not([disabled])')).filter(function(el){return el.getClientRects().length;});
    if(!controls.length)return;
    var first=controls[0],last=controls[controls.length-1];
    if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus();}
    else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}
}
function openMergeModal(source){
    if(MERGE&&MERGE.saving)return;
    if(MERGE)closeMergeModal(true);
    MERGE={source:source,target:null,saving:false,returnFocus:document.activeElement};
    var isGroup=source.kind==='group';
    var sourceLabel=isGroup?'GROUP TO MOVE':'FILE TO MOVE';
    var sourceMeta=isGroup?((source.gid?'Group #'+source.gid+' · ':'')+source.items.length+' files'):
        (source.gid?'Currently in group #'+source.gid:'Not in a saved group');
    var warning=isGroup?(source.manual?'All files will move and the original group will be removed. The destination group keeps its ID and type.':
        'All listed files will join the destination group, which keeps its ID and type.'):
        'The file will move from any previous group to the destination group.';
    var h='<div class="edit-modal open" id="mergeModal" role="dialog" aria-modal="true" aria-labelledby="mergeTitle" onclick="if(event.target===this)closeMergeModal()" onkeydown="mergeModalKey(event)">'+
        '<div class="em-card merge-card"><div class="gm-heading"><div><div class="gm-eyebrow">Move to a group</div><div class="gm-title" id="mergeTitle">Review before merging</div>'+
        '<div class="gm-sub">Enter a group ID and check its details before continuing.</div></div><button type="button" class="gm-close" id="mergeClose" aria-label="Close" onclick="closeMergeModal()">&times;</button></div>'+
        '<div class="merge-source"><small>'+sourceLabel+'</small><strong>'+mediaEscape(source.name||'Untitled')+'</strong><div>'+mediaEscape(sourceMeta)+'</div></div>'+
        '<div class="merge-warning">'+mediaEscape(warning)+'</div><label class="gm-label" for="mergeId" style="display:block">DESTINATION GROUP ID</label>'+
        '<div class="merge-id-row"><input class="gm-input" id="mergeId" type="text" inputmode="numeric" maxlength="65" autocomplete="off" placeholder="e.g. 17" oninput="mergeLookup(false)" onkeydown="mergeInputKey(event)">'+
        '<button type="button" id="mergeCheck" class="gm-btn alt" onclick="mergeLookup(true)">Check</button></div>'+
        '<div class="merge-status" id="mergeStatus" role="status" aria-live="polite">Enter the number shown on the destination group.</div><div id="mergePreview" role="region" aria-label="Destination group details" aria-live="polite" hidden></div>'+
        '<label id="mergeConfirmWrap" class="target-confirm" hidden><input type="checkbox" id="mergeConfirm" onchange="mergeConfirmChanged()">'+
        '<span>I checked the destination group and want to move here.</span></label>'+
        '<div class="merge-row"><button type="button" class="gm-btn alt" id="mergeCancel" onclick="closeMergeModal()">Cancel</button>'+
        '<button type="button" class="gm-btn" id="mergeSubmit" onclick="submitMerge()" disabled>Confirm &amp; move</button></div></div></div>';
    document.body.insertAdjacentHTML('beforeend',h);
    document.getElementById('mergeId').focus();
}
function mergeGroup(key){
    var g=GROUP_DATA[key];if(!g||g.read_only_group)return;
    openMergeModal({kind:'group',name:unesc(g.title),gid:g.manual?String(g.gid||''):'',manual:!!g.manual,
        items:g.variants.map(function(f){return {id:f.file_id,name:f.name};})});
}
function mergeFile(fid){
    var f=FILE_DATA[fid];if(!f)return;
    openMergeModal({kind:'file',name:f.name||'Unknown file',gid:String(f.gid||''),manual:false,
        items:[{id:f.file_id,name:f.name}]});
}
function mergeTargetId(){return String(document.getElementById('mergeId').value||'').trim().replace(/^#/,'').trim();}
function mergeInputKey(e){if(e.key==='Enter'){e.preventDefault();mergeLookup(true);}}
function mergeStatus(text,error){
    var el=document.getElementById('mergeStatus');if(el){el.textContent=text;el.classList.toggle('error',!!error);}
}
function mergeEpisodeOptions(state,preview){
    var group=state.target;
    if(state.source.kind!=='file'||group.group_type!=='series')return;
    var label=document.createElement('label'),select=document.createElement('select');
    label.className='gm-label';label.style.display='block';label.htmlFor='mergeEpisode';
    label.textContent='DESTINATION EPISODE';
    select.id='mergeEpisode';select.className='gm-input';
    select.add(new Option('Select episode…',''));
    (group.episodes||[]).forEach(function(ep){
        var title=ep.label===ep.key?ep.key:ep.key+' · '+ep.label;
        select.add(new Option(title+' ('+ep.count+' files)',ep.key));
    });
    select.add(new Option('＋ Add New Episode','new'));
    if(state.source.gid!==group.id)select.add(new Option('Auto · Use file name','auto'));
    var fields=document.createElement('div');
    fields.id='mergeNewEpisode';fields.hidden=true;
    fields.innerHTML='<label>Season (optional)<input id="newSeason" class="gm-input" type="number" min="0" max="99" inputmode="numeric"></label>'+
        '<label>Episode number<input id="newEpisode" class="gm-input" type="number" min="1" max="999" inputmode="numeric" required></label>';
    preview.append(label,select,fields);
    var season=document.getElementById('newSeason'),number=document.getElementById('newEpisode');
    var keys=(group.episodes||[]).map(function(ep){return ep.key;});
    var match=/(?:^|[^a-z0-9])(?:s(?:eason)?[ ._-]*([0-9]{1,2})[ ._-]*)?(?:e(?:p(?:isode)?)?|part)[ ._-]*([0-9]{1,3})(?![a-z0-9])/i.exec(state.source.name);
    var last=keys.slice().sort(function(a,b){return a.localeCompare(b,'en',{numeric:true});}).pop()||'';
    season.value=match&&match[1]!==undefined?Number(match[1]):last.startsWith('S')?Number(last.slice(1,3)):'';
    function suggest(){
        var prefix=season.value===''?'E':'S'+String(Number(season.value)).padStart(2,'0')+'E';
        var nums=keys.filter(function(k){return k.startsWith(prefix);}).map(function(k){return Number(k.slice(prefix.length));});
        var next=nums.length?Math.max(1,Math.min(...nums)):1;
        while(nums.includes(next))next++;
        number.value=match&&Number(match[2])&&!nums.includes(Number(match[2]))?Number(match[2]):next;
    }
    suggest();
    season.oninput=suggest;
    function changed(){
        fields.hidden=select.value!=='new';
        document.getElementById('mergeConfirm').checked=false;
        if(!fields.hidden){
            var key=newEpisodeKey();
            mergeStatus(!key?'Enter a valid episode number.':keys.includes(key)?'Already exists. Select '+key+' above.':'Create '+key,!key||keys.includes(key));
        }else mergeStatus('Review the destination and confirm.');
        mergeConfirmChanged();
    }
    select.onchange=fields.oninput=changed;
}
function newEpisodeKey(){
    var s=document.getElementById('newSeason'),n=document.getElementById('newEpisode');
    if(!s||!n||!s.validity.valid||!n.validity.valid)return '';
    return (s.value===''?'':'S'+String(Number(s.value)).padStart(2,'0'))+'E'+String(Number(n.value)).padStart(2,'0');
}
function validMergeEpisode(select){
    if(!select)return true;
    if(select.value!=='new')return !!select.value;
    var key=newEpisodeKey();
    return !!key&&!(MERGE.target.episodes||[]).some(function(ep){return ep.key===key;});
}
function mergeConfirmChanged(){
    var btn=document.getElementById('mergeSubmit'),check=document.getElementById('mergeConfirm');
    var episode=document.getElementById('mergeEpisode');
    if(btn)btn.disabled=!(validMergeEpisode(episode)&&MERGE&&!MERGE.saving&&MERGE.target&&MERGE.target.id===mergeTargetId()&&check&&check.checked);
}
function mergeLookup(immediate,notice){
    var state=MERGE;if(!state||state.saving)return;
    clearTimeout(mergeTimer);if(mergeAbort){mergeAbort.abort();mergeAbort=null;}
    var seq=++mergeSeq,id=mergeTargetId(),raw=document.getElementById('mergeId').value.trim();
    state.target=null;document.getElementById('mergeConfirm').checked=false;
    document.getElementById('mergeConfirmWrap').hidden=true;
    var preview=document.getElementById('mergePreview');preview.hidden=true;preview.innerHTML='';mergeConfirmChanged();
    if(!raw||raw==='#'){mergeStatus('Enter the number shown on the destination group.');return;}
    if(!/^[0-9]{1,64}$/.test(id)){mergeStatus('Enter a valid numeric group ID.',true);return;}
    if(state.source.kind==='group'&&state.source.gid===id){
        mergeStatus('Choose a different group; this is the source group.',true);return;
    }
    mergeStatus('Looking up group #'+id+'...');
    mergeTimer=setTimeout(async function(){
        var controller=new AbortController();mergeAbort=controller;
        try{
            var group=await fetchGroupPreview(id,controller.signal);
            if(MERGE!==state||seq!==mergeSeq||mergeTargetId()!==id)return;
            if(state.source.gid===id&&(group.group_type!=='series'||!group.episodes?.length)){
                mergeStatus('This file is already in group #'+id+'.',true);return;
            }
            state.target=group;preview.innerHTML=targetPreviewHtml(group);
            mergeEpisodeOptions(state,preview);preview.hidden=false;
            document.getElementById('mergeConfirmWrap').hidden=false;
            mergeStatus(notice||'Check the name, type and file count below, then confirm.');mergeConfirmChanged();
        }catch(e){
            if(e.name==='AbortError'||MERGE!==state||seq!==mergeSeq)return;
            mergeStatus(e.message||'Could not load the group. Try again.',true);
        }finally{if(mergeAbort===controller)mergeAbort=null;}
    },immediate?0:250);
}
function mergeSetBusy(busy){
    ['mergeId','mergeCheck','mergeEpisode','newSeason','newEpisode','mergeConfirm','mergeClose','mergeCancel'].forEach(function(id){var el=document.getElementById(id);if(el)el.disabled=busy;});
    var btn=document.getElementById('mergeSubmit');if(btn){btn.textContent=busy?'Moving...':'Confirm & move';if(busy)btn.disabled=true;else mergeConfirmChanged();}
}
async function submitMerge(){
    var state=MERGE,check=document.getElementById('mergeConfirm');
    if(!state||state.saving||!state.target||!check||!check.checked||mergeTargetId()!==state.target.id)return;
    var target=state.target,source=state.source;
    var payload={group_id:target.id,items:source.items,expected_target:target.signature};
    if(source.kind==='file'&&target.group_type==='series'){
        var episode=document.getElementById('mergeEpisode');
        if(!episode||!validMergeEpisode(episode))return;
        if(episode.value==='new')payload.episode={key:newEpisodeKey(),create:true};
        else if(episode.value!=='auto')payload.episode={key:episode.value};
    }
    state.saving=true;mergeSetBusy(true);
    try{
        var d=source.kind==='group'&&source.manual?
            await grpPost('/api/group/merge',{source:source.gid,target:target.id,expected_target:target.signature}):
            await grpPost('/api/group/save',payload);
        reconcileMovedFiles(source.items.map(item=>item.id),target.id);
        state.saving=false;closeMergeModal(true);
        showToast('Moved to group #'+(d.num||target.id)+' · '+(d.group_name||target.name));refreshGridAfterEdit();
    }catch(e){
        if(MERGE!==state)return;
        state.saving=false;mergeSetBusy(false);
        var message=e.code==='target_changed'?'Destination changed. Please review the updated group again.':
            ('Move failed: '+e.message+'. Check the latest group information before retrying.');


        if(e.code!=='target_changed')refreshGridAfterEdit();
        mergeLookup(true,message);
    }
}
