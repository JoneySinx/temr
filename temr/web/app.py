from aiohttp import web
from temr.web.stream_routes import routes
from temr.web.admin_routes import register_admin_components
from temr.web.search_api import search_routes
from temr.web.brand_routes import brand_routes
from temr.web.web_assets import install_assets
from temr.web.access import admin_access, telegram_media


def create_app():
    web_app = web.Application(
        middlewares=[admin_access], client_max_size=100 * 1024 * 1024
    )

    install_assets(web_app)
    web_app.router.add_post("/api/telegram-media", telegram_media)
    web_app.add_routes(routes)

    web_app.add_routes(brand_routes)

    web_app.add_routes(search_routes)

    register_admin_components(web_app)

    return web_app
