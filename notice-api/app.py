"""Local notice service and the signals needed for later operations work."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
from os import getenv
from pathlib import Path as FilePath
from time import perf_counter
from typing import Annotated
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Path, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import Error, connect
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator


VERSION = "0.2.0"
MAX_ID = 2**63 - 1
DB_POOL_SIZE = int(getenv("NOTICES_DB_POOL_SIZE", "4"))
DB_OPTIONS = {"connect_timeout": 2, "options": "-c statement_timeout=2000", "row_factory": dict_row}


@asynccontextmanager
async def lifespan(application):
    if DB_POOL_SIZE == 0:
        yield
        return
    with ConnectionPool(
        kwargs=DB_OPTIONS, min_size=1, max_size=DB_POOL_SIZE, timeout=2,
        check=ConnectionPool.check_connection, open=False,
    ) as pool:
        application.state.db_pool = pool
        yield


api = FastAPI(title="Notice API", version=VERSION, lifespan=lifespan)
FESTIVAL_DIR = FilePath(__file__).resolve().parent / "festival"
api.mount("/festival/assets", StaticFiles(directory=FESTIVAL_DIR / "assets"), name="festival_assets")


@api.get("/festival", include_in_schema=False)
def festival():
    return FileResponse(
        FESTIVAL_DIR / "index.html",
        headers={
            "Content-Security-Policy": (
                "default-src 'self'; base-uri 'none'; object-src 'none'; form-action 'none'"
            ),
        },
    )


class NoticeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=120)]
    body: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=5000)]

    @field_validator("title", "body")
    @classmethod
    def valid_db_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Null bytes are not supported")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Text must be valid Unicode") from None
        return value


class Notice(BaseModel):
    id: int
    title: str
    body: str
    created_at: datetime


class NoticePage(BaseModel):
    items: list[Notice]
    page: int
    page_size: int
    has_next: bool


def database():
    pool = getattr(api.state, "db_pool", None)
    return pool.connection() if pool is not None else connect(**DB_OPTIONS)


@api.exception_handler(Error)
async def db_unavailable(_request, _error):
    return JSONResponse({"detail": "Database unavailable"}, status_code=503)


@api.exception_handler(RequestValidationError)
async def invalid_request(_request, error):
    # Use only the error category and known field names, without input values.
    known = {"body", "query", "path", "title", "page", "page_size", "notice_id"}
    detail = [
        {"location": [part for part in item["loc"] if isinstance(part, str) and part in known],
         "type": item["type"]}
        for item in error.errors()
    ]
    return JSONResponse({"detail": detail}, status_code=422)


@api.post("/notices", response_model=Notice, status_code=201)
def create_notice(notice: NoticeInput):
    with database() as db:
        return db.execute(
            """
            INSERT INTO notices (title, body) VALUES (%s, %s)
            RETURNING id, title, body, created_at
            """,
            (notice.title, notice.body),
        ).fetchone()


@api.get("/notices", response_model=NoticePage)
def list_notices(
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    with database() as db:
        rows = db.execute(
            """
            SELECT id, title, body, created_at FROM notices
            ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s
            """,
            (page_size + 1, (page - 1) * page_size),
        ).fetchall()
    return {"items": rows[:page_size], "page": page, "page_size": page_size, "has_next": len(rows) > page_size}


@api.get("/notices/{notice_id}", response_model=Notice)
def get_notice(notice_id: Annotated[int, Path(ge=1, le=MAX_ID)]):
    with database() as db:
        row = db.execute(
            "SELECT id, title, body, created_at FROM notices WHERE id = %s", (notice_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Notice not found")
    return row


@api.get("/health/live")
def live():
    return {"status": "alive"}


@api.get("/health/ready")
def ready():
    with database() as db:
        db.execute("SELECT id FROM notices LIMIT 1").fetchone()
    return {"status": "ready"}


@api.get("/version")
def version():
    return {"version": VERSION, "db_pool_size": DB_POOL_SIZE}


async def app(scope, receive, send):
    if scope["type"] != "http":
        await api(scope, receive, send)
        return

    request_id = str(uuid4())
    timestamp = datetime.now(timezone.utc)
    started_at = perf_counter()
    status_code = None
    error_type = None

    async def send_with_id(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
            message = {**message, "headers": [
                *message.get("headers", ()), (b"x-request-id", request_id.encode("ascii")),
            ]}
        await send(message)

    try:
        await api(scope, receive, send_with_id)
    except Exception as error:
        error_type = type(error).__name__
        if status_code is None:
            response = JSONResponse({"detail": "Internal server error"}, status_code=500)
            await response(scope, receive, send_with_id)
    finally:
        route_path = getattr(scope.get("route"), "path", "<unmatched>")
        notice_id = scope.get("path_params", {}).get("notice_id")
        if (
            route_path == "/notices/{notice_id}"
            and isinstance(notice_id, str)
            and len(notice_id) <= 19
            and notice_id.isascii()
            and notice_id.isdecimal()
        ):
            route_path = f"/notices/{notice_id}"
        record = {
            "timestamp": timestamp.isoformat(timespec="milliseconds"),
            "request_id": request_id,
            "method": scope["method"],
            "path": route_path,
            "status_code": status_code,
            "duration_ms": round((perf_counter() - started_at) * 1000, 3),
        }
        if error_type is not None:
            record["error_type"] = error_type
        print(json.dumps(record), flush=True)
