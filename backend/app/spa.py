"""Serve the built frontend from the API's own origin. The only place that registers a page route."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

DEFAULT_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def resolve_spa() -> Path | None:
    return DEFAULT_DIST if (DEFAULT_DIST / "index.html").is_file() else None


def mount_spa(app: FastAPI, dist: Path) -> None:
    """`/`, `/app` and `/app/...` return the built index; `/assets` serves the bundle.

    Every other path keeps its normal (JSON) answer. Only index.html is ever sent by the
    fallback, never a path made from the request.
    """
    index = dist / "index.html"

    async def page() -> FileResponse:
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    for path in ("/", "/app", "/app/{path:path}"):
        app.add_api_route(path, page, methods=["GET", "HEAD"], include_in_schema=False)
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
