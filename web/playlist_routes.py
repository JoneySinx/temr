"""Admin-only shared playlists of individually selected library files."""
import logging
import re
import time
from functools import wraps

from aiohttp import web
from bson import ObjectId

from database import store
from database.files import lookup_file_documents
from web.assets import component
from web.controls import VIEW_SWITCH
from web.http import private_json, read_object
from web.identity import require_admin, require_session
from web.media_urls import file_thumbnail
from web.results import _build_results_list
from web.ui import build_page

logger = logging.getLogger(__name__)
routes = web.RouteTableDef()
playlists = store.db['Playlists']
MAX_ITEMS = 500
PAGE_SIZE = 50


def _oid(raw):
    try:
        return ObjectId(str(raw))
    except Exception:
        return None


def _playlist_item(handler):
    """Keep item access and optimistic version checks identical across routes."""
    @wraps(handler)
    async def checked(req):
        await require_admin(req)
        oid = _oid(req.match_info['playlist_id'])
        if not oid:
            return private_json({'error': 'Invalid playlist.'}, 400)
        if req.method in ('GET', 'HEAD'):
            return await handler(oid)
        data = await read_object(req, "Invalid request.")
        version = data.get('version')
        if type(version) is not int or not 1 <= version < 2**63:
            return private_json({'error': 'Invalid playlist version.'}, 400)
        return await handler(oid, data)
    return checked


def _name(value):
    if not isinstance(value, str):
        return ''
    value = value.strip()
    return value if value and len(value) <= 120 else ''


