"""Audit experiment only: admit at most N in-flight requests (N < DB pool size).

Waiting happens on the event loop (cheap), so a request that already holds a DB
connection can always get a worker thread to finish.
"""
import asyncio, os
from app.main import app

N = int(os.environ.get("LT_MAX_INFLIGHT", "18"))
_sem = None

@app.middleware("http")
async def _admit(request, call_next):
    global _sem
    if _sem is None:
        _sem = asyncio.Semaphore(N)
    async with _sem:
        return await call_next(request)
