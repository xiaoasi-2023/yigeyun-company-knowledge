"""Private customer knowledge API called by the workbench gateway."""

import asyncio
import hmac
import json
import logging
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .store import Actor, Library, Problem, text_param


LOGGER = logging.getLogger(__name__)
DEFAULT_MAX_BYTES = 12 * 1024 * 1024


def answer(code, data=None, problem=None):
    return JSONResponse(
        {"code": code, "data": data if data is not None else {}, **({"error_code": problem} if problem else {})},
        status_code=code, headers={"Cache-Control": "no-store"},
    )


def command(library, body):
    if not isinstance(body, dict) or not isinstance(body.get("payload"), dict):
        raise Problem(400, "invalid_request")
    principal = body.get("actor")
    if (not isinstance(principal, dict) or
            any(type(principal.get(key)) is not int or not 0 < principal[key] < 2**63
                for key in ("enterprise_id", "member_id")) or
            principal.get("role") not in ("admin", "member")):
        raise Problem(400, "invalid_request")
    actor = Actor(principal["enterprise_id"], principal["member_id"], principal["role"])
    params = body["payload"]
    conversation = text_param(params, "conversation", 160, "")
    if conversation and not re.fullmatch(r"[a-zA-Z0-9_-]+", conversation):
        raise Problem(400, "invalid_request")

    action = body.get("action")
    if action == "list":
        return 200, library.documents(actor, params)
    if action == "upload":
        return 202, library.upload(actor, params)
    if action in ("replace", "retry", "archive"):
        return (200 if action == "archive" else 202), library.manage(actor, params, action)
    if action == "attachment" and conversation:
        return 200, library.upload(actor, params, conversation=conversation)
    if action == "promote" and conversation:
        return 202, library.promote(actor, text_param(params, "id", 64), conversation)
    if action == "search":
        return 200, library.search(actor, params, conversation)
    if action in ("preview", "original"):
        return 200, library.preview(actor, params, conversation, blob=action == "original")
    raise Problem(400, "invalid_request")


def create_app(database=None, *, token=None, max_bytes=None, start_worker=True):
    token = token if token is not None else os.environ.get("WORKBENCH_KNOWLEDGE_SERVICE_TOKEN", "")
    if len(token) < 32 or not token.isascii() or not token.isalnum():
        raise RuntimeError("Set WORKBENCH_KNOWLEDGE_SERVICE_TOKEN to an alphanumeric service secret of at least 32 characters.")
    database = database if database is not None else os.environ.get("YIGE_KNOWLEDGE_DB_PATH")
    if not database:
        raise RuntimeError("Set YIGE_KNOWLEDGE_DB_PATH to the customer knowledge library database.")
    max_bytes = max_bytes if max_bytes is not None else int(os.environ.get("YIGE_KNOWLEDGE_MAX_BYTES", DEFAULT_MAX_BYTES))
    if not 0 < max_bytes <= DEFAULT_MAX_BYTES:
        raise RuntimeError("YIGE_KNOWLEDGE_MAX_BYTES must be between 1 and 12582912.")
    library = Library(Path(database), max_bytes)
    signal = asyncio.Event()

    async def work():
        while True:
            try:
                signal.clear()
                if await run_in_threadpool(library.process):
                    continue
                await asyncio.wait_for(signal.wait(), timeout=1)
            except TimeoutError:
                pass
            except sqlite3.Error:
                LOGGER.exception("Customer knowledge worker SQL failure.")
                await asyncio.sleep(2)

    @asynccontextmanager
    async def lifespan(_app):
        worker = asyncio.create_task(work()) if start_worker else None
        try:
            yield
        finally:
            if worker is not None:
                worker.cancel()
                try:
                    await worker
                except asyncio.CancelledError:
                    pass

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.library = library

    @app.post("/v1/knowledge")
    async def dispatch(request: Request):
        supplied = request.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied.encode("utf-8"), ("Bearer " + token).encode("ascii")):
            return answer(401, problem="invalid_service")
        raw = bytearray()
        try:
            async for chunk in request.stream():
                if len(raw) + len(chunk) > max_bytes * 4 // 3 + 65_536:
                    raise Problem(413, "file_limit")
                raw.extend(chunk)
            body = json.loads(raw)
            code, result = await run_in_threadpool(command, library, body)
            if body.get("action") == "attachment" and result.get("status") in ("queued", "working"):
                await run_in_threadpool(library.process, result["latest_version_id"])
                with library.connect() as db:
                    result = library.metadata(db, result["id"])
            if code == 202:
                signal.set()
            return answer(code, result)
        except Problem as problem:
            return answer(problem.status, problem=problem.code)
        except (UnicodeError, json.JSONDecodeError):
            return answer(400, problem="invalid_request")
        except sqlite3.Error:
            LOGGER.exception("Customer knowledge request SQL failure.")
            return answer(503, problem="unavailable")

    return app
