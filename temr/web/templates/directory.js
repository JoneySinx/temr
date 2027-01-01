
var catalogController=null;
function initCatalog(prefix,limit,hasNext,defaultMode){
    const profiles=prefix==='dir', viewKey=profiles?'mode':'view';
    const el=suffix=>document.getElementById(prefix+'_'+suffix);
    const grid=el('grid_container'), input=el('q'), pages=el('pg_box');
    const row=document.getElementById(prefix+'SearchRow');
    const storageKey='ff_'+prefix+'_', stored=key=>searchSession.getItem(storageKey+key);
    const all=profiles?'all':'All';
    const categories=new Map([...el('cat_menu').children].map(item=>[item.dataset.val,item.textContent]));
    let category=all, mode=MediaView.get(defaultMode), offset=0, cards=null, shown=null;
    if(stored('state')){
        input.value=stored('q')||'';
        const saved=Number(stored('off'));
        if(categories.has(stored('cat'))){
            category=stored('cat');
            if(Number.isSafeInteger(saved)&&saved>=0&&saved%limit===0)offset=saved;
        }
    }

    function updatePages(){
        pages.style.display=offset||hasNext?'flex':'none';
        el('pBtn').disabled=!offset||!!catalogController;
        el('nBtn').disabled=!hasNext||!!catalogController;
        el('pgInfo').textContent='Page '+(1+offset/limit);
    }
    function nodes(html){
        const template=document.createElement('template');
        template.innerHTML=html;
        return Array.from(template.content.children);
    }
    function display(switching=false){
        el(viewKey+'_lbl').textContent=mode==='text'?'📄 Text':'🖼️ Poster';
        if(!cards)return;
        grid.classList.toggle('grid-text-mode',mode==='text');
        if(!switching)grid.replaceChildren(...cards);
        if(mode==='poster'){
            for(const img of grid.querySelectorAll('.act-poster[data-src]')){
                if(img.dataset.src)img.src=img.dataset.src;
                delete img.dataset.src;
            }
        }
        animateLibrary(grid,null,switching);
    }
    function cancel(){
        if(catalogController)catalogController.abort();
        catalogController=null;
        row.classList.remove('loading');
        grid.setAttribute('aria-busy','false');
    }
    function requestKey(q,start){return JSON.stringify([q,category,start]);}
    async function search(start=0){
        const q=input.value.trim(), key=requestKey(q,start);
        cancelInput();
        if(catalogController?.key===key)return;
        cancel();
        if(shown===key){updatePages();return;}
        const request=new AbortController();
        request.key=key;
        catalogController=request;
        grid.setAttribute('aria-busy','true');
        el('pBtn').disabled=el('nBtn').disabled=true;
        const spinner=setTimeout(()=>{if(catalogController===request)row.classList.add('loading');},150);
        const params=new URLSearchParams({q,offset:start});
        params.set(profiles?'cat':'category',category);
        try{
            const path=profiles?'/api/directory/search':'/api/posts/search';
            const response=await fetch(path+'?'+params,{signal:request.signal});
            if(!response.ok)throw Error('Search failed');
            const data=await response.json();
            if(catalogController!==request)return;
            if(typeof data.html!=='string')throw Error('Invalid results');
            cards=nodes(data.html);
            display();
            // Only commit the page and restore state after a successful response.
            shown=key;offset=start;hasNext=!!data.has_next;
            for(const [field,value] of Object.entries({q,cat:category,off:offset,state:1}))
                searchSession.setItem(storageKey+field,value);
        }catch(error){
            if(catalogController!==request)return;
            shown=cards=null;
            stopLibraryAnimation(grid);
            const message=document.createElement('div');
            message.className='empty';message.role='alert';
            message.textContent=profiles?'Search error! Please retry. ':'Error loading posts! Please retry. ';
            const retry=document.createElement('button');
            retry.type='button';retry.className='pg-btn';retry.textContent='Try again';
            retry.onclick=()=>search(start);
            message.append(retry);grid.replaceChildren(message);
            pages.style.display='none';
        }finally{
            clearTimeout(spinner);
            if(catalogController===request){
                catalogController=null;row.classList.remove('loading');
                grid.setAttribute('aria-busy','false');
                if(shown)updatePages();
            }
        }
    }
    function navigate(delta){
        if(catalogController||!shown||pages.style.display==='none')return;
        if(delta<0?!offset:!hasNext)return;
        search(offset+delta*limit);
        window.scrollTo(0,50);
    }
    el('pBtn').onclick=()=>navigate(-1);
    el('nBtn').onclick=()=>navigate(1);
    const cancelInput=bindLiveSearch(input,el('clear'),()=>{
        cancel();pages.style.display='none';
    },()=>search());
    window[profiles?'searchDirectory':'searchPosts']=()=>search();

    const menus=el('controls').querySelectorAll('.cdd-menu');
    function closeMenus(){
        for(const menu of menus){
            menu.style.display='none';
            menu.previousElementSibling.setAttribute('aria-expanded','false');
        }
    }
    document.addEventListener('click',closeMenus);
    document.addEventListener('keydown',e=>{
        if(e.key!=='Escape')return;
        const open=el('controls').querySelector('.catalog-toggle[aria-expanded=true]');
        closeMenus();open?.focus();
    });
    for(const menu of menus){
        const wrapper=menu.parentElement, filter=wrapper.dataset.filter, toggle=menu.previousElementSibling;
        wrapper.addEventListener('focusout',e=>{if(!wrapper.contains(e.relatedTarget))closeMenus();});
        wrapper.onclick=e=>{
            e.stopPropagation();
            const open=menu.style.display==='block', item=e.target.closest('.cdd-item');
            closeMenus();
            if(item){
                toggle.focus({preventScroll:true});
                const value=item.dataset.val;
                if(filter==='cat'){category=value;el('cat_lbl').textContent=categories.get(value);search();}
                else if(mode!==value){mode=MediaView.set(value);display(true);}
            }else if(!open){
                for(const option of menu.children)
                    option.classList.toggle('selected',option.dataset.val===(filter==='cat'?category:mode));
                toggle.setAttribute('aria-expanded','true');
                menu.style.display='block';
            }
        };
    }
    MediaView.subscribe(value=>{if(value!==mode){mode=value;display(true);}});
    el('cat_lbl').textContent=categories.get(category);
    const initial=document.getElementById(prefix+'Initial');
    if(input.value.trim()||category!==all||offset){display();search(offset);}
    else{
        cards=Array.from(initial.content.children);
        if(!cards.length)cards=nodes('<div class="empty">📇 No profiles found.</div>');
        shown=requestKey('',0);
        display();updatePages();
    }
    initial.remove();
}
