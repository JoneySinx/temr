function toggleThemeFixed(){
    const light=document.documentElement.classList.toggle('light');
    try{localStorage.setItem('theme',light?'light':'dark');}catch(_){}
}
(function(){
    function apply(value){document.documentElement.classList.toggle('light',value==='light');}
    function restore(){try{apply(localStorage.getItem('theme'));}catch(_){}}
    restore();
    window.addEventListener('storage',event=>{
        if(event.key==='theme')apply(event.newValue);
        else if(event.key===null)restore();
    });
    window.addEventListener('pageshow',event=>{if(event.persisted)restore();});
})();
