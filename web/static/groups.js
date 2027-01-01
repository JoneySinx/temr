var isAdminView=false;
var openGroups={};

function dashboardFileAction(button, action){
    var card=button.closest('.file-card'), f=card&&FILE_DATA[card.dataset.fid];
    if(!f)return;
    if(action==='edit')editFile(f.file_id,f.raw_collection,encodeURIComponent(f.name||'').replace(/'/g,'%27'),encodeURIComponent(f.caption||'').replace(/'/g,'%27'));
    else if(action==='delete')deleteFile(f.file_id,f.raw_collection);
    else if(action==='merge')mergeFile(f.file_id);
    else if(action==='group')quickGroup(f.file_id);
    else if(action==='remove'&&f.gid)removeFromGroup(f.gid,f.file_id);
}
function cardHtml(f,nested,readOnly){
    if(readOnly){
        var preview=Object.assign({},f,{gid:'',group_num:''});
        return renderMediaFile(preview,pMode,{nested:true,play:"sgWatch(this.closest('.file-card').dataset.fid)"});
    }
    FILE_DATA[f.file_id]=f;
    var actions='', actionRows=null;
    if(isAdminView){
        var bEdit=`<button class="btn-edit" onclick="event.stopPropagation();dashboardFileAction(this,'edit')">&#9999; Edit</button>`;
        var bMerge=`<button class="btn-edit action-merge" onclick="event.stopPropagation();dashboardFileAction(this,'merge')">&#128256; Merge</button>`;
        var bDel=`<button class="btn-del" onclick="event.stopPropagation();dashboardFileAction(this,'delete')">&#128465; Delete</button>`;
        var bGroup=pMode==='none'?`<button class="btn-edit action-group" onclick="event.stopPropagation();dashboardFileAction(this,'group')">&#128279; Group</button>`:'';
        var bRemove=f.gid?`<button class="btn-edit action-remove" onclick="event.stopPropagation();dashboardFileAction(this,'remove')">&#10006; Remove</button>`:'';
        if(pMode!=='none' && (f.gid||f.group_num)){
            var topRow=bEdit+bDel+bMerge;
            actionRows=nested?[topRow,bRemove]:[topRow+bRemove,''];
        }else if(f.gid||f.group_num)actions=bEdit+bDel+bGroup+bRemove+'<!--row-->__SG__'+bMerge;
        else actions=bEdit+bMerge+bDel+bGroup;
    }
    return renderMediaFile(f,pMode,{nested:nested,selected:!!SEL[f.file_id],admin:isAdminView,actions:actions,actionRows:actionRows,play:"playDashboardFile(this.closest('.file-card').dataset.fid,this.closest('.file-card'))"});
}

var GROUP_DATA={},FILE_DATA={},SEL={},selMode=false;
function playDashboardFile(fid,card){if(selMode){if(card)toggleSel(card);return;}var f=FILE_DATA[fid];if(f)openInlinePlayer(f.file_id,f.name);}

function unesc(x){var t=document.createElement('textarea');t.innerHTML=String(x||'');return t.value;}
function groupIdChip(id,pending){
    if(!id&&!pending)return '';
    return '<span class="media-chip group-id-chip'+(!id?' pending':'')+'" title="'+(id?'Saved group ID':'Group could not be saved')+'">'+(id?'GROUP #'+mediaEscape(id):'ID PENDING')+'</span>';
}
function qlabel(f){
    if(f.ql)return f.ql;
    var value=String(f.res||'');
    var m=value.match(/^(\d{3,5})\s*[x×]\s*(\d{3,5})(?=$|\s|·)/i);
    if(!m)return value||'?';
    var w=+m[1],h=+m[2],edge=Math.max(Math.min(w,h),Math.floor(Math.max(w,h)*9/16));
    var L=[[4000,'8K'],[2000,'2160p'],[1300,'1440p'],[1000,'1080p'],[650,'720p'],[450,'480p'],[330,'360p'],[220,'240p']];
    for(var i=0;i<L.length;i++){if(edge>=L[i][0])return L[i][1]+value.slice(m[0].length);}
    return edge+'p'+value.slice(m[0].length);
}


