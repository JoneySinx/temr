import re
from urllib.parse import urlencode

from aiohttp import web

from temr.web.web_assets import fast_json

# Listing cards need no biographies, photo galleries, post bodies or video lists.
_CARD_FIELDS = {
    "actor": ("name", "category", "photo_revision", "photo_updated_at", "created_at"),
    "post": ("title", "category", "cover_image"),
}
CATALOG_PAGE_SIZE = 20
CATALOG_SORT = [("created_at", -1), ("_id", -1)]


def catalog_filter(term, category, *, kind, admin=False):
    """Literal search across a directory's display name and aliases."""
    query = {}
    if term:
        field = "name" if kind == "actor" else "title"
        match = re.compile(re.escape(term), re.I)
        query["$or"] = [{field: match}, {"tags": match}]

    if kind == "post" and category == "__needs_details" and admin:
        query["$and"] = [
            {
                "$or": [
                    {"category": {"$in": ["", None, "Uncategorized"]}},
                    {"description": {"$in": ["", None]}},
                ]
            }
        ]
    elif kind == "post" and category == "Uncategorized":
        query["category"] = {"$in": ["", None, "Uncategorized"]}
    elif category and category != ("all" if kind == "actor" else "All"):
        query["category"] = category
    return query


def parse_catalog_offset(value):
    try:
        return min(2**63 - 1, max(0, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


async def catalog_page(collection, query, offset=0, *, kind=None):
    offset = parse_catalog_offset(offset)
    projection = {key: 1 for key in _CARD_FIELDS[kind]} if kind else None
    docs = await (
        collection.find(query, projection)
        .sort(CATALOG_SORT)
        .skip(offset)
        .limit(CATALOG_PAGE_SIZE + 1)
        .to_list(length=CATALOG_PAGE_SIZE + 1)
    )
    return docs[:CATALOG_PAGE_SIZE], len(docs) > CATALOG_PAGE_SIZE


def catalog_form_result(req, destination, error=None, status=400):
    if "application/json" in req.headers.get("Accept", ""):
        result = (
            {"error": error} if error else {"success": True, "redirect": destination}
        )
        return web.json_response(
            result, status=status if error else 200, dumps=fast_json
        )
    if error:
        destination += ("&" if "?" in destination else "?") + urlencode({"err": error})
    return web.HTTPFound(destination)
