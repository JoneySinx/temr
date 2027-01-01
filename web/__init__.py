"""Production HTTP app. All routes pass through the same access policy."""
from aiohttp import web

from web import (
    actor_routes,
    dashboard_routes,
    file_routes,
    group_routes,
    login_routes,
    playback,
    playlist_routes,
    post_routes,
    profile_routes,
    recycle_routes,
    scan,
    search,
    stats_routes,
    stream_routes,
    system_routes,
    thumbnails,
)
from web.access import admin_access, telegram_media
from web.assets import install_assets


def create_app():
    app = web.Application(middlewares=[admin_access], client_max_size=100 * 1024 * 1024)
    install_assets(app)
    app.router.add_post('/api/telegram-media', telegram_media)
    for module in (
        stream_routes, search, playback, thumbnails, file_routes, group_routes, scan, system_routes,
        login_routes, dashboard_routes, stats_routes, profile_routes, actor_routes, post_routes,
        recycle_routes, playlist_routes,
    ):
        app.add_routes(module.routes)
    return app


web_app = create_app()
