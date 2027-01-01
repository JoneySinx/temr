<script>
(function(){
  var retry = document.getElementById('storage-retry');
  var value = document.getElementById('db-used-val');
  var bar = document.getElementById('db-prog-bar');
  var pct = document.getElementById('db-pct-val');
  var limit = document.getElementById('db-limit-val');
  var pending = false;
  async function loadDbStats(){
    if(pending)return;
    pending=true;retry.classList.remove('visible');value.textContent='Loading…';
    try{
      var r=await fetch('/api/db_stats');
      var d=await r.json();
      if(!r.ok || !d.used || typeof d.percent !== 'number' || !Number.isFinite(d.percent))throw new Error('Storage unavailable');
      var n=Math.max(0,Math.min(100,Number(d.percent)));
      value.textContent=d.used;limit.textContent=d.total || '512.0 MB';
      pct.textContent=n+'%';bar.style.width=n+'%';
      value.classList.toggle('storage-warning',n>85);pct.classList.toggle('storage-warning',n>85);
    }catch(e){value.textContent='Unavailable';pct.textContent='—';bar.style.width='0%';value.classList.remove('storage-warning');pct.classList.remove('storage-warning');retry.classList.add('visible');}
    finally{pending=false;}
  }
  retry.addEventListener('click',loadDbStats);
  loadDbStats();
})();
(function(){
  var button=document.getElementById('group-rescan'),status=document.getElementById('group-scan-status');
  var timer=null, generation=0;
  function message(text,error){status.textContent=text;status.classList.toggle('error',!!error);}
  function schedule(id,delay){timer=setTimeout(function(){poll(id);},delay);}
  async function poll(id){
    try{
      var r=await fetch('/api/group/scan_status',{cache:'no-store'});
      var s=await r.json();
      if(!r.ok||!s||typeof s.running!=='boolean')throw new Error('Status unavailable');
      if(id!==generation)return;
      if(s.running){
        button.disabled=true;button.textContent='Scanning…';
        message((s.total?'Scan in progress · ':'')+(s.phase==='starting'||!s.phase?'Starting scan':s.phase)+(s.total?' ('+(s.scanned||0)+' / '+s.total+' files)':'…'),false);
        schedule(id,2000);
      }else{
        button.disabled=false;button.textContent='Rescan auto groups';
        if(s.error)message('Scan failed or stopped: '+s.error+'. You can retry.',true);
        else if(s.finished)message('Scan complete: '+(s.created||0)+' groups created, '+(s.added||0)+' files added'+(s.skipped_big?' · '+s.skipped_big+' oversized groups skipped':'')+'. Refresh this page to update counts.',false);
        else message('Ready to scan.',false);
      }
    }catch(e){
      if(id!==generation)return;
      button.disabled=false;button.textContent='Rescan auto groups';
      message('Could not check scan status. Retrying; a running scan will not be started twice.',true);
      schedule(id,5000);
    }
  }
  button.addEventListener('click',async function(){
    if(button.disabled||!await appConfirm('Start scan', 'Scan the Master collection for automatic groups? This may take several minutes.'))return;
    var id=++generation;clearTimeout(timer);button.disabled=true;button.textContent='Starting…';message('Starting scan…',false);
    try{
      var r=await fetch('/api/group/scan_all',{method:'POST'}),d=await r.json().catch(function(){return {};});
      if(!r.ok||d.error||(!d.started&&!d.running))throw new Error(d.error||'Could not start scan');
      if(id!==generation)return;
      message(d.started?'Scan started.':'A scan is already running.',false);
      poll(id);
    }catch(e){
      if(id!==generation)return;
      button.disabled=false;button.textContent='Rescan auto groups';
      message('Could not start scan: '+(e.message||'Please try again')+'. Checking status again shortly.',true);
      schedule(id,5000);
    }
  });
  poll(generation);
})();
async function triggerCacheFlush(){
  var btn=document.getElementById('flushBtn'),status=document.getElementById('flush-status');
  if(btn.disabled)return;
  btn.disabled=true;status.textContent='Clearing cache…';
  try{
    var r=await fetch('/api/flush_cache',{method:'POST'}),d=await r.json().catch(()=>({}));
    if(!r.ok||!d.success||d.error)throw new Error('Cache clear failed');
    status.textContent='Cache cleared successfully.';
  }catch(e){status.textContent='Could not clear cache. Please try again.';}
  finally{btn.disabled=false;}
}
</script>