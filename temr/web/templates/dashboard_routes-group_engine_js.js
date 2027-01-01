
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
function esc(x){return String(x==null?'':x).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');}
function unesc(x){var t=document.createElement('textarea');t.innerHTML=String(x||'');return t.value;}
function groupIdChip(id,pending){
    if(!id&&!pending)return '';
    return '<span class="media-chip group-id-chip'+(!id?' pending':'')+'" title="'+(id?'Saved group ID':'Group could not be saved')+'">'+(id?'GROUP #'+esc(id):'ID PENDING')+'</span>';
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
        group_type:'quality',title:esc(title),count:items.length,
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
        const filter=grid.id==='results'?curCol:actCol;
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
            (g.tg_thumb?'<img src="'+esc(g.tg_thumb)+'" class="fc-poster" onerror="this.style.display=\'none\'" loading="lazy" decoding="async">':'')+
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
            '<div class="grp-body"><button type="button" class="grp-title grp-title-button" aria-expanded="'+(open?'true':'false')+'" aria-controls="gv-'+esc(g.key)+'" onclick="event.stopPropagation();toggleGroup(this.closest(\'.grp-card\'))">'+g.title+'</button>'+textInfo+'</div>'+
        '</div>'+
        '<div class="grp-openhead"'+headControl+'>'+details+'<button type="button" class="grp-title grp-open-title" onclick="event.stopPropagation();toggleGroup(this.closest(\'.grp-card\'))"><span class="title-spectrum">'+g.title+'</span></button>'+rename+(canManage?'<span class="grp-oadmin">'+adm+'</span>':'')+'<span class="grp-arrow">&#9662;</span></div>'+
        (g.read_only_group&&!nested?'<div class="sg-preview-note">'+(g.truncated?'Only part of this group is shown. ':'')+'File preview only. To edit or merge, open the saved group in search.</div>':'')+
        '<div class="grp-variants" id="gv-'+esc(g.key)+'">'+inner+'</div>'+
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


async function grpPost(url,body){
    var r=await fetch(url,{method:'POST',body:JSON.stringify(body),headers:{'Content-Type':'application/json'}});
    var d={};try{d=await r.json();}catch(e){}
    if(!r.ok||d.error){var err=new Error(d.error||('HTTP '+r.status));err.status=r.status;err.code=d.code||'';throw err;}
    return d;
}
function selCount(){return Object.keys(SEL).length;}
var scanTimer=null,scanPollBusy=false;
async function scanAllGroups(e){
    if(e)e.stopPropagation();
    if(typeof closeCdds==='function')closeCdds();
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
function gmChipsHtml(){
    return GM.actors.map(function(a,i){
        return '<span class="gm-chip">'+esc(a)+'<button type="button" aria-label="Remove actor" onclick="gmActorRemove('+i+')">&times;</button></span>';
    }).join('');
}
function gmActorRender(){var box=document.getElementById('gmActorChips');if(box)box.innerHTML=gmChipsHtml();}
function gmActorAdd(name){
    name=(name||'').trim();if(!name)return;
    var low=name.toLowerCase();
    if(GM.actors.some(function(a){return a.toLowerCase()===low;}))return;
    GM.actors.push(name);gmActorRender();
    var i=document.getElementById('gmActorInput');if(i){i.value='';i.focus();}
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
            return '<button type="button" class="gm-suggest-item" data-name="'+esc(it.name)+'" onclick="gmActorPick(this)">'+esc(it.name)+'</button>';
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
        '<div class="merge-source"><small>'+sourceLabel+'</small><strong>'+esc(source.name||'Untitled')+'</strong><div>'+esc(sourceMeta)+'</div></div>'+
        '<div class="merge-warning">'+esc(warning)+'</div><label class="gm-label" for="mergeId" style="display:block">DESTINATION GROUP ID</label>'+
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
    if(typeof f.tg_thumb==='string'&&f.tg_thumb.startsWith('/api/thumb?'))return esc(f.tg_thumb);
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
        '<div class="gm-heading"><span class="gm-symbol"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/></svg></span><div><div class="gm-title">'+(GM.episodeKey?'Edit episode · '+esc(GM.episodeKey):edit?'Edit group #'+esc(GM.num):'Create a group')+'</div>'+
        '<div class="gm-sub"><span id="gmFileCount" aria-live="polite"></span> · '+(GM.episodeKey?'Changes apply to this episode only.':'Details and artwork')+'</div></div>'+
        '<button class="gm-close" aria-label="Close group editor" onclick="closeGroupModal()">&times;</button></div>';
    h+='<div class="gm-body"><div class="gm-label">Group name</div><input class="gm-input" id="gmName" value="'+esc(o.name||'')+'" placeholder="e.g. The Last Story">';
    h+='<div class="gm-label">Actors</div>'+
       '<div class="gm-chips" id="gmActorChips">'+gmChipsHtml()+'</div>'+
       '<div class="gm-actor-wrap"><input class="gm-input" id="gmActorInput" autocomplete="off" placeholder="Type an actor name, Enter to add..." oninput="gmActorSuggestDebounced()" onkeydown="gmActorKey(event)" onblur="setTimeout(gmSuggestHide,180)">'+
       '<div class="gm-suggest" id="gmActorSuggest" hidden></div></div>'+
       '<div class="gm-label">Search tags / caption</div>'+
       '<input class="gm-input" id="gmCaption" value="'+esc(GM.caption||'')+'" placeholder="romantic, 2019, dual audio...">';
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
        h+='<div class="gm-th'+(tm==='member'&&GM.thumbFid===f.file_id?' on':'')+'" data-fid="'+esc(f.file_id)+'" onclick="gmPickThumb(\'member\',this.dataset.fid)">'+
           '<img src="'+gmThumbUrl(f)+'" loading="lazy"><em id="gmThumbLabel'+i+'">'+esc(label)+'</em></div>';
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
        var input=series?'<input class="gm-episode-input" maxlength="80" aria-label="Episode label for file '+(i+1)+'" placeholder="'+esc(f.episode_hint||f.episode_detected_label||'e.g. S01E01 or Episode 1')+'" value="'+esc(f.episode_custom_label||'')+'" oninput="gmSetEpisodeLabel('+i+',this.value)">':'';
        if(!series&&!GM.pick)input='<input class="gm-episode-input gm-quality-input" maxlength="32" aria-label="Quality label for file '+(i+1)+'" placeholder="'+esc(gmDefaultQuality(f))+'" value="'+esc(f.quality_custom_label||'')+'" oninput="gmSetQualityLabel('+i+',this.value)">';
        var arrows=series?'<button type="button" aria-label="Move file up" onclick="gmMoveMember('+i+',-1)"'+(i===0?' disabled':'')+'>&uarr;</button>'+
                          '<button type="button" aria-label="Move file down" onclick="gmMoveMember('+i+',1)"'+(i===GM.files.length-1?' disabled':'')+'>&darr;</button>':'';
        h+='<div class="gm-mem"><b>'+esc(series?String(i+1).padStart(2,'0'):gmDefaultQuality(f))+'</b><div class="gm-mem-main">'+
           '<span class="gm-mem-name" title="'+esc(f.name||'')+'">'+esc(f.name||'Unknown file')+'</span>'+input+'</div>'+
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
                h+='<button type="button" class="gm-pick" data-gid="'+esc(g.id)+'" aria-pressed="false" onclick="gmPickGroup(this)"><span>#'+esc(g.num||g.id)+' '+esc(g.name)+'</span><span>'+esc(g.group_type==='series'?'SERIES':'QUALITY')+' · '+esc(g.count)+' files</span></button>';
            });
            var el=document.getElementById('gmGroupList');if(el)el.innerHTML=h||'<div class="gm-note">No matching groups.</div>';
        }catch(e){
            if(request!==gmSearchRequest||!document.getElementById('grpModal'))return;
            var el=document.getElementById('gmGroupList');if(el)el.innerHTML='';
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
