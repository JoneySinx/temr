"""Repair state shared by the Telegram worker and the admin failure list."""

RETRY_FIELD = "_repair_retry_run"
ERROR_FIELD = "_repair_error"
REVIEWED_FIELD = "_repair_reviewed"
PROBE_ERROR_FIELD = "_repair_probe_error"
RESOLUTION_FAILURE_FIELD = "_resolution_probe_failure"

# Older records can carry a retry token or an error independently.
FAILED_QUERY = {"$or": [
    {RETRY_FIELD: {"$exists": True}}, {RESOLUTION_FAILURE_FIELD: True}, {ERROR_FIELD: {"$exists": True}},
]}
_active_token = None


def has_repair_failure(doc):
    return bool(doc.get(RESOLUTION_FAILURE_FIELD)) or RETRY_FIELD in doc or ERROR_FIELD in doc


def try_begin_repair(token):
    global _active_token
    if _active_token is not None:
        return False
    _active_token = token
    return True


def end_repair():
    global _active_token
    _active_token = None


def visible_failures():
    if _active_token:
        return {"$and": [FAILED_QUERY, {RETRY_FIELD: {"$ne": _active_token}}]}
    return FAILED_QUERY


def repair_record(doc, field=ERROR_FIELD):
    """Older records can have a flag or plain text in place of the diagnostic."""
    value = doc.get(field)
    return value if isinstance(value, dict) else {}


def _detail(record, stage, fallback):
    reason = record.get("reason")
    at = record.get("at")
    return {
        "stage": stage[:80],
        "reason": reason[:500] if isinstance(reason, str) and reason.strip() else fallback,
        "at": at if isinstance(at, (int, float)) and not isinstance(at, bool) else None,
    }


def failure_details(doc):
    """Only expose recorded, bounded diagnostics, never a Telegram reference or traceback."""
    details = []
    if doc.get(RESOLUTION_FAILURE_FIELD):
        details.append(_detail(
            repair_record(doc, PROBE_ERROR_FIELD), "Resolution",
            "Video dimensions could not be verified. No further detail was recorded.",
        ))
    if ERROR_FIELD in doc or (not details and RETRY_FIELD in doc):
        error = repair_record(doc)
        stage = error.get("stage")
        details.append(_detail(
            error, stage if isinstance(stage, str) and stage.strip() else "Incomplete repair",
            "The previous run failed or stopped before finishing. No reason was recorded.",
        ))
    return details
