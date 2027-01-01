async function fetchGroupPreview(id,signal){
    const d = await apiJSON('/api/group/preview?id=' + encodeURIComponent(id), {signal});
    var g=d.group;
    if(!g||String(g.id)!==id||!(/^[0-9a-f]{64}$/).test(g.signature||''))throw new Error('Could not verify this group. Please try again.');
    return g;
}
function targetPreviewHtml(g){
    var url=String(g.cover||''),safe=url.indexOf('/api/thumb?')===0||url.indexOf('/api/group/thumb?')===0;
    var image=safe?'<img src="'+mediaEscape(url)+'" alt="Group thumbnail" onerror="this.hidden=true;this.parentElement.nextElementSibling.textContent=&quot;No image&quot;">':'';
    var kind=g.group_type==='series'?'Series / episodes':'Quality versions';
    return '<div class="target-preview"><div class="target-head"><div class="target-image-wrap">'+
        '<div class="target-image"><span aria-hidden="true">&#127916;</span>'+image+'</div><small>'+mediaEscape(safe?(g.cover_label||'Preview'):'No image')+'</small></div>'+
        '<div class="target-meta"><span class="target-overline">Destination group</span><div class="target-name">'+mediaEscape(g.name||'Untitled group')+'</div>'+
        '<div class="target-badges"><span class="target-badge id">GROUP #'+mediaEscape(g.id)+'</span><span class="target-badge kind">'+mediaEscape(kind)+'</span>'+
        '<span class="target-badge">'+mediaEscape(g.count)+' files</span></div></div></div></div>';
}
var activeFid = '', activeCol = '', cropperInstance = null, fileSaveInProgress = false, fileImageReading = false;
var fileEditorSeq=0,fileEditorLoaded=false,fileGroupReady=false,fileEditorGroup='',fileEditorTarget=null,fileGroupSeq=0,fileGroupAbort=null;

// A preview and the main grid can display the same file at once.
function handleThumbError(img) {
    var card=img.closest('.file-card'), box=img.closest('.poster-box');
    if(!card||!box||img._retryPending)return;
    var tries=img._thumbRetries||0;
    img.style.opacity='0';
    if(tries>=8){
        if(!box.querySelector('.thumb-error')){
            var error=document.createElement('div');
            error.className='thumb-error';
            error.style.cssText='position:absolute;inset:0;display:grid;place-items:center;background:#1f1f1f;font-size:11px;color:var(--muted)';
            error.textContent='Thumbnail failed to load';
            box.appendChild(error);
        }
        return;
    }
    var col='primary';
    try{col=new URL(img.src,location.origin).searchParams.get('col')||col;}catch(_){}
    img._thumbRetries=tries+1;
    img._retryPending=true;
    img.onload=function(){
        img.style.opacity='1';
        img._thumbRetries=0;
        img._retryPending=false;
        img.onload=null;
        var error=box.querySelector('.thumb-error');
        if(error)error.remove();
    };
    setTimeout(function(){
        if(!img.isConnected||!img._retryPending)return;
        img._retryPending=false;
        img.src=freshThumbUrl(card.dataset.fid,col);
    },Math.min(15000,2000+tries*2000));
}

function freshThumbUrl(fileId, col) {
    return '/api/thumb?file_id='+encodeURIComponent(fileId)+'&col='+encodeURIComponent(col||'primary')+'&v='+Date.now()+'-'+Math.random().toString(36).slice(2);
}
function setFileMenu(card,open){
    card.classList.toggle('admin-active',open);
    var trigger=card.querySelector('.file-poster-trigger')||card.querySelector('.text-file-trigger')||(card.matches('.text-file-trigger')?card:null);
    if(trigger)trigger.setAttribute('aria-expanded',open?'true':'false');
}
function setGroupMenu(card,open){
    card.classList.toggle('grp-active',open);
    card.querySelectorAll(':scope > .grp-master .group-poster-trigger,:scope > .grp-master .grp-textinfo[role=button],:scope > .grp-openhead[data-text-trigger]').forEach(function(b){b.setAttribute('aria-expanded',open?'true':'false');});
}
function toggleAdminBtns(card,e){
    if(e)e.stopPropagation();if(!card)return;
    var isActive=card.classList.contains('admin-active');
    document.querySelectorAll('.grp-card.grp-active').forEach(function(c){setGroupMenu(c,false);});
    document.querySelectorAll('.file-card.admin-active').forEach(function(c){setFileMenu(c,false);});
    if(!isActive)setFileMenu(card,true);
}
function textFileClick(card,e){
    if(e.target.closest('.fc-name,.text-admin-row'))return;
    toggleAdminBtns(card,e);
}
function textFileKey(card,e){
    if(e.target!==card||!(e.key==='Enter'||e.key===' '))return;
    e.preventDefault();e.stopPropagation();
    if(typeof selMode!=='undefined'&&selMode&&typeof toggleSel==='function')toggleSel(card);
    else toggleAdminBtns(card,e);
}

