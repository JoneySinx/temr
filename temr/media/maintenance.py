"""Repair state shared by the Telegram worker and the admin failure list."""

RETRY_FIELD = "_repair_retry_run"
ERROR_FIELD = "_repair_error"
REVIEWED_FIELD = "_repair_reviewed"
PROBE_ERROR_FIELD = "_repair_probe_error"
RESOLUTION_FAILURE_FIELD = "_resolution_probe_failure"

# Older records can carry a retry token or an error independently.
FAILED_QUERY = {
    "$or": [
        {RETRY_FIELD: {"$exists": True}},
        {RESOLUTION_FAILURE_FIELD: True},
        {ERROR_FIELD: {"$exists": True}},
    ]
}
_active_token = None


def has_repair_failure(doc):
    return (
        bool(doc.get(RESOLUTION_FAILURE_FIELD))
        or RETRY_FIELD in doc
        or ERROR_FIELD in doc
    )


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


def failure_details(doc):
    """Only expose recorded, bounded diagnostics, never a Telegram reference or traceback."""
    details = []
    if doc.get(RESOLUTION_FAILURE_FIELD):
        probe = doc.get(PROBE_ERROR_FIELD) or {}
        details.append(
            {
                "stage": "Resolution",
                "reason": probe.get("reason")
                or "Video dimensions could not be verified. No further detail was recorded.",
                "at": probe.get("at"),
            }
        )
    error = doc.get(ERROR_FIELD)
    if error:
        details.append(
            {"stage": error["stage"], "reason": error["reason"], "at": error.get("at")}
        )
    if not details and RETRY_FIELD in doc:
        details.append(
            {
                "stage": "Incomplete repair",
                "reason": "The previous run failed or stopped before finishing. No reason was recorded.",
                "at": None,
            }
        )
    return details