def _valid_file_id(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value == value.strip()


async def _file_docs(ids, projection=store.FILE_PROJECTION):
    # Hidden library items must not reappear via a fallback source copy.
    sources = store.FILE_COLLECTIONS
    if sources.get("master") is not None:
        sources = {"master": sources["master"]}
    return await lookup_file_documents(ids, sources, projection)


async def _playlist_covers(docs):
    """Return the first visible, thumbnail-capable video of each playlist.

    Most lists are resolved in one read. Missing/deleted members are inspected
    in bounded batches, so a page cannot create an unbounded MongoDB $in query.
    """
    pending = {str(doc['_id']): (doc.get('file_ids') or [], 0)
               for doc in docs if doc.get('file_ids')}
    covers = {}
    checked = set()
    rows = {}
    window = 1
    while pending:
        candidates = {key: ids[pos:pos + window] for key, (ids, pos) in pending.items()}
        ids = {fid for values in candidates.values() for fid in values} - checked
        if ids:
            found = await _file_docs(ids, {"thumb_url": 1, "thumb_revision": 1})
            checked.update(ids)
            rows.update({fid: file_thumbnail(doc) for fid, doc in found.items()
                         if doc.get("thumb_url") != "NO_THUMB"})
        remaining = {}
        for key, (file_ids, pos) in pending.items():
            cover = next((rows[fid] for fid in candidates[key] if fid in rows), '')
            if cover:
                covers[key] = cover
            elif pos + window < len(file_ids):
                remaining[key] = (file_ids, pos + window)
        pending = remaining
        window = 20
    return covers


def _summary(doc):
    return {'id': str(doc['_id']), 'name': str(doc.get('name') or ''),
            'count': len(doc.get('file_ids') or []), 'version': doc['version']}


@routes.get('/playlists')
async def playlists_page(req):
    role, _ = await require_session(req)
    return build_page('Playlists', component("playlists").replace("__VIEW_SWITCH__", VIEW_SWITCH), '', 'playlists', role, media='playlists')


@routes.get('/api/playlists')
async def list_playlists(req):
    await require_admin(req)
    try:
        offset = int(req.query.get('offset', '0'))
        if offset < 0 or offset > 1_000_000:
            raise ValueError
    except ValueError:
        return private_json({'error': 'Invalid offset.'}, 400)
    query = req.query.get('q', '').strip()
    if len(query) > 120:
        return private_json({'error': 'Search is too long.'}, 400)
    name_filter = {'name': {'$regex': re.escape(query), '$options': 'i'}} if query else {}
    try:
        docs = await playlists.find(name_filter).sort([('updated_at', -1), ('_id', -1)]).skip(offset).limit(PAGE_SIZE + 1).to_list(length=PAGE_SIZE + 1)
        page = docs[:PAGE_SIZE]
        try:
            covers = await _playlist_covers(page) if req.query.get('covers') != '0' else {}
        except Exception:
            # Playlist management remains usable when the file library is offline.
            logger.warning('Could not load playlist covers', exc_info=True)
            covers = {}
        return private_json({'playlists': [dict(_summary(p), cover=covers.get(str(p['_id']), '')) for p in page],
                      'next_offset': offset + PAGE_SIZE if len(docs) > PAGE_SIZE else None})
    except Exception:
        logger.exception('Could not list playlists')
        return private_json({'error': 'Could not load playlists. Please retry.'}, 503)


@routes.post('/api/playlists')
async def create_playlist(req):
    _, uid = await require_admin(req)
    data = await read_object(req, "Invalid request.")
    name = _name(data.get('name'))
    if not name:
        return private_json({'error': 'Enter a playlist name (up to 120 characters).'}, 400)
    file_ids = []
    if 'file_id' in data:
        fid = data['file_id']
        if not _valid_file_id(fid):
            return private_json({'error': 'Invalid video.'}, 400)
        try:
            if fid not in await _file_docs([fid], {"_id": 1}):
                return private_json({'error': 'Video not found in the library.'}, 404)
        except Exception:
            logger.exception('Could not validate playlist video')
            return private_json({'error': 'Could not validate video. Please retry.'}, 503)
        file_ids = [fid]
    now = time.time()
    doc = {'name': name, 'file_ids': file_ids, 'version': 1, 'created_at': now, 'updated_at': now, 'created_by': uid}
    try:
        result = await playlists.insert_one(doc)
        doc['_id'] = result.inserted_id
        return private_json({'playlist': _summary(doc)}, 201)
    except Exception:
        logger.exception('Could not create playlist')
        return private_json({'error': 'Could not create playlist. Check before retrying.'}, 503)


@routes.get('/api/playlists/{playlist_id}')
@_playlist_item
async def get_playlist(oid):
    try:
        doc = await playlists.find_one({'_id': oid})
        if not doc:
            return private_json({'error': 'Playlist not found.'}, 404)
        ids = doc.get('file_ids') or []
        docs = await _file_docs(ids)
        results = {row['file_id']: row for row in _build_results_list(list(docs.values()), 'tg')}
        items = [{'file_id': fid, 'name': str(results[fid].get('name') or 'Untitled video'),
                  'size': results[fid].get('size', ''), 'duration': results[fid].get('duration', ''),
                  'res': results[fid].get('res', ''), 'raw_collection': results[fid].get('raw_collection', 'primary'),
                  'tg_thumb': results[fid].get('tg_thumb', ''), 'available': True}
                 if fid in results else {'file_id': fid, 'name': 'Unavailable video', 'available': False}
                 for fid in ids]
        return private_json({'playlist': _summary(doc), 'items': items})
    except Exception:
        logger.exception('Could not load playlist')
        return private_json({'error': 'Could not load playlist. Please retry.'}, 503)


@routes.patch('/api/playlists/{playlist_id}')
@_playlist_item
async def update_playlist(oid, data):
    try:
        doc = await playlists.find_one({'_id': oid})
        if not doc:
            return private_json({'error': 'Playlist not found.'}, 404)
        if doc['version'] != data['version']:
            return private_json({'error': 'Playlist changed. Reload and try again.'}, 409)
        ids = list(doc.get('file_ids') or [])
        action = data.get('action')
        if action == 'add':
            fid = data.get('file_id')
            if not _valid_file_id(fid):
                return private_json({'error': 'Invalid video.'}, 400)
            if fid in ids:
                return private_json({'error': 'This video is already in the playlist.'}, 409)
            if len(ids) >= MAX_ITEMS:
                return private_json({'error': 'This playlist is full (500 videos).'}, 400)
            if fid not in await _file_docs([fid], {"_id": 1}):
                return private_json({'error': 'Video not found in the library.'}, 404)
            change = {'$push': {'file_ids': fid}}
        elif action == 'remove':
            fid = data.get('file_id')
            if not _valid_file_id(fid) or fid not in ids:
                return private_json({'error': 'Video not in this playlist.'}, 404)
            change = {'$pull': {'file_ids': fid}}
        elif action == 'reorder':
            wanted = data.get('file_ids')
            if (not isinstance(wanted, list) or len(wanted) != len(ids)
                    or any(not _valid_file_id(fid) for fid in wanted)
                    or len(set(wanted)) != len(wanted) or set(wanted) != set(ids)):
                return private_json({'error': 'Order must contain exactly the playlist videos.'}, 400)
            change = {'$set': {'file_ids': wanted}}
        else:
            return private_json({'error': 'Unknown playlist action.'}, 400)
        change.setdefault('$set', {})['updated_at'] = time.time()
        change['$inc'] = {'version': 1}
        result = await playlists.update_one({'_id': oid, 'version': doc['version']}, change)
        if not result.matched_count:
            return private_json({'error': 'Playlist changed. Reload and try again.'}, 409)
        return private_json({'success': True, 'version': doc['version'] + 1})
    except Exception:
        logger.exception('Could not update playlist')
        return private_json({'error': 'Could not update playlist. Refresh before retrying.'}, 503)


@routes.delete('/api/playlists/{playlist_id}')
@_playlist_item
async def delete_playlist(oid, data):
    try:
        result = await playlists.delete_one({'_id': oid, 'version': data['version']})
        if not result.deleted_count:
            return private_json({'error': 'Playlist changed or no longer exists. Reload and try again.'}, 409)
        return private_json({'success': True})
    except Exception:
        logger.exception('Could not delete playlist')
        return private_json({'error': 'Could not delete playlist. Refresh before retrying.'}, 503)
