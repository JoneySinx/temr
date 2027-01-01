<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>__HEADING__</title>
__FAVICON_LINKS__
<script>__THEME_JS__</script>
__TELEGRAM_SCRIPT__
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;700;900&display=swap" rel="stylesheet" media="print" onload="this.media='all'">
<style>
*{margin:0;padding:0;box-sizing:border-box;}
body{background:var(--bg);font-family:'DM Sans',sans-serif;color:var(--text);min-height:100vh;transition:background .2s,color .2s;}
.navbar{width:100%;padding:16px 4%;display:flex;align-items:center;justify-content:space-between;position:fixed;top:0;z-index:999;backdrop-filter:blur(6px);transition:background .3s;}
.logo{font-size:24px;font-weight:900;letter-spacing:1px;color:var(--accent);display:flex;align-items:center;gap:8px;text-decoration:none;transition:.3s;}
.logo:hover{transform:scale(1.02);}
.theme-btn{background:var(--card);border:1px solid var(--border);color:var(--text);padding:8px 16px;border-radius:10px;font-family:'DM Sans',sans-serif;font-weight:800;font-size:13px;cursor:pointer;transition:.2s;}
.theme-btn:hover{border-color:var(--accent);color:var(--accent);}
.hero-container{width:100%;max-width:722px;margin:auto;padding:86px 16px 40px;}
.watch-notice{margin:12vh auto 0;background:var(--card);border:1px solid var(--border);border-radius:14px;padding:32px 16px;text-align:center}
.watch-notice h1{font-size:22px;line-height:1.4}
.watch-notice a{display:inline-block;margin-top:20px;padding:12px 24px;background:var(--accent);color:#fff;text-decoration:none;border-radius:8px;font-weight:bold}
#toast{visibility:hidden;min-width:200px;background:var(--accent);color:#fff;text-align:center;border-radius:10px;padding:12px 18px;position:fixed;right:20px;bottom:20px;z-index:9999;font-size:13px;font-weight:800;box-shadow:0 10px 30px rgba(0,0,0,.45);}
#toast.show{visibility:visible;animation:fi .35s,fo .35s 2.4s;}
@keyframes fi{from{opacity:0;transform:translateY(12px);}to{opacity:1;transform:translateY(0);}}
@keyframes fo{from{opacity:1;transform:translateY(0);}to{opacity:0;transform:translateY(12px);}}
@media(max-width:768px){.logo{font-size:20px;}}
@media(max-width:500px){.hero-container{padding:76px 10px 30px;}}
__THEME_TOKENS__
__BRAND_CSS__
__PLAYER_CSS__
__WATCH_SKIN__
</style>
</head>
<body>
<div class="navbar">
    <a href="/" class="logo watch-brand" aria-label="YourX home">__BRAND_MARKUP__</a>
    <button class="theme-btn" id="theme-btn">Theme</button>
</div>
<div class="hero-container">
__PLAYER_CARD__
</div>
<div id="toast">Link Copied!</div>

<script>
document.getElementById('theme-btn').addEventListener('click',toggleThemeFixed);
function showToast(msg){
    var t=document.getElementById('toast');
    if(!t)return;
    t.textContent=msg||'Link Copied!';
    t.classList.add('show');
    setTimeout(function(){t.classList.remove('show');},2800);
}
__PLAYER_JS__
</script>
</body></html>