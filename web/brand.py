# Keep icon versions in sync with the TV mark in web/static.
FAVICON_LINKS = (
    '<link rel="icon" href="/favicon.ico?v=2" sizes="any">'
    '<link rel="icon" href="/brand-icon-32.png?v=2" type="image/png" sizes="32x32">'
    '<link rel="icon" href="/brand-icon-192.png?v=2" type="image/png" sizes="192x192">'
    '<link rel="apple-touch-icon" href="/brand-icon-192.png?v=2" sizes="192x192">'
)

BRAND_MARKUP = '<img class="yourx-lockup" src="/yourx.webp?v=2" width="396" height="102" alt="YourX">'

BRAND_CSS = """
img.yourx-lockup{display:block;flex:none;width:clamp(92px,4.4em,132px);height:auto;max-width:100%;border-radius:7px;background:#000}
.guest-brand{font-size:24px!important}
@media(max-width:400px){
  .topbar{gap:6px;padding:0 10px}
  .topbar .theme-btn{padding:6px 7px;white-space:nowrap}
}
"""
