import re

from pymongo.errors import OperationFailure

from info import USE_CAPTION_FILTER

ALLOWED_SHORT = {"hd", "4k", "3d", "8k", "5.1", "7.1", "kg", "rr", "uhd", "hevc", "x265", "x264"}

def _build_regex(query: str):
    query = " ".join(query.split())
    if not query: return None
    q_lower = query.lower()

    if len(query) < 2 or (len(query) == 2 and q_lower not in ALLOWED_SHORT): return None
    if ' ' not in query: raw = r'(\b|[\.\+\-_])' + re.escape(query) + r'(\b|[\.\+\-_])'
    else: raw = re.escape(query).replace(r'\ ', r'.*[\s\.\+\-_]')

    try: return re.compile(raw, flags=re.IGNORECASE)
    except Exception: return re.compile(re.escape(query), flags=re.IGNORECASE)


def _strict_text_query(raw_query: str) -> str:
    clean = (raw_query or "").replace('"', '').replace("'", "").strip()
    words = clean.split()
    return " ".join(f'"{w}"' for w in words)

def build_query_filter(raw_query: str, regex, lang=None):
    strict_query = _strict_text_query(raw_query)
    if strict_query:
        flt = {"$text": {"$search": strict_query}}
        if lang:
            flt = {"$and": [flt, {"file_name": re.compile(lang, re.IGNORECASE)}]}
        return flt, True

    if regex:
        flt = ({"$or": [{"file_name": regex}, {"caption": regex}]}
               if USE_CAPTION_FILTER else {"file_name": regex})
        if lang:
            flt = {"$and": [flt, {"file_name": re.compile(lang, re.IGNORECASE)}]}
        return flt, False

    return None, False

def _apply_group_filter(flt, exclude_grouped=False, grouped_only=False):
    if exclude_grouped:
        return {"$and": [flt, {"group_id": {"$exists": False}}]}
    if grouped_only:
        return {"$and": [flt, {"group_id": {"$exists": True}}]}
    return flt


def _tag_docs(docs, col_name: str):
    for doc in docs:
        doc["file_id"] = doc["_id"]
        doc["source_col"] = col_name
    return docs

def text_index_unavailable(error):
    # NotImplementedError is raised by database adapters without text search.
    return isinstance(error, NotImplementedError) or (
        isinstance(error, OperationFailure) and error.code in (27, 291))
