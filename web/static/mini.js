const tg=window.Telegram?.WebApp||{};
tg.expand?.();tg.ready?.();
if(tg.colorScheme==='light')document.body.classList.add('light');
if(typeof tg.onEvent==='function')tg.onEvent('themeChanged',()=>document.body.classList.toggle('light',tg.colorScheme==='light'));
const ID=tg.initData||'';
const H={'X-Telegram-Init-Data':ID};
window.INLINE_PLAYER_HEADERS=H;


let curOff=0,nextOff='',curPage=1,offHist=[];
let searchReqId=0, activeSearch=null;
let pMode=MediaView.media();
let miniMediaFiles={},miniPage=null;
const miniThumbCache=new Map();

Q1('#results').classList.toggle('mn',pMode==='none');
const mediaFilters=bindMediaFilters(()=>doSearch(0,true),mode=>{
  pMode=mode;
  Q1('#results').classList.toggle('mn',mode==='none');
  if(miniPage)paintMini(miniPage,true);
});

function Q(s,p=document){return p.querySelectorAll(s)}
function Q1(s,p=document){return p.querySelector(s)}

var miniToastTimer;
function toast(m){let t=Q1('#toast');t.textContent=m;t.classList.add('show');clearTimeout(miniToastTimer);miniToastTimer=setTimeout(()=>t.classList.remove('show'),3000)}
function state(grid,pgId,icon,title,msg=''){
  if(grid==='#results'){stopLibraryAnimation(Q1(grid));resetMiniThumbnails();miniPage=null;miniThumbCache.clear();miniMediaFiles=Object.create(null);nextOff='';}
  Q1(grid).innerHTML=`<div class="stb"><div class="sti">${icon}</div><div class="stt">${title}</div><div>${msg}</div></div>`;
  Q1(pgId).style.display='none';
}
const miniClear=Q1('#miniClear');
const cancelLiveSearch=bindLiveSearch(Q1('#q'),miniClear,()=>{
  ++searchReqId;
  activeSearch?.abort();activeSearch=null;
  Q1('#qWrap').classList.remove('loading');
  Q1('#results').setAttribute('aria-busy','false');
  Q1('#pgBox').style.display='none';
},()=>doSearch(0,true));

function showErr(type,extra=''){
  let icon='❌',title='Error',msg=extra;
  if(type==='auth'){icon='🔒';title='Access Denied';msg='This bot is available to admins only.';}
  if(type==='rate'){icon='⏳';title='Thoda Ruko!';msg='Search throttled. Wait a moment.';}
  if(type==='init'){icon='⚠️';title='Security Error';msg='Only works inside official Telegram app.';}
  state('#results','#pgBox',icon,title,mediaEscape(msg));
  if(type==='generic'||type==='rate'){
    const retry=document.createElement('button');
    retry.type='button';retry.className='mini-retry';retry.textContent='Try again';
    retry.onclick=()=>{retry.disabled=true;doSearch(curOff,true);};
    Q1('#results .stb').appendChild(retry);
    showMediaPager('pgBox',curPage,'',false);
  }
  if(tg.MainButton)tg.MainButton.hide();
}

function thumbErr(id){
  let b=document.getElementById('pb-'+id);if(!b||b.querySelector('.te'))return;
  let overlay=document.createElement('div');overlay.className='te';
  overlay.innerHTML=`<span>Could not load thumbnail</span><button class="rb">🔄 Retry</button>`;
  overlay.querySelector('button').onclick=event=>{event.stopPropagation();retryThumb(id);};
  b.appendChild(overlay);
}
let miniThumbObserver=null;
function releaseMiniBlob(img){
  if(img.dataset.blobUrl){URL.revokeObjectURL(img.dataset.blobUrl);delete img.dataset.blobUrl;}
}
function resetMiniThumbnails(){
  if(miniThumbObserver){miniThumbObserver.disconnect();miniThumbObserver=null;}
  Q('#results img.fp').forEach(img=>{if(img._fetchController)img._fetchController.abort();releaseMiniBlob(img);});
}
function miniThumbLoaded(img){

  releaseMiniBlob(img);
}
function miniThumbFailed(img){
  releaseMiniBlob(img);
  let card=img.closest('.fc');if(card)thumbErr(card.dataset.fid);
}
async function loadMiniThumb(img,url){
  if(img._fetchController)img._fetchController.abort();
  const controller=new AbortController();
  img._fetchController=controller;
  let seq=img._thumbSeq=(img._thumbSeq||0)+1;
  try{
    let u=new URL(url,window.location.href);
    if(u.origin!==window.location.origin || u.pathname!=='/api/thumb')throw Error('Invalid thumbnail URL');
    let blob=miniThumbCache.get(u.href);
    if(!blob){
      let response=await fetch(u.href,{headers:H,signal:controller.signal});
    if(!response.ok)throw Error('Thumbnail unavailable');
      blob=await response.blob();if(!img.isConnected||img._thumbSeq!==seq)return;
      if(blob.size<=256*1024&&miniThumbCache.size<24)miniThumbCache.set(u.href,blob);
    }
    releaseMiniBlob(img);
    img.dataset.blobUrl=URL.createObjectURL(blob);img.src=img.dataset.blobUrl;
  }catch(_){if(!controller.signal.aborted&&img.isConnected&&img._thumbSeq===seq)miniThumbFailed(img);}
  finally{if(img._fetchController===controller)img._fetchController=null;}
}
function loadMiniThumbnails(container){
  let imgs=container.querySelectorAll('img.fp[data-thumb-url]');
  if(typeof IntersectionObserver==='function'){
    const observer=new IntersectionObserver(entries=>entries.forEach(entry=>{
      if(entry.isIntersecting&&entry.target.isConnected&&miniThumbObserver===observer){observer.unobserve(entry.target);loadMiniThumb(entry.target,entry.target.dataset.thumbUrl);}
    }),{rootMargin:'300px'});
    miniThumbObserver=observer;imgs.forEach(img=>observer.observe(img));
  }else imgs.forEach(img=>loadMiniThumb(img,img.dataset.thumbUrl));
}
function retryThumb(id){
  let b=document.getElementById('pb-'+id),img=b&&b.querySelector('.fp');if(!img)return;
  let overlay=b.querySelector('.te');if(overlay)overlay.remove();
  loadMiniThumb(img,'/api/thumb?file_id='+encodeURIComponent(id)+'&col='+encodeURIComponent(img.dataset.col||'primary')+'&retry=true&t='+Date.now());
}

