<script>
(function(){
    var form=document.getElementById('postEditorForm'),cover=document.getElementById('postCoverUrl');
    var coverFile=document.getElementById('postCoverFile'),coverImg=document.getElementById('postCoverPreview'),objectUrl='';
    var shots=document.getElementById('postScreenshotUrls'),shotList=document.getElementById('postScreenshotPreview');
    var search=document.getElementById('videoSearchInput'),results=document.getElementById('videoSearchResults');
    var selected=document.getElementById('selectedVideosContainer'),empty=document.getElementById('postVideoEmpty'),count=document.getElementById('postVideoCount');
    var searchRequest=0,searchTimer=null,nextOffset='',lastQuery='';
    var groupSearch=document.getElementById('postGroupSearch'),groupResults=document.getElementById('postGroupResults');
    var groupFeedback=document.getElementById('postGroupFeedback'),groupRequest=0,groupTimer=null,importing=false;
    function imageUrl(value){
        value=String(value||'').trim();if(value.indexOf('TG_ID:')===0)return '/api/post/photo?id='+encodeURIComponent(value.slice(6));
        if(value[0]==='/'&&value[1]!=='/')return value;
        try{var u=new URL(value);return (u.protocol==='http:'||u.protocol==='https:')?u.href:'';}catch(e){return '';}
    }
    function updateCover(){
        if(objectUrl){URL.revokeObjectURL(objectUrl);objectUrl='';}
        var src=coverFile.files&&coverFile.files[0]?(objectUrl=URL.createObjectURL(coverFile.files[0])):imageUrl(cover.value);
        coverImg.hidden=!src;if(src)coverImg.src=src;else coverImg.removeAttribute('src');
    }
    coverImg.addEventListener('error',function(){this.hidden=true;});cover.addEventListener('input',updateCover);coverFile.addEventListener('change',updateCover);updateCover();
    function renderShots(){
        var values=shots.value.split('\n').map(function(v){return v.trim();}).filter(Boolean);shotList.replaceChildren();
        values.forEach(function(value,index){
            var src=imageUrl(value),box=document.createElement('div');box.className='post-shot';
            if(src){var img=document.createElement('img');img.src=src;img.alt='Screenshot '+(index+1);box.appendChild(img);}
            var b=document.createElement('button');b.type='button';b.className='post-shot-remove';b.textContent='×';b.setAttribute('aria-label','Remove screenshot '+(index+1));
            b.addEventListener('click',function(){values.splice(index,1);shots.value=values.join('\n');renderShots();});box.appendChild(b);shotList.appendChild(box);
        });
    }
    shots.addEventListener('input',renderShots);renderShots();
    function refreshSelected(){
        var items=Array.from(selected.querySelectorAll('.selected-video'));count.textContent=items.length+' selected';empty.hidden=items.length>0;
        items.forEach(function(item,i){item.querySelector('[data-action="up"]').disabled=i===0;item.querySelector('[data-action="down"]').disabled=i===items.length-1;});
    }
    function inputField(label,name,value,placeholder){
        var wrap=document.createElement('label');wrap.className='post-field';wrap.appendChild(document.createTextNode(label));
        var input=document.createElement('input');input.className='post-input';input.type='text';input.name=name;input.placeholder=placeholder;input.required=true;input.value=value||'';wrap.appendChild(input);return wrap;
    }
    function addVideo(fileId,fileName,heading,label,quiet){
        var item=document.createElement('div');item.className='selected-video';
        var title=document.createElement('div');title.className='selected-video-name';title.textContent=fileName||'Selected media';item.appendChild(title);
        var hidden=document.createElement('input');hidden.type='hidden';hidden.name='video_id';hidden.value=fileId;item.appendChild(hidden);
        var fields=document.createElement('div');fields.className='selected-video-fields';fields.appendChild(inputField('Episode / group','video_heading',heading||'','e.g. Episode 1'));fields.appendChild(inputField('Button label','video_name',label||'','e.g. 1080p'));item.appendChild(fields);
        var actions=document.createElement('div');actions.className='post-video-actions';[['up','↑ Up'],['down','↓ Down'],['remove','Remove']].forEach(function(pair){var b=document.createElement('button');b.type='button';b.dataset.action=pair[0];b.textContent=pair[1];if(pair[0]==='remove')b.className='remove';actions.appendChild(b);});item.appendChild(actions);selected.appendChild(item);
        if(!quiet){results.hidden=true;refreshSelected();fields.querySelector('input').focus();}
    }
    selected.addEventListener('click',function(e){
        var button=e.target.closest('button[data-action]');if(!button)return;var item=button.closest('.selected-video');if(!item)return;
        if(button.dataset.action==='remove')item.remove();
        if(button.dataset.action==='up'&&item.previousElementSibling)selected.insertBefore(item,item.previousElementSibling);
        if(button.dataset.action==='down'&&item.nextElementSibling)selected.insertBefore(item.nextElementSibling,item);
        refreshSelected();
    });refreshSelected();
    function groupMessage(text){groupResults.replaceChildren();var msg=document.createElement('div');msg.className='post-hint';msg.style.padding='14px';msg.textContent=text;groupResults.appendChild(msg);groupResults.hidden=false;}
    async function findGroups(){
        var request=++groupRequest,q=groupSearch.value.trim();groupMessage('Loading groups…');
        try{
            var response=await fetch('/api/group/list?q='+encodeURIComponent(q),{cache:'no-store'}),data=await response.json();
            if(request!==groupRequest)return;if(!response.ok||data.error)throw new Error(data.error||'Could not load groups.');
            groupResults.replaceChildren();var groups=data.groups||[];
            if(!groups.length){groupMessage('No saved groups found. Try another name or group number.');return;}
            groups.forEach(function(group){
                var button=document.createElement('button');button.type='button';button.className='post-hit';
                var title=document.createElement('strong');title.textContent=group.name||'Untitled group';
                var meta=document.createElement('small');meta.textContent='#'+(group.num||group.id)+' · '+(group.group_type==='series'?'Series':'Quality')+' · '+group.count+' files · Add group';
                button.append(title,meta);button.addEventListener('click',function(){importGroup(group.id,button);});groupResults.appendChild(button);
            });groupResults.hidden=false;
        }catch(error){if(request===groupRequest)groupMessage(error.message||'Could not load groups.');}
    }
    async function importGroup(id,button){
        if(importing)return;importing=true;button.disabled=true;groupFeedback.textContent='Loading group files…';
        try{
            var response=await fetch('/api/post/group?id='+encodeURIComponent(id),{cache:'no-store'}),data=await response.json();
            if(!response.ok||data.error)throw new Error(data.error||'Could not load group.');
            var existing=new Set(Array.from(selected.querySelectorAll('input[name="video_id"]')).map(function(el){return el.value;})),added=0,skipped=0;
            (data.videos||[]).forEach(function(video){
                if(existing.has(video.file_id)){skipped++;return;}
                addVideo(video.file_id,video.name,video.heading,video.label,true);existing.add(video.file_id);added++;
            });
            if(added){
                var title=form.elements.namedItem('title');if(title&&!title.value.trim())title.value=data.group.name||'';
                if(!cover.value.trim()&&!(coverFile.files&&coverFile.files.length)&&data.group.cover){cover.value=data.group.cover;updateCover();}
            }
            refreshSelected();groupResults.hidden=true;
            groupFeedback.textContent=added+' files added'+(skipped?' · '+skipped+' already selected':'')+(data.missing?' · '+data.missing+' unavailable; not added':'')+'. Review labels before publishing.';
        }catch(error){groupFeedback.textContent=error.message||'Could not load group.';}
        finally{button.disabled=false;importing=false;}
    }
    document.getElementById('postGroupBrowse').addEventListener('click',findGroups);
    groupSearch.addEventListener('input',function(){clearTimeout(groupTimer);++groupRequest;groupTimer=setTimeout(findGroups,350);});
    groupSearch.addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();clearTimeout(groupTimer);findGroups();}});
    function resultMessage(text){results.replaceChildren();var div=document.createElement('div');div.className='post-hint';div.style.padding='14px';div.textContent=text;results.appendChild(div);results.hidden=false;}
    async function findVideos(loadMore){
        var q=search.value.trim();if(!q){++searchRequest;results.hidden=true;return;}
        if(!loadMore||q!==lastQuery){nextOffset='';lastQuery=q;loadMore=false;}
        var request=++searchRequest,offset=loadMore?nextOffset:0;
        if(!loadMore)resultMessage('Searching files…');
        try{
            var response=await fetch(librarySearchUrl(q,offset,'all',{pickerMode:'none'}),{cache:'no-store'});
            var data=await response.json();if(request!==searchRequest)return;
            if(!response.ok||data.error)throw new Error(data.error||'Search failed.');
            if(!loadMore)results.replaceChildren();else{var old=results.querySelector('.post-more');if(old)old.remove();}
            var files=data.results||[];if(!loadMore&&!files.length){resultMessage('No matching files found.');return;}
            files.forEach(function(file){
                var button=document.createElement('button');button.type='button';button.className='post-hit';
                var title=document.createElement('strong');title.textContent=file.name||'Untitled file';var meta=document.createElement('small');meta.textContent=[file.size,file.source].filter(Boolean).join(' · ');
                button.append(title,meta);button.addEventListener('click',function(){addVideo(file.file_id,file.name);});results.appendChild(button);
            });
            nextOffset=data.next_offset||'';if(nextOffset){var more=document.createElement('button');more.type='button';more.className='post-more';more.textContent='Show more';more.addEventListener('click',function(){findVideos(true);});results.appendChild(more);}results.hidden=false;
        }catch(error){if(request===searchRequest)resultMessage(error.message||'Could not search files.');}
    }
    search.addEventListener('input',function(){clearTimeout(searchTimer);++searchRequest;if(this.value.trim().length<2){results.hidden=true;return;}searchTimer=setTimeout(function(){findVideos(false);},350);});
    search.addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();clearTimeout(searchTimer);findVideos(false);}});
    form.addEventListener('submit',async function(event){
        event.preventDefault();var button=document.getElementById('postSubmit'),notice=document.getElementById('postEditorError');
        if(button.disabled)return;
        if(importing){notice.textContent='Wait for the group to finish loading before saving.';notice.hidden=false;return;}
        button.disabled=true;button.textContent='Saving…';notice.hidden=true;
        try{
            var response=await fetch(form.action,{method:'POST',body:new FormData(form),headers:{'Accept':'application/json'}});
            var data=await response.json().catch(function(){return {};});
            if(!response.ok||!data.success)throw new Error(data.error||'Could not confirm the save. Please retry.');
            return openSavedResult(data.redirect);
        }catch(error){
            notice.textContent=error.message||'Could not confirm the save. Check your connection before retrying.';
            notice.hidden=false;notice.scrollIntoView({block:'nearest'});button.disabled=false;button.textContent=button.dataset.label;
        }
    });
    window.addEventListener('pageshow',function(){var button=document.getElementById('postSubmit');button.disabled=false;button.textContent=button.dataset.label;});
})();
</script>