function posterTap(card,e){
    if(e)e.stopPropagation();if(!card)return;
    if(card.querySelector('.poster-admin')){toggleAdminBtns(card,e);return;}
    var was=card.classList.contains('group-peek');
    document.querySelectorAll('.file-card.group-peek').forEach(function(c){c.classList.remove('group-peek');});
    if(!was)card.classList.add('group-peek');
}
function sgWatch(fid){
    window.open('/setup_stream?file_id='+encodeURIComponent(fid||'')+'&mode=watch','_blank','noopener');
}

function sgThumbUrl(it){
    return '/api/thumb?file_id='+encodeURIComponent(it.file_id||'')+'&col='+encodeURIComponent(it.thumb_col||'master')+'&v='+encodeURIComponent(it.thumb_revision||'0');
}
function sgBuildGroup(d){

    var g0=d.group||{},isSeries=(g0.type==='series')||!!(d.episodes&&d.episodes.length);
    var raws=[];
    if(d.episodes&&d.episodes.length){
        d.episodes.forEach(function(ep,ei){
            var key=String(ep.key||'').replace(/^episode:/,'');
            if(!key||mediaEpisodeCode(key)!==key)key='preview-'+ei;
            (ep.items||[]).forEach(function(it){
                raws.push({it:it,epKey:key,epLabel:ep.custom||ep.label||('E'+(ei+1)),pos:ei+1});
            });
        });
    }else{
        (d.items||[]).forEach(function(it,ii){raws.push({it:it,epLabel:'',pos:ii+1});});
    }
    var variants=raws.map(function(r){
        var it=r.it,fid=String(it.file_id||'');
        return {
            file_id:fid,
            name:it.name||'Untitled',
            size:it.size||'',
            duration:it.duration||'',
            res:it.label||it.res||'',
            raw_collection:it.thumb_col||'master',
            tg_thumb:sgThumbUrl(it),
            gid:String(g0.id||''),
            group_type:isSeries?'series':String(g0.type||'quality'),
            episode_detected_label:r.epKey||'',
            episode_custom_label:r.epLabel!==r.epKey?r.epLabel:'',
            episode_label:r.epLabel,
            episode_position:r.pos
        };
    });
    var chips=Object.create(null);
    if(isSeries){
        raws.forEach(function(r){if(r.epLabel)chips[r.epLabel]=(chips[r.epLabel]||0)+1;});
    }else{
        (d.items||[]).forEach(function(it){var l=it.label||'';if(l)chips[l]=(chips[l]||0)+1;});
    }
    var common='';
    if(variants.length&&variants.every(function(v){return v.duration&&v.duration===variants[0].duration;}))common=variants[0].duration;
    return {
        key:'sg-'+String(g0.id||'0'),
        gid:String(g0.id||''),
        num:g0.num,episode_meta:g0.episode_meta||{},
        name:g0.name||'',
        title:mediaEscape(g0.name||('Group '+(g0.num||g0.id||''))),
        group_type:isSeries?'series':String(g0.type||'quality'),
        count:variants.length,
        episode_count:isSeries?(g0.episode_count||(d.episodes||[]).length||variants.length):null,
        chips:Object.keys(chips).map(function(l){return {label:l,count:chips[l]};}),
        duration:common,
        tg_thumb:variants.length?variants[0].tg_thumb:'',
        variants:variants,
        manual:false,
        read_only_group:true,
        truncated:!!g0.truncated
    };
}
function sgRow(it,epLabel,group){

    var mode=(typeof pMode!=='undefined'&&pMode)?pMode:'tg';
    var raw=String(it.file_id||'');
    var f={
        file_id:raw,
        name:it.name||'Untitled',
        size:it.size||'',
        duration:it.duration||'',
        res:it.label||it.res||'',
        tg_thumb:sgThumbUrl(it),
        raw_collection:it.thumb_col||'master',
        gid:(group&&group.id)||'',
        group_type:(group&&group.type)||'',
        episode_label:epLabel||''
    };
    var card=(typeof renderMediaFile==='function')
        ? renderMediaFile(f,mode,{nested:true,play:"sgWatch(this.closest('.file-card').dataset.fid)"})
        : '<div style="padding:12px;font-size:13px;font-weight:600">'+mediaEscape(f.name)+'</div>';
    var fid=encodeURIComponent(raw);
    return '<div class="sgm-item">'+card+'<div class="sgm-actions">'+
        '<a class="sgm-watch" href="/setup_stream?file_id='+fid+'&mode=watch" target="_blank" rel="noopener">&#9654; Watch</a>'+
        '<a class="sgm-dl" href="/setup_stream?file_id='+fid+'&mode=download">&#11015; Download</a>'+
        '</div></div>';
}
var activeGroupPreview=null;
function closeGroupPreview(restoreFocus){
    var view=activeGroupPreview;
    if(!view)return;
    activeGroupPreview=null;
    view.controller.abort();
    clearTimeout(view.timer);
    if(view.panel){
        view.panel.querySelectorAll('[data-gk]').forEach(function(el){
            var key=el.dataset.gk;
            if(typeof openGroups!=='undefined')delete openGroups[key];
            if(typeof GROUP_DATA!=='undefined')delete GROUP_DATA[key];
        });
        stopLibraryAnimation(view.panel);
        view.panel.remove();
    }
    view.card.style.display=view.display;
    view.btn.textContent=view.label;
    view.btn.removeAttribute('aria-busy');
    view.btn.setAttribute('aria-expanded','false');
    var target=view.btn.offsetWidth?view.btn:view.card.querySelector('.fc-name');
    if(restoreFocus&&view.card.isConnected&&target)target.focus({preventScroll:true});
}
async function toggleShowGroup(btn,fid){
    var card=btn.closest('.file-card');
    if(!card||!card.isConnected||card.closest('.grp-card,.sg-inline'))return;
    var same=activeGroupPreview&&activeGroupPreview.card===card;
    closeGroupPreview(false);
    if(same)return;
    var view=activeGroupPreview={card:card,btn:btn,label:btn.textContent,display:card.style.display,controller:new AbortController()};
    btn.setAttribute('aria-busy','true');
    btn.textContent='Loading…';
    view.timer=setTimeout(function(){view.controller.abort();},10000);
    try{
        var response=await fetch('/api/file/switches?file_id='+encodeURIComponent(fid),{cache:'no-store',signal:view.controller.signal});
        if(!response.ok)throw Error('Group lookup failed');
        var d=await response.json();
        if(activeGroupPreview!==view)return;
        if(!card.isConnected){closeGroupPreview(false);return;}
        var g=d&&d.group?sgBuildGroup(d):null;
        if(!g||!g.variants.length){
            closeGroupPreview(false);showToast('This group is no longer available. Refresh the list.','error');return;
        }
        var panel=view.panel=document.createElement('div');
        panel.className='sg-inline';
        panel._closePreview=function(){closeGroupPreview(true);};
        if(typeof groupHtml==='function'&&typeof openGroups!=='undefined'&&typeof renderMediaFile==='function'){
            openGroups[g.key]=1;
            panel.innerHTML=groupHtml(g);
        }else{
            var rows=[];
            if(d.episodes&&d.episodes.length){
                d.episodes.forEach(function(ep){
                    (ep.items||[]).forEach(function(it){rows.push(sgRow(it,ep.label||ep.custom||'',d.group));});
                });
            }else{
                (d.items||[]).forEach(function(it){rows.push(sgRow(it,'',d.group));});
            }
            panel.innerHTML=rows.join('');
            var cb=document.createElement('button');
            cb.type='button';cb.className='sgm-close';cb.textContent='Close group';
            cb.onclick=panel._closePreview;panel.prepend(cb);
        }
        var focus=btn===document.activeElement;
        card.after(panel);
        card.style.display='none';
        btn.setAttribute('aria-expanded','true');
        btn.removeAttribute('aria-busy');
        animateLibrary(panel);
        var head=panel.querySelector('.grp-open-title,.sgm-close');
        if(focus&&head)head.focus({preventScroll:true});
    }catch(err){
        if(activeGroupPreview!==view)return;
        closeGroupPreview(false);
        showToast('Could not load the group. Please try again.','error');
    }finally{
        clearTimeout(view.timer);
    }
}
document.addEventListener('click',function(){
    document.querySelectorAll('.file-card.admin-active').forEach(function(c){setFileMenu(c,false);});
    document.querySelectorAll('.file-card.group-peek').forEach(function(c){c.classList.remove('group-peek');});
});