function subgroupRows(group){
    if(group.subgroup)return [];
    var series=group.group_type==='series',rows=new Map();
    group.variants.forEach(function(v){
        var key=series?(v.episode_detected_label||('file:'+v.file_id)):(v.ql||v.res&&qlabel(v)||'Unknown');
        if(!rows.has(key)){
            var label=series?(v.episode_label||('File '+(rows.size+1))):key;
            rows.set(key,{key:key,label:label,items:[]});
        }
        var row=rows.get(key);
        if(series&&v.episode_custom_label&&!row.custom){row.label=v.episode_custom_label;row.custom=true;}
        row.items.push(v);
    });
    return Array.from(rows.values());
}
// Subgroups share the parent's files and never get a separate saved group ID.
function subgroupHtml(parent,row,name){
    var episode=parent.group_type==='series',items=row.items,key=row.key;
    if(items.length===1)return cardHtml(items[0],true,!!parent.read_only_group);
    if(episode)items.sort(function(a,b){return (b.quality_height||0)-(a.quality_height||0);});
    var counts=new Map();
    if(!episode)counts.set(key,items.length);
    else items.forEach(function(v){
        var label=qlabel(v);
        counts.set(label,(counts.get(label)||0)+1);
    });
    var meta=episode&&parent.episode_meta&&parent.episode_meta[key]||{};
    var member=meta.thumb_fid&&items.find(function(v){return v.file_id===meta.thumb_fid;});
    var cover=member||items.find(function(v){return v.tg_thumb;});
    var thumb=meta.custom_thumb?'/api/group/thumb?gid='+encodeURIComponent(parent.gid)+'&episode='+encodeURIComponent(key)+'&v='+encodeURIComponent(meta.revision):cover&&cover.tg_thumb;
    var defaultTitle=(episode?name+' '+key:key+' '+name).trim();
    var codeOnly=/^(?:S[0-9]{1,2})?E?[0-9]{1,3}$/i.test(row.label);
    var title=row.custom&&(!codeOnly||mediaEpisodeCode(row.label)!==key)?row.label:defaultTitle;
    return groupHtml({
        key:parent.key+(episode?'-ep-':'-quality-')+encodeURIComponent(key),
        subgroup:episode?'episode':'quality',parentId:parent.gid,episodeKey:episode?key:null,
        group_type:'quality',title:mediaEscape(title),count:items.length,
        manual:!!parent.gid,gid:parent.gid,num:parent.num,defaultTitle:defaultTitle,
        custom_thumb:meta.custom_thumb,thumb_fid:member&&member.file_id,actors:meta.actors,caption:meta.caption,
        tg_thumb:thumb||'',duration:items[0].duration||parent.duration,
        chips:Array.from(counts,function(pair){return {label:pair[0],count:pair[1]};}),
        variants:items,read_only_group:parent.read_only_group
    });
}
function groupContents(g,rows){
    if(rows&&rows.some(function(row){return row.items.length>1;})){
        var name=unesc(g.title);
        return rows.map(function(row){return subgroupHtml(g,row,name);}).join('');
    }
    return g.variants.map(function(v){return cardHtml(v,true,!!g.read_only_group);}).join('');
}
// Keep only this page. The search response includes thumbnail URLs even in text view.
function resetMediaPage(grid){
    if(typeof closeGroupPreview==='function')closeGroupPreview(false);
    if(typeof stopLibraryAnimation==='function')stopLibraryAnimation(grid);
    grid._modeRows=null;
    FILE_DATA=Object.create(null);
    GROUP_DATA=Object.create(null);
}
function paintMediaRows(grid,rows,switching=false){
    grid._modeRows=rows;
    grid.className='res-grid mode-'+pMode+(selMode?' sel-mode':'');
    grid.innerHTML=rows.map(f=>f.group?groupHtml(f):cardHtml(f,false)).join('');
    renderSelBar();
    animateLibrary(grid,null,switching);
}
// Apply only confirmed moves. The fresh search reconciles counts and fills page gaps.
function reconcileMovedFiles(ids,destination,sourceCollection){
    const grid=document.getElementById('results')||document.getElementById('actor_video_results');
    if(!grid?._modeRows)return;
    if(sourceCollection){
        const filter=mediaFilters.source;
        if(filter!==sourceCollection)return; // All still contains the file.
    }
    const moved=new Set(ids);
    const retained=[];
    for(const row of grid._modeRows){
        if(row.group){
            if(String(row.gid)!==String(destination)||sourceCollection){
                const left=row.variants.filter(v=>!moved.has(v.file_id));
                if(left.length!==row.variants.length){
                    if(!left.length)continue;
                    row.variants=left;
                    row.count=left.length;
                }
            }
        }else if(moved.has(row.file_id))continue;
        retained.push(row);
    }
    grid._modeRows=retained;
    for(const card of grid.querySelectorAll('.file-card[data-fid]')){
        if(!moved.has(card.dataset.fid))continue;
        const parent=card.closest('.grp-card');
        if(parent&&!sourceCollection&&String(GROUP_DATA[parent.dataset.gk]?.gid)===String(destination))continue;
        card.remove();
    }
    for(const card of grid.querySelectorAll('.grp-card[data-gk]')){
        const group=GROUP_DATA[card.dataset.gk];
        if(group&&group.variants.every(v=>moved.has(v.file_id)) &&
           (sourceCollection||String(group.gid)!==String(destination)))card.remove();
    }
}
function repaintMediaRows(id){
    const grid=document.getElementById(id);
    if(!grid?._modeRows||!grid.querySelector(':scope > .file-card,:scope > .grp-card'))return;
    if(typeof closeGroupPreview==='function')closeGroupPreview(false);
    paintMediaRows(grid,grid._modeRows,true);
}
function groupHtml(g){
    GROUP_DATA[g.key]=g;
    if(!g.subgroup&&!g.read_only_group)g.variants.forEach(function(v){FILE_DATA[v.file_id]=v;});
    var nested=!!g.subgroup;
    var canManage=isAdminView&&!g.read_only_group&&!nested;
    var open=openGroups[g.key]?' open':'';
    var series=g.group_type==='series',chips='';
    // Only series need episode labels on the collapsed cover.
    var rows=series||open?subgroupRows(g):null;
    if(series){
        rows.slice(0,3).forEach(function(row){
            chips+=mediaChip('episode-chip',row.label);
        });
        if(rows.length>3)chips+=mediaChip('more-chip','+'+(rows.length-3)+' more');
    }else{
        (g.chips||[]).forEach(function(c){
            chips+=mediaChip('grp-chip',c.label,c.count);
        });
    }
    var episodeCount=g.episode_count==null?g.count:g.episode_count;
    var details=nested?'':groupIdChip(g.num||g.gid,true);
    if(series)details+=mediaChip('grp-badge',episodeCount+(episodeCount===1?' EPISODE':' EPISODES'));
    details+=mediaChip('grp-badge grp-file-count',g.count+(g.count===1?' FILE':' FILES'));
    if(!series)details+=mediaChip('dur-chip',g.duration);
    var text=pMode==='none',badges=mediaChipRows(details,chips,'master',text);
    var rename=isAdminView&&g.parentId&&g.episodeKey&&!g.read_only_group?
        '<button class="episode-edit" type="button" aria-label="Edit episode group" onclick="event.stopPropagation();editGroup(this.closest(&quot;.episode-row&quot;).dataset.gk)">✎ Edit Group</button>':'';
    var adm='';
    if(canManage){
        adm='<button class="btn-edit" onclick="event.stopPropagation();editGroup(\''+g.key+'\')">&#9999; '+(g.manual?'Edit Group':'Save / Edit')+'</button>'+
            '<button class="btn-edit action-merge" onclick="event.stopPropagation();mergeGroup(\''+g.key+'\')">&#128256; Merge</button>'+
            (g.manual?'<button class="btn-del" onclick="event.stopPropagation();ungroup(\''+g.gid+'\')">&#128465; Ungroup</button>':'');
    }
    var poster='';
    if(pMode!=='none'){
        poster='<div class="poster-box">'+
            (g.tg_thumb?'<img src="'+mediaEscape(g.tg_thumb)+'" class="fc-poster" onerror="this.style.display=\'none\'" loading="lazy" decoding="async">':'')+
            badges+
            '<button type="button" class="group-poster-trigger" aria-label="'+(canManage?'Show group editing options':'Open group')+'" aria-expanded="'+(!canManage&&open?'true':'false')+'" onclick="grpPoster(this,event)"></button>'+
            (canManage?'<div class="poster-admin">'+adm+'</div>':'')+
        '</div>';
    }
    var textTrigger=canManage&&text?' role="button" tabindex="0" aria-label="Show group editing options" aria-expanded="false" onkeydown="textGroupKey(this.closest(\'.grp-card\'),event)"':'';
    var textInfo=text?'<div class="grp-textinfo"'+textTrigger+'>'+badges+'</div>'+
        (canManage?'<div class="grp-textadmin">'+adm+'</div>':''):'';
    var inner=open?groupContents(g,rows):'';
    var textCard=canManage&&text;
    var textCardClick=textCard?' onclick="textGroupClick(this,event)"':'';
    var headControl=textCard?' data-text-trigger role="button" tabindex="0" aria-label="Show group editing options" aria-expanded="false" onkeydown="textGroupKey(this.closest(\'.grp-card\'),event)"':' role="button" tabindex="0" aria-label="Collapse group" onclick="toggleGroup(this.parentNode)" onkeydown="if(event.target===this &amp;&amp; (event.key===\'Enter\' || event.key===\' \')){event.preventDefault();toggleGroup(this.parentNode)}"';
    return '<div class="grp-card'+(nested?' subgroup-row '+g.subgroup+'-row':'')+open+'" data-gk="'+g.key+'"'+textCardClick+'>'+
        '<div class="grp-master">'+poster+
            '<div class="grp-body"><button type="button" class="grp-title grp-title-button" aria-expanded="'+(open?'true':'false')+'" aria-controls="gv-'+mediaEscape(g.key)+'" onclick="event.stopPropagation();toggleGroup(this.closest(\'.grp-card\'))">'+g.title+'</button>'+textInfo+'</div>'+
        '</div>'+
        '<div class="grp-openhead"'+headControl+'>'+details+'<button type="button" class="grp-title grp-open-title" onclick="event.stopPropagation();toggleGroup(this.closest(\'.grp-card\'))"><span class="title-spectrum">'+g.title+'</span></button>'+rename+(canManage?'<span class="grp-oadmin">'+adm+'</span>':'')+'<span class="grp-arrow">&#9662;</span></div>'+
        (g.read_only_group&&!nested?'<div class="sg-preview-note">'+(g.truncated?'Only part of this group is shown. ':'')+'File preview only. To edit or merge, open the saved group in search.</div>':'')+
        '<div class="grp-variants" id="gv-'+mediaEscape(g.key)+'">'+inner+'</div>'+
    '</div>';
}

