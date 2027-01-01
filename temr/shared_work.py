"""Coalesce identical in-flight operations on the application event loop."""

import asyncio


def shared_task(pending, key, operation, *args):
    """Return a task and whether this caller started it. Keep no finished results."""
    task = pending.get(key)
    if task is not None and not task.done():
        return task, False

    task = asyncio.create_task(operation(*args))
    pending[key] = task

    def finished(done):
        # A new request may already have replaced this completed task.
        if pending.get(key) is done:
            pending.pop(key, None)
        if not done.cancelled():
            done.exception()

    task.add_done_callback(finished)
    return task, True


async def shared_read(pending, key, operation, *args):
    task, _ = shared_task(pending, key, operation, *args)
    return await asyncio.shield(task)