async function deleteFile(fid,col){
    var copies=[col];
    try{
        var r=await fetch('/api/file_copies?file_id='+encodeURIComponent(fid));
        if(r.ok){var d=await r.json();if(d&&d.copies&&d.copies.length)copies=d.copies;}
    }catch(e){}
    deleteScopeModal(fid,col,copies);
}
function deleteScopeModal(fid,col,copies){
    var old=document.getElementById('deleteScopeModal');if(old)old.remove();
    var labels={primary:'Primary',cloud:'Cloud',archive:'Archive',master:'All'};
    var sources=['primary','cloud','archive'].filter(function(c){return copies.indexOf(c)>=0;});
    var opts=[{k:'all',t:'Delete from everywhere',d:'Every collection copy goes to the Recycle Bin.'}];
    if(copies.indexOf('master')>=0)opts.push({k:'master',t:'Hide from All only',d:'Hide from Search and groups; other collection copies stay safe.'});
    sources.forEach(function(c){opts.push({k:c,t:'From '+labels[c]+' only',d:'Move only this copy to the Recycle Bin.'});});
    if(sources.length)opts.push({k:'permanent',t:'Direct permanent delete',d:'Delete one selected collection copy without sending it to the Recycle Bin.'});
    var def=opts.some(function(o){return o.k===col;})?col:'all';
    var rows=opts.map(function(o){return '<label class="delete-choice"><input type="radio" name="delScope" value="'+o.k+'"'+(o.k===def?' checked':'')+'><span><b>'+o.t+'</b><small>'+o.d+'</small></span></label>';}).join('');
    var options=sources.map(function(c){return '<option value="'+c+'"'+(c===col?' selected':'')+'>'+labels[c]+'</option>';}).join('');
    var wrap=document.createElement('div');wrap.id='deleteScopeModal';wrap.className='delete-dialog';
    wrap.setAttribute('role','dialog');wrap.setAttribute('aria-modal','true');wrap.setAttribute('aria-labelledby','dsTitle');
    wrap.innerHTML='<div class="delete-dialog-card"><div id="dsChoose"><h2 id="dsTitle">Delete — from where?</h2><p>Choose what to delete. Permanent delete cannot be undone.</p>'+rows+
        '<div id="dsSourceWrap" hidden><label for="dsSource">Collection to permanently delete</label><select class="delete-select" id="dsSource">'+options+'</select></div></div>'+
        '<div id="dsConfirm" hidden><h2 id="dsConfirmTitle">Delete permanently?</h2><p id="dsWarning"></p><p>This removes the library record, not the original Telegram media.</p></div>'+
        '<div class="delete-dialog-actions"><button type="button" id="dsCancel">Cancel</button><button type="button" class="danger" id="dsGo">Continue</button></div></div>';
    var previous=document.activeElement,stage='choose',pending=false;
    document.body.appendChild(wrap);
    var go=wrap.querySelector('#dsGo'),cancel=wrap.querySelector('#dsCancel'),select=wrap.querySelector('#dsSource');
    function close(){if(pending)return;wrap.remove();document.removeEventListener('keydown',keyHandler);if(previous&&previous.isConnected)previous.focus();}
    function selected(){var p=wrap.querySelector('input[name=delScope]:checked');return p?p.value:'all';}
    function keyHandler(e){
        if(pending)return;
        if(e.key==='Escape'){e.preventDefault();if(stage==='confirm'){stage='choose';wrap.setAttribute('aria-labelledby','dsTitle');wrap.querySelector('#dsConfirm').hidden=true;wrap.querySelector('#dsChoose').hidden=false;go.textContent='Continue';cancel.textContent='Cancel';go.focus();}else close();}
        if(e.key==='Tab'){
            var focus=Array.from(wrap.querySelectorAll('input:not([disabled]),select:not([disabled]),button:not([disabled])')).filter(function(x){return x.offsetParent!==null;});
            var i=focus.indexOf(document.activeElement);if(focus.length&&((e.shiftKey&&i<=0)||(!e.shiftKey&&(i===focus.length-1||i<0)))){e.preventDefault();focus[e.shiftKey?focus.length-1:0].focus();}
        }
    }
    document.addEventListener('keydown',keyHandler);
    wrap.addEventListener('change',function(){wrap.querySelector('#dsSourceWrap').hidden=selected()!=='permanent';});
    wrap.addEventListener('click',function(e){if(e.target===wrap)close();});
    cancel.onclick=function(){if(stage==='confirm'){stage='choose';wrap.setAttribute('aria-labelledby','dsTitle');wrap.querySelector('#dsConfirm').hidden=true;wrap.querySelector('#dsChoose').hidden=false;go.textContent='Continue';cancel.textContent='Cancel';go.focus();}else close();};
    go.onclick=async function(){
        if(pending)return;
        var scope=selected(),permanent=scope==='permanent';
        if(permanent&&stage==='choose'){
            stage='confirm';wrap.setAttribute('aria-labelledby','dsConfirmTitle');wrap.querySelector('#dsChoose').hidden=true;wrap.querySelector('#dsConfirm').hidden=false;
            wrap.querySelector('#dsWarning').textContent='The active '+labels[select.value]+' copy will be permanently deleted without entering the Recycle Bin. Other collections and existing Recycle Bin entries stay safe.';
            go.textContent='Delete permanently';cancel.textContent='Back';cancel.focus();return;
        }
        if(permanent)scope=select.value;
        pending=true;go.disabled=true;cancel.disabled=true;
        try{
            var r=await fetch('/api/delete',{method:'POST',body:JSON.stringify({file_id:fid,scope:scope,permanent:permanent}),headers:{'Content-Type':'application/json'}});
            var res=await r.json();pending=false;close();
            if(res.success){showToast(permanent?'🗑️ '+labels[scope]+' copy permanently deleted':scope==='master'?'📚 Removed from All (other copies safe)':'♻️ File moved to Recycle Bin');refreshGridAfterEdit();}
            else{showToast(res.error||'Delete failed!','error');refreshGridAfterEdit();}
        }catch(e){pending=false;close();showToast('Delete failed. Check the library before retrying.','error');refreshGridAfterEdit();}
    };
    cancel.focus();
}

