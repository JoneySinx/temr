(function(){
  var tabs=document.querySelectorAll('.prof-tab'), panels=document.querySelectorAll('.prof-panel');
  tabs.forEach(function(t){
    t.addEventListener('click',function(){
      tabs.forEach(function(x){x.classList.remove('active')}); panels.forEach(function(x){x.classList.remove('active')});
      t.classList.add('active'); document.getElementById('panel-'+t.dataset.tab).classList.add('active');
    });
  });
  var toggleBtn=document.getElementById('passToggle'), passInput=document.getElementById('passInput');
  if(toggleBtn&&passInput){
    toggleBtn.addEventListener('click',function(){
      var show=passInput.type==='password'; passInput.type=show?'text':'password';
      toggleBtn.innerHTML=show?'<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/><line x1="1" y1="1" x2="23" y2="23"/></svg>':'<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>';
    });
  }
  if(passInput){
    passInput.addEventListener('input',function(){
      var l=passInput.value.length, s=l===0?0:l<6?1:l<10?2:l<14?3:4;
      var colors=['var(--bg4)','#ef4444','#f59e0b','#4ade80','#22c55e'], labels=['','Weak','Moderate','Strong','Very Strong'];
      document.querySelectorAll('.str-bar').forEach(function(b,i){b.style.background=(i<s)?colors[s]:'var(--bg4)';});
      var lbl=document.getElementById('strLabel');
      if(lbl){lbl.textContent=labels[s];lbl.style.color=colors[s];lbl.style.display=l?'block':'none';}
    });
  }
})();