function paintMini(d,switching=false){
    let h='';
    const files=Object.create(null);
    d.results.forEach(f=>{ files[f.file_id]=f; h+=renderMediaFile(f,pMode,{mini:true,playlist:!!d.is_admin}); });
    let res=Q1('#results');resetMiniThumbnails();miniMediaFiles=files;res.innerHTML=h;loadMiniThumbnails(res);
    animateLibrary(res,null,switching);
}
async function doSearch(off,allowEmpty){
  cancelLiveSearch();
  let q=Q1('#q').value.trim();
  miniClear.hidden=!q;
  if(!q && !allowEmpty)return toast('Enter a search term.');
  if(!ID)return showErr('init');
  const url=librarySearchUrl(q,off,mediaFilters.source);
  if(activeSearch&&activeSearch.url===url)return;
  curOff=off;if(!off){curPage=1;offHist=[];}
  if(q){searchSession.setItem('ff_ma_q',q);}else{searchSession.removeItem('ff_ma_q');}

  if(activeSearch)activeSearch.abort();
  const controller=new AbortController();
  controller.url=url;activeSearch=controller;
  let myReq=++searchReqId;
  Q1('#results').setAttribute('aria-busy','true');
  let qWrap=Q1('#qWrap');
  let loadTimer=setTimeout(()=>{
    if(myReq!==searchReqId)return;
    qWrap.classList.add('loading');
  },150);

  try{
    let r=await fetch(url,{headers:H,signal:controller.signal});
    if(myReq!==searchReqId)return;
    if(r.status===403)return showErr('auth');
    if(r.status===429)return showErr('rate');
    if(!r.ok)return showErr('generic','Error '+r.status);
    let d=await r.json();
    if(myReq!==searchReqId)return;
    if(d.error){return showErr(d.error.includes('Unauthorized')?'auth':d.error.includes('fast')?'rate':'generic',d.error);}
    if(!d.results?.length){
      state('#results','#pgBox','🔎', q?'No results found':'No files yet', q?`No matches for "${mediaEscape(q)}"`:'');
      nextOff=d.next_offset;
      showMediaPager('pgBox',curPage,nextOff,false);
      return;
    }
    miniThumbCache.clear();miniPage=d;paintMini(d);
    nextOff=d.next_offset;
    showMediaPager('pgBox',curPage,nextOff,true);
    if(window.scrollY)window.scrollTo({top:0,behavior:window.matchMedia?.('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
  }catch(e){
    if(myReq===searchReqId && !controller.signal.aborted)showErr('generic','Connection failed. Please try again.');
  }finally{
    clearTimeout(loadTimer);
    if(activeSearch===controller){activeSearch=null;qWrap.classList.remove('loading');Q1('#results').setAttribute('aria-busy','false');}
  }
}


window.showToast=toast;
function miniPlayFile(card){let f=miniMediaFiles[card.dataset.fid];if(f)openInlinePlayer(f.file_id,f.name);}

function next(){if(nextOff&&!activeSearch){offHist.push(curOff);curPage++;doSearch(nextOff,true);}}
function prev(){if(curPage>1&&!activeSearch){curPage--;doSearch(offHist.length?offHist.pop():0,true);}}


Q1('#q').value=searchSession.getItem('ff_ma_q')||'';
doSearch(0,true);