function setFileEditPreview(fid,col){
    var box=document.getElementById('emPreviewBox');box.style.display='flex';box.textContent='';
    var img=document.createElement('img');img.className='t-prev-img';img.alt='Current thumbnail';
    img.onerror=function(){box.textContent='No thumbnail available';};img.src=freshThumbUrl(fid,col);box.appendChild(img);
}
function editFile(fid, col, encName, encCaption){
    if(fileSaveInProgress)return;
    var currentName=decodeURIComponent(encName);
    var currentCaption=(encCaption&&encCaption!=='undefined')?decodeURIComponent(encCaption):'';
    activeFid=fid;activeCol=col;
    if(cropperInstance){cropperInstance.destroy();cropperInstance=null;}
    document.getElementById('emName').value=currentName;
    document.getElementById('emFile').value='';fileImageReading=false;
    document.getElementById('emImageHelp').textContent='Optional · Choose a new image and adjust its crop.';
    document.getElementById('cropContainer').style.display='none';
    var moveSelect=document.getElementById('emMoveCol');
    if(moveSelect){
        var isMaster=col==='master';
        Array.from(moveSelect.options).forEach(function(option){
            if(option.value==='master'){option.hidden=!isMaster;option.disabled=!isMaster;}
            else option.disabled=isMaster;
        });
        moveSelect.value=col;
        document.getElementById('emMoveColHelp').textContent=isMaster?'All is a catalog mirror, not a storage collection. Select Primary, Cloud or Archive in search to edit a specific copy.':'Choose where this file belongs.';
    }
    if(document.getElementById('emAddCaption'))document.getElementById('emAddCaption').value=currentCaption;
    setFileEditPreview(fid,col);
    document.getElementById('editCombinedModal').classList.add('open');
    document.querySelector('#editCombinedModal .file-editor-body').scrollTop=0;
    document.getElementById('emQuality').value='';
    document.getElementById('emGroupId').value='';
    fileEditorGroup='';fileGroupChanged();loadFileEditorDetails();
}