function grpPoster(el,e){
    var card=el.closest('.grp-card');
    e.stopPropagation();
    if(!isAdminView||card.matches('.subgroup-row')||(GROUP_DATA[card.dataset.gk]||{}).read_only_group){toggleGroup(card);return;}
    var was=card.classList.contains('grp-active');
    document.querySelectorAll('.grp-card.grp-active').forEach(function(c){setGroupMenu(c,false);});
    document.querySelectorAll('.file-card.admin-active').forEach(function(c){setFileMenu(c,false);});
    if(!was)setGroupMenu(card,true);
}
function textGroupClick(card,e){
    if(e.target.closest('.subgroup-row,.file-card,.grp-title-button,.grp-open-title,.grp-textadmin,.grp-oadmin'))return;
    grpPoster(card,e);
}
function textGroupKey(card,e){
    if(e.target!==e.currentTarget||!(e.key==='Enter'||e.key===' '))return;
    e.preventDefault();grpPoster(card,e);
}
document.addEventListener('click',function(){
    document.querySelectorAll('.grp-card.grp-active').forEach(function(c){setGroupMenu(c,false);});
});
function groupMotion(el,opening){
    var panel=el.querySelector(':scope > .grp-variants');
    if(!panel||!panel.animate||window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)return false;
    if(el._groupMotion)el._groupMotion.cancel();
    // Avoid measuring and relaying out the entire grid on each animation frame.
    var folded={opacity:0,transform:'translateY(-8px)'};
    var expanded={opacity:1,transform:'none'};
    var frames=opening?[folded,expanded]:[expanded,folded];
    var motion=el._groupMotion=panel.animate(frames,{
        duration:opening?220:140,easing:opening?'cubic-bezier(.2,.75,.25,1)':'cubic-bezier(.4,0,.7,1)'
    });
    motion.onfinish=function(){
        if(el._groupMotion!==motion)return;
        el._groupMotion=null;
        if(!opening){
            setGroupExpanded(el);
            if(!el.isConnected)return;
            el.querySelector(':scope > .grp-master').animate([
                {opacity:.45,transform:'scale(.94)'},{opacity:1,transform:'scale(1.018)',offset:.64},{transform:'none'}
            ],{duration:280,easing:'ease-out'});
        }
    };
    return true;
}
function toggleGroup(el){
    if(el._groupMotion&&el.classList.contains('closing')){
        el._groupMotion.cancel();el._groupMotion=null;
        el.classList.remove('closing');
        groupMotion(el,true);return;
    }
    if(el.classList.contains('open')&&groupMotion(el,false)){
        el.classList.add('closing');return;
    }
    setGroupExpanded(el);
    if(el.isConnected&&el.classList.contains('open'))groupMotion(el,true);
}
function setGroupExpanded(el){
    el.classList.remove('closing');
    var preview=el.parentElement;
    if(preview&&preview.classList.contains('sg-inline')&&preview._closePreview){
        preview._closePreview();return;
    }
    var k=el.getAttribute('data-gk'),title=el.querySelector('.grp-title-button'),head=el.querySelector('.grp-openhead');
    var openTitle=el.querySelector('.grp-open-title');
    var focusWasTitle=document.activeElement===title,focusWasHead=document.activeElement===head||document.activeElement===openTitle;
    var group=GROUP_DATA[k];
    var manages=isAdminView&&group&&!group.subgroup&&!group.read_only_group;
    if(manages)setGroupMenu(el,false);
    el.querySelectorAll('.file-card.admin-active').forEach(function(c){setFileMenu(c,false);});
    var isOpen=el.classList.toggle('open');
    if(title)title.setAttribute('aria-expanded',isOpen?'true':'false');
    if(isOpen&&group){
        var box=el.querySelector('.grp-variants');
        if(!box.childElementCount)box.innerHTML=groupContents(group,subgroupRows(group));
        animateLibrary(box);
    }
    if(!manages){var poster=el.querySelector('.group-poster-trigger');if(poster)poster.setAttribute('aria-expanded',isOpen?'true':'false');}
    if(isOpen){openGroups[k]=1;if(focusWasTitle&&head)(head.hasAttribute('data-text-trigger')?openTitle:head).focus();}
    else{delete openGroups[k];if(focusWasHead&&title)title.focus();}
}


