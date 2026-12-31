"""Shared dashboard card grid and desktop navigation."""

DESKTOP_CSS = r'''
.desk-nav{display:none}
:is(#results,#actor_video_results),.dir-grid{--library-columns:1}
#dir_grid_container{--library-columns:2}
#results{
  --subtle:color-mix(in srgb,var(--text) 9%,transparent);
}
.dir-grid,:is(#results,#actor_video_results).res-grid,:is(#results,#actor_video_results) .grp-card.open>.grp-variants{
  grid-template-columns:repeat(var(--library-columns),minmax(0,1fr));gap:12px
}
:is(#results,#actor_video_results) :is(.grp-card,.file-card,.grp-master,.grp-body,.fc-body){min-width:0}
#results :is(.fc-name,.grp-title,.episode-chip,.group-id-chip){overflow-wrap:anywhere;max-width:100%}
#results :is(.group-id-chip,.episode-chip){white-space:normal}
:is(#results,#actor_video_results) .empty{grid-column:1/-1}
@media(min-width:960px){
  :is(#results,#actor_video_results),.dir-grid{--library-columns:4}
  #dir_grid_container{--library-columns:5}
  body{--gutter:16px}
  body:has(.desk-nav){font-family:"DM Sans",system-ui,sans-serif}
  .topbar:has(.desk-nav){height:72px;padding-inline:var(--gutter);box-shadow:none;gap:clamp(12px,1.6vw,32px)}
  #sidebar,#navEdge,.nav-shade{display:none}
  .topbar:has(.desk-nav) .logo{flex:none;margin-left:0}
  .desk-nav{height:100%;display:flex;gap:clamp(12px,1.5vw,28px)}
  .desk-nav a{display:flex;align-items:center;gap:8px;font:600 14px "DM Sans",system-ui,sans-serif;
    color:var(--muted);text-decoration:none;position:relative}
  @media(max-width:1379px){
    .desk-nav a{font-size:13px;gap:5px}
    .desk-nav{gap:12px}
  }
  @media(max-width:1249px){
    .desk-nav a .sb-icon{display:none}
    .desk-nav a{font-size:12px;text-align:center;line-height:1.2}
  }
  .desk-nav a:is(:hover,[aria-current]){color:var(--text)}
  .desk-nav a[aria-current]::after{content:"";position:absolute;inset:auto 0 -1px;height:3px;background:var(--brand-bright);border-radius:4px 4px 0 0}
  .desk-nav .sb-icon{width:18px;height:18px}
  .desk-nav a[aria-current] .sb-icon{color:var(--brand-bright)}
  .topbar:has(.desk-nav) .topbar-right{display:flex;gap:10px;align-items:center}
  .desk-nav+.topbar-right .theme-btn{border-radius:9px;font:600 13px "DM Sans",system-ui,sans-serif;height:37px;padding:0 14px}
  .desk-nav+.topbar-right .sel-fab{color:white;background:var(--accent);border:1px solid var(--brand-bright);gap:8px}
  .desk-nav+.topbar-right .sel-fab:hover{background:var(--accent-hover)}
  .desk-nav+.topbar-right .theme-btn:not(.sel-fab){width:38px;padding:0;display:grid;place-items:center;font-size:0;background:var(--card)}
  .desk-nav+.topbar-right .theme-btn:not(.sel-fab) span{display:none}
  .desk-nav+.topbar-right .theme-btn:not(.sel-fab)::before{content:"";width:19px;height:19px;background:var(--text);
    mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' stroke='black' stroke-width='1.8' fill='none' stroke-linecap='round'%3E%3Ccircle cx='12' cy='12' r='4'/%3E%3Cpath d='M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5'/%3E%3C/svg%3E") center/contain no-repeat}
  .light .desk-nav+.topbar-right .theme-btn:not(.sel-fab)::before{
    mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M20 15A9 9 0 0 1 9 3a9.4 9.4 0 1 0 11 12Z' fill='none' stroke='black' stroke-width='2'/%3E%3C/svg%3E")}
  body .search-zone,.search-zone+.main,body .list-page,body .pl-page,body .stats-page{padding-inline:var(--gutter);max-width:none}
  body .search-zone{padding-block:0 12px}
  .search-zone+.main>div:first-child{padding-inline:0!important}
  body .list-page{padding-top:22px}
  .list-search .s-row-2{display:contents}
  .list-search .s-row-2>button{flex:0 0 auto!important}
  .list-search .filter-label{display:inline;font-size:12px;font-weight:500;color:var(--muted);margin-right:5px}
  .list-search .filter-value{flex:1}
  .search-box:is(.home-search-panel,.actor-search-panel,.list-search){display:flex;flex-direction:row;align-items:center;gap:10px}
  .search-box .search-wrap{flex:1;background:var(--bg);border-width:1px}

  .search-box .cdd-wrap{flex:none;width:clamp(145px,14vw,180px)}
  .home-search-panel #cddColWrap{width:clamp(171px,15vw,198px)}
  .home-search-panel #cddGfWrap:not(.filter-active){background:var(--bg3);color:var(--text);border-color:var(--border);box-shadow:none}
  .home-search-panel #cddGfWrap:not(.filter-active) :is(.cdd-kicker,.cdd-arrow){color:var(--muted)}
  .home-search-panel #cddGfWrap:not(.filter-active) .cdd-btn:focus-visible{outline-color:var(--accent)}
  .search-box .cdd-wrap .cdd-arrow{font-size:0;width:7px;height:7px;border:solid currentColor;border-width:0 1.5px 1.5px 0;transform:translateY(-2px) rotate(45deg)}
  .search-box .cdd-btn[aria-expanded=true]+.cdd-arrow{transform:rotate(225deg)}
  .search-box .cdd-wrap:hover{border-color:var(--muted)}
  .search-box .cdd-btn .cdd-kicker{font-size:12px;font-weight:500}
  .search-box .cdd-wrap .cdd-btn{font-size:13px}
}

/* Both view modes keep the same cards and cursor when the grid reflows. */
#results.mode-tg>:is(.grp-card,.file-card) :is(.grp-body,.fc-body){padding:15px 16px}
#results.mode-none>:is(.file-card,.grp-card:not(.open)){
  border:1px solid var(--subtle);border-radius:12px;background:var(--card);min-width:0;
  transition:border-color .16s,background-color .16s;transform:none;box-shadow:none}
#results.mode-none>:is(.file-card,.grp-card:not(.open)):hover{
  border-color:color-mix(in srgb,var(--text) 19%,transparent);background:color-mix(in srgb,var(--text) 3%,var(--card));box-shadow:none;transform:none}

#results.mode-none>.grp-card:not(.open)>.grp-master,
#results.mode-none>.grp-card:not(.open)>.grp-master>.grp-body{
  display:flex;flex:1;flex-direction:column}
#results.mode-none>.grp-card:not(.open)>.grp-master>.grp-body{padding:0}
#results.mode-none>.file-card:has(>.fc-text-info)>.fc-body,
#results.mode-none>.grp-card:not(.open) .grp-title-button{padding:14px 14px 10px}
#results.mode-none>:is(.file-card,.grp-card:not(.open)) :is(.fc-name,.grp-title-button){
  display:flex;align-items:center;gap:10px;font-size:15px;line-height:1.35;letter-spacing:-.015em;font-weight:700}
#results.mode-none>:is(.file-card,.grp-card:not(.open)) :is(.fc-name,.grp-title-button):before{
  --art:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23ba28bc' stroke-width='1.8' stroke-linejoin='round'%3E%3Crect x='3' y='3' width='18' height='18' rx='5'/%3E%3Cpath d='M10 8.5v7l5.5-3.5z'/%3E%3C/svg%3E");
  content:"";width:32px;height:32px;border-radius:9px;margin:0;clip-path:none;flex:none;
  background:var(--art) center/19px no-repeat,var(--brand-soft)}
#results.mode-none>.grp-card:not(.open) .grp-title-button:before{
  --art:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23ba28bc' stroke-width='1.7' stroke-linejoin='round' stroke-linecap='round'%3E%3Cpath d='m3 8 9-5 9 5-9 5zM3 12l9 5 9-5M3 16l9 5 9-5'/%3E%3C/svg%3E")}
#results.mode-none>.grp-card:not(.open):has(.episode-chip) .grp-title-button:before{
  --art:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23ba28bc' stroke-width='1.7' stroke-linejoin='round' stroke-linecap='round'%3E%3Crect x='2.5' y='6' width='19' height='15' rx='3'/%3E%3Cpath d='m8 2 4 4 4-4m-6 9.5v-5l4.5 2.5z'/%3E%3C/svg%3E")}

#results.mode-none>:is(.file-card,.grp-card:not(.open)) :is(.grp-textinfo,.fc-text-info){
  display:flex;flex-wrap:wrap;gap:8px;margin:0;padding:0 14px 13px;align-items:center}
#results.mode-none:not(.sel-mode)>.file-card.text-file-trigger>.fc-text-info::after,
#results.mode-none>.grp-card:not(.open) .grp-textinfo[role=button]::after{
  content:"";width:3px;height:3px;background:currentColor;border-radius:50%;
  margin:7px 3px 7px auto;color:var(--muted);box-shadow:0 -5px,0 5px}
#results.mode-none>.file-card>.text-admin-row,#results.mode-none>.grp-card>.grp-master .grp-textadmin{
  border-top:1px solid var(--border);padding:10px;gap:6px;flex-wrap:wrap}
#results.mode-none .show-group-btn{position:static;transform:none}
#results.mode-none>.file-card.sel{border-color:var(--accent);background:color-mix(in srgb,var(--accent) 8%,var(--card))}
#results.mode-none>.grp-card:not(.open) .grp-title-button::after{
  content:"";width:6px;height:6px;flex:none;transform:rotate(45deg);border:solid var(--muted);border-width:0 1.5px 1.5px 0;margin-top:-3px}
#results.mode-none>.grp-card:not(.open) .grp-title-button:hover::after{border-color:var(--brand-ink)}
#results.mode-tg .poster-box{
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 48 48' fill='none' stroke='%23ba28bc' stroke-width='2' stroke-linejoin='round' opacity='.55'%3E%3Crect x='5' y='9' width='38' height='30' rx='5'/%3E%3Cpath d='M12 9v30m24-30v30M5 17h7m-7 7h7m-7 7h7m24-14h7m-7 7h7m-7 7h7M21 19l8 5-8 5Z'/%3E%3C/svg%3E"),linear-gradient(135deg,var(--bg2),var(--brand-soft));
  background-size:52px,cover;background-repeat:no-repeat;background-position:center}
#results.mode-none>.grp-card.open{border-color:var(--brand-ink)}
'''