function closeCombinedModal(){
    if(fileSaveInProgress){showToast('Please wait for the save to finish.');return;}
    document.getElementById('editCombinedModal').classList.remove('open');
    ++fileEditorSeq;++fileGroupSeq;if(fileGroupAbort){fileGroupAbort.abort();fileGroupAbort=null;}
    if(cropperInstance){cropperInstance.destroy();cropperInstance=null;}
}

function fileEditorStatus(message,error){var el=document.getElementById('emEditorStatus');el.textContent=message;el.classList.toggle('error',!!error);}
async function loadFileEditorDetails(){
    var seq=++fileEditorSeq,fid=activeFid,col=activeCol;
    fileEditorLoaded=false;fileGroupReady=false;document.getElementById('emSaveBtn').disabled=true;
    document.getElementById('emGroupCheck').disabled=true;document.getElementById('emEditorRetry').hidden=true;
    fileEditorStatus('Loading current quality and group…',false);
    try{
        var r=await fetch('/api/file/editor?file_id='+encodeURIComponent(fid)+'&collection='+encodeURIComponent(col),{cache:'no-store'});
        var d=await r.json().catch(function(){return {};});if(!r.ok)throw new Error(d.error||'Could not load file details.');
        if(seq!==fileEditorSeq)return;
        fileEditorGroup=String(d.group_id||'');document.getElementById('emCurrentGroup').textContent=fileEditorGroup?'Current group: #'+fileEditorGroup:'Current group: None';
        document.getElementById('emQuality').value=d.quality_override||'';
        var resolutionLabel={admin:'Verified by admin',repair:'Verified by library repair',legacy:'Verified from existing thumbnail',failed:'Repair failed · See Failed Files',pending:'Resolution verification pending'};
        document.getElementById('emQualityHelp').textContent=(resolutionLabel[d.resolution_status]||'Quality')+
            (d.detected_quality?' · Detected '+d.detected_quality:'')+'. Save a quality to confirm it manually.';
        fileEditorLoaded=true;fileGroupReady=true;document.getElementById('emSaveBtn').disabled=false;document.getElementById('emGroupCheck').disabled=false;
        fileEditorStatus('',false);
    }catch(e){if(seq!==fileEditorSeq)return;fileEditorStatus(e.message||'Could not load file details.',true);document.getElementById('emEditorRetry').hidden=false;}
}
function fileGroupStatus(message,error){var el=document.getElementById('emGroupStatus');el.textContent=message;el.classList.toggle('error',!!error);}
function fileGroupId(){return document.getElementById('emGroupId').value.trim().replace(/^#/,'').trim();}
function fileGroupChanged(){
    ++fileGroupSeq;if(fileGroupAbort){fileGroupAbort.abort();fileGroupAbort=null;}fileEditorTarget=null;
    document.getElementById('emGroupPreview').hidden=true;document.getElementById('emGroupConfirmWrap').hidden=true;
    document.getElementById('emGroupConfirm').checked=false;document.getElementById('emGroupMove').disabled=true;
    fileGroupStatus('Enter a destination ID and check the group before moving.',false);
}
async function checkFileGroup(){
    if(!fileEditorLoaded||!fileGroupReady||fileSaveInProgress)return;
    fileGroupChanged();var id=fileGroupId(),seq=fileGroupSeq;
    if(!/^[0-9]{1,64}$/.test(id)){fileGroupStatus('Enter a valid numeric group ID.',true);return;}
    if(id===fileEditorGroup){fileGroupStatus('This file is already in group #'+id+'.',true);return;}
    fileGroupStatus('Looking up group #'+id+'…',false);
    var controller=new AbortController();fileGroupAbort=controller;
    try{
        var d=await fetchGroupPreview(id,controller.signal);
        if(seq!==fileGroupSeq||fileGroupId()!==id)return;
        fileEditorTarget=d;
        var preview=document.getElementById('emGroupPreview');preview.innerHTML=targetPreviewHtml(d);
        preview.hidden=false;document.getElementById('emGroupConfirmWrap').hidden=false;
        fileGroupStatus('Review the destination before moving. If the old group has fewer than two files left, it will be dissolved.',false);
    }catch(e){if(e.name!=='AbortError'&&seq===fileGroupSeq)fileGroupStatus(e.message||'Could not load group.',true);}
    finally{if(fileGroupAbort===controller)fileGroupAbort=null;}
}
function fileGroupConfirmChanged(){document.getElementById('emGroupMove').disabled=!(fileEditorTarget&&fileGroupId()===fileEditorTarget.id&&document.getElementById('emGroupConfirm').checked&&!fileSaveInProgress);}
async function moveFileFromEditor(){
    var target=fileEditorTarget;if(fileSaveInProgress||!fileEditorLoaded||!target||fileGroupId()!==target.id||!document.getElementById('emGroupConfirm').checked)return;
    fileSaveInProgress=true;document.getElementById('emSaveBtn').disabled=true;document.getElementById('emGroupCheck').disabled=true;document.getElementById('emGroupMove').disabled=true;document.getElementById('emGroupId').disabled=true;document.getElementById('emGroupConfirm').disabled=true;
    try{
        var r=await fetch('/api/group/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({group_id:target.id,items:[{id:activeFid}],expected_target:target.signature})});
        var d=await r.json().catch(function(){return {};});if(!r.ok||!d.success)throw new Error(d.code==='target_changed'?'Destination changed. Check the group again.':(d.error||'Move failed.'));
        if(typeof reconcileMovedFiles==='function')reconcileMovedFiles([activeFid],target.id);
        fileEditorGroup=String(d.group_id||target.id);document.getElementById('emCurrentGroup').textContent='Current group: #'+fileEditorGroup;
        document.getElementById('emGroupId').value='';fileGroupChanged();fileGroupStatus('Moved to group #'+fileEditorGroup+'. Other edits still need to be saved.',false);refreshGridAfterEdit();
    }catch(e){
        fileGroupChanged();fileGroupReady=false;refreshGridAfterEdit();
        try{
            var state=await fetch('/api/file/editor?file_id='+encodeURIComponent(activeFid)+'&collection='+encodeURIComponent(activeCol),{cache:'no-store'});
            var current=await state.json();if(!state.ok)throw new Error('Lookup failed');
            fileEditorGroup=String(current.group_id||'');document.getElementById('emCurrentGroup').textContent=fileEditorGroup?'Current group: #'+fileEditorGroup:'Current group: None';fileGroupReady=true;
            fileGroupStatus((e.message||'Move failed.')+' Check the latest group before retrying.',true);
        }catch(syncError){fileGroupStatus((e.message||'Move failed.')+' Could not refresh the file’s group; close and reopen this editor before trying another move.',true);}
    }
    finally{fileSaveInProgress=false;document.getElementById('emSaveBtn').disabled=false;document.getElementById('emGroupCheck').disabled=!fileGroupReady;document.getElementById('emGroupId').disabled=false;document.getElementById('emGroupConfirm').disabled=false;}
}

function createThumbCropper(img){
    var lib=window.Cropper;
    if(!lib||typeof lib.Cropper!=='function'||!lib.DEFAULT_TEMPLATE)return null;
    var template=lib.DEFAULT_TEMPLATE.replace('initial-coverage="0.5" movable resizable',
        'aspect-ratio="1.7777777777777777" movable resizable keyboard');
    var cropper=new lib.Cropper(img,{template:template});
    var selection=cropper.getCropperSelection(),image=cropper.getCropperImage(),canvas=cropper.getCropperCanvas();
    if(!selection||!image||!canvas){cropper.destroy();throw new Error('Could not initialize crop tool.');}
    function contains(rect,sel){return sel.x>=rect.x-1&&sel.y>=rect.y-1&&sel.x+sel.width<=rect.x+rect.width+1&&sel.y+sel.height<=rect.y+rect.height+1;}


    cropper.thumbReady=image.$ready().then(function(){return new Promise(function(resolve){requestAnimationFrame(resolve);});}).then(function(){
        if(!canvas.isConnected)return;
        var ir=image.getBoundingClientRect(),cr=canvas.getBoundingClientRect();
        var width=Math.min(ir.width,ir.height*16/9,cr.width,cr.height*16/9)*0.8,height=width*9/16;
        if(width<1||height<1)throw new Error('The image is not ready to crop. Please try again.');
        selection.$change(ir.left-cr.left+(ir.width-width)/2,ir.top-cr.top+(ir.height-height)/2,width,height);
        selection.addEventListener('change',function(e){
            var r=image.getBoundingClientRect(),c=canvas.getBoundingClientRect();
            if(!contains({x:r.left-c.left,y:r.top-c.top,width:r.width,height:r.height},e.detail))e.preventDefault();
        });
        image.addEventListener('change',function(e){
            if(selection.width&&selection.height&&!contains(e.detail,selection))e.preventDefault();
        });
    });

    cropper.thumbReady.catch(function(){});
    return cropper;
}
async function exportThumbCrop(cropper){
    var selection=cropper.getCropperSelection(),image=cropper.getCropperImage();
    if(!selection||!image)throw new Error('The image is not ready to crop. Please try again.');
    await cropper.thumbReady;
    if(!selection.width||!selection.height)throw new Error('The image is not ready to crop. Please try again.');
    var canvas=await selection.$toCanvas({width:1280,height:720});
    if(!canvas)throw new Error('Could not prepare the thumbnail.');


    var output=document.createElement('canvas');output.width=1280;output.height=720;
    output.getContext('2d').drawImage(canvas,0,0,1280,720);
    var blob=await new Promise(function(resolve){output.toBlob(resolve,'image/jpeg',0.9);});
    if(!blob)throw new Error('Could not prepare the thumbnail.');
    return blob;
}
function handleLocalPreview(input){
    if(!input.files||!input.files[0])return;
    var selected=input.files[0],reader=new FileReader();fileImageReading=true;
    document.getElementById('emImageHelp').textContent='Selected: '+selected.name;
    reader.onload=function(e){
        if(!input.files||input.files[0]!==selected||!document.getElementById('editCombinedModal').classList.contains('open'))return;
        fileImageReading=false;
        if(cropperInstance){cropperInstance.destroy();cropperInstance=null;}
        var img=document.createElement('img');img.id='cropImage';img.alt='Selected thumbnail';img.style.maxWidth='100%';img.src=e.target.result;
        if(window.Cropper&&typeof window.Cropper.Cropper==='function'){
            document.getElementById('emPreviewBox').style.display='none';
            var cropWrap=document.getElementById('cropContainer');cropWrap.style.display='block';cropWrap.replaceChildren(img);
            cropperInstance=createThumbCropper(img);
        }else{
            var box=document.getElementById('emPreviewBox');box.style.display='flex';box.replaceChildren(img);
            showToast('Crop tool unavailable; the original image will be uploaded.');
        }
    };
    reader.onerror=function(){if(input.files&&input.files[0]===selected){fileImageReading=false;input.value='';showToast('Could not read the selected image.','error');}};
    reader.readAsDataURL(selected);
}

async function saveAllChanges(){
    if(fileSaveInProgress||!fileEditorLoaded)return;
    if(fileImageReading){showToast('Please wait for the image to load.','error');return;}
    var fid=activeFid,col=activeCol,newName=document.getElementById('emName').value.trim();
    var caption=document.getElementById('emAddCaption').value.trim(),moveCol=document.getElementById('emMoveCol').value;
    if(!newName){showToast('File name cannot be empty!','error');return;}
    var btn=document.getElementById('emSaveBtn'),fileInput=document.getElementById('emFile');
    var thumbUpdated=false,writeAttempted=false,finished=false,moved=false;
    async function saveMetadata(){
        var payload={file_id:fid,collection:col,new_name:newName,add_caption:caption,target_collection:moveCol,quality_override:document.getElementById('emQuality').value.trim()};
        writeAttempted=true;
        var r=await fetch('/api/edit_name',{method:'POST',body:JSON.stringify(payload),headers:{'Content-Type':'application/json'}});
        var res=await r.json().catch(function(){return {};});
        if(!r.ok||!res.success)throw new Error(res.error||'Metadata update failed.');
    }
    fileSaveInProgress=true;btn.disabled=true;btn.textContent='Saving…';
    try{
        // A move collision must be rejected before an optional thumbnail upload
        // can update other copies. After a successful move, retries use its new source.
        if(moveCol!==col){
            await saveMetadata();
            const previous=col;
            moved=true;col=moveCol;activeCol=moveCol;
            if(typeof reconcileMovedFiles==='function')reconcileMovedFiles([fid],null,previous);
        }
        if(fileInput.files&&fileInput.files[0]){
            var blob=fileInput.files[0];
            if(cropperInstance){
                blob=await exportThumbCrop(cropperInstance);
            }
            var fd=new FormData();fd.append('file_id',fid);fd.append('collection',col);fd.append('image',blob,'poster.jpg');
            writeAttempted=true;
            var upRes=await fetch('/api/upload_thumb',{method:'POST',body:fd});
            var upData=await upRes.json().catch(function(){return {};});
            if(upData.success||upData.partial){
                thumbUpdated=true;
                if(cropperInstance){cropperInstance.destroy();cropperInstance=null;}
                fileInput.value='';document.getElementById('emImageHelp').textContent='Optional · Choose a new image and adjust its crop.';document.getElementById('cropContainer').style.display='none';setFileEditPreview(fid,col);
            }
            if(!upRes.ok||!upData.success)throw new Error(upData.error||'Thumbnail upload failed.');
        }
        if(!moved)await saveMetadata();
        finished=true;fileSaveInProgress=false;closeCombinedModal();
        showToast('✨ File updated successfully!');
    }catch(e){
        showToast((moved?'File moved, but thumbnail update failed: ':thumbUpdated?'Thumbnail saved, but other changes failed: ':'')+(e.message||'Network error. Please retry.'),'error');
    }finally{
        fileSaveInProgress=false;btn.disabled=false;btn.textContent='Save Changes';


        if(writeAttempted||finished)refreshGridAfterEdit();
    }
}

var libraryChangeKey='yourx:library-change';
function readLibraryChange(){
    try{return localStorage.getItem(libraryChangeKey);}catch(_){return null;}
}
var seenLibraryChange=readLibraryChange();
function checkLibraryChange(){
    if(document.hidden||typeof doSearch!=='function'||!document.getElementById('results'))return;
    var current=readLibraryChange();
    if(!current||current===seenLibraryChange)return;
    seenLibraryChange=current;
    reloadEditedGrid();
}
window.addEventListener('storage',function(e){if(e.key===libraryChangeKey)checkLibraryChange();});
window.addEventListener('pageshow',checkLibraryChange);
document.addEventListener('visibilitychange',checkLibraryChange);
function refreshGridAfterEdit() {
    try{
        seenLibraryChange=Date.now()+'-'+Math.random();
        localStorage.setItem(libraryChangeKey,seenLibraryChange);
    }catch(_){}
    return reloadEditedGrid();
}
function reloadEditedGrid() {
    if(activeGroupPreview)closeGroupPreview(false);
    if(typeof window.recycleRefreshAfterEdit==='function')return window.recycleRefreshAfterEdit();
    if(typeof doSearch==='function')return doSearch(curOff,true,true);

    window.location.reload();
}