function grpPost(path, body) {
    return apiJSON(path, {method: 'POST', body: JSON.stringify(body), headers: {'Content-Type': 'application/json'}});
}
function selCount(){return Object.keys(SEL).length;}
var scanTimer=null,scanPollBusy=false;
async function scanAllGroups(e){
    if(e)e.stopPropagation();
    if(!await appConfirm('Start scan', 'Scan the entire library and save matching groups? This may take several minutes.'))return;
    try{
        var r=await fetch('/api/group/scan_all',{method:'POST'}),d=await r.json();
        if(d.error)throw new Error(d.error);
        showToast(d.started?'Scan started…':'A scan is already running.');
        clearInterval(scanTimer);
        scanTimer=setInterval(async function(){
            if(scanPollBusy||document.hidden)return;
            scanPollBusy=true;
            try{
                var s=await (await fetch('/api/group/scan_status')).json();
                if(s.running){showToast(s.phase+(s.total?' ('+s.scanned+' / '+s.total+' files)':'…'));}
                else{
                    clearInterval(scanTimer);
                    if(s.error){showToast('Scan error: '+s.error,'error');}
                    else{showToast('Scan complete: '+s.created+' new groups, '+s.added+' files added');refreshGridAfterEdit();}
                }
            }catch(x){}finally{scanPollBusy=false;}
        },3000);
    }catch(err){showToast(err.message,'error');}
}
function renderSelBar(){
    var bar=document.getElementById('selBar'),fab=document.getElementById('selFab');
    if(!isAdminView){if(bar)bar.remove();if(fab)fab.remove();return;}
    if(typeof hideSelFab!=='undefined'&&hideSelFab){if(fab)fab.remove();}
    else{
        var actions=document.querySelector('.topbar-right');
        if(!fab && actions){
            fab=document.createElement('button');
            fab.type='button';fab.id='selFab';fab.className='theme-btn sel-fab';
            fab.onclick=function(){toggleSelMode();};
            fab.title='Group Mode';fab.setAttribute('aria-label','Group Mode');
            fab.innerHTML='<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="4"/><path d="m7 12 3 3 7-7"/></svg><span>Group Mode</span>';
            actions.prepend(fab);
        }
        if(fab)fab.style.display=selMode?'none':'inline-flex';
    }
    if(!selMode){if(bar)bar.remove();return;}
    if(!bar){
        bar=document.createElement('div');bar.id='selBar';bar.className='sel-bar';
        bar.innerHTML='<span aria-live="polite"></span>'+
            '<button onclick="openSelectedGroup()">&#128279; Group</button>'+
            '<button class="sel-scan" type="button" aria-label="Scan all and build groups" title="Scan all and build groups" onclick="scanAllGroups(event)">&#9881; Scan</button>'+
            '<button class="alt" onclick="toggleSelMode()">Cancel</button>';
        document.body.appendChild(bar);
    }
    updateSelectedCount(bar);
}
function updateSelectedCount(bar){
    if(!bar)return;
    var n=selCount();
    bar.firstElementChild.textContent=n+' selected';
    bar.querySelector('button').disabled=!n;
}
function toggleSelMode(on){
    selMode=(typeof on==='boolean')?on:!selMode;
    var rd=document.getElementById('results')||document.getElementById('actor_video_results');
    if(rd)rd.classList.toggle('sel-mode',selMode);
    if(!selMode){SEL={};document.querySelectorAll('.file-card.sel').forEach(function(c){c.classList.remove('sel');});}
    renderSelBar();
}
function toggleSel(card){
    var fid=card.getAttribute('data-fid');if(!fid)return;
    if(SEL[fid]){delete SEL[fid];card.classList.remove('sel');}
    else{SEL[fid]=FILE_DATA[fid]||{file_id:fid};card.classList.add('sel');}
    updateSelectedCount(document.getElementById('selBar'));
}
function quickGroup(fid){
    toggleSelMode(true);
    var c=document.querySelector('.file-card[data-fid="'+CSS.escape(fid)+'"]');
    if(c&&!SEL[fid])toggleSel(c);
}
document.addEventListener('click',function(e){
    if(!selMode)return;
    var c=e.target.closest&&e.target.closest('.file-card[data-fid]');
    if(!c)return;
    e.preventDefault();e.stopPropagation();
    if(c.closest('.sg-inline'))return;
    toggleSel(c);
},true);

function openSelectedGroup(){
    var m=Object.keys(SEL).map(function(k){return FILE_DATA[k]||SEL[k];});
    if(!m.length)return;
    var nm=String(m[0].name||'').replace(/[.](mp4|mkv|avi|mov|webm|m4v|ts)$/i,'').replace(/(^|[^A-Za-z0-9])(240|360|480|540|576|720|1080|1440|2160)[pP]([^A-Za-z0-9]|$)/g,' ').replace(/ +/g,' ').trim();
    openGroupModal({mode:'create',name:nm,files:m});
}
