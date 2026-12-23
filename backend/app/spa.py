"""Serve the built frontend from the API's own origin. The only place that registers a page route."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

DEFAULT_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

# Our own origin only; data:/blob: pictures, inline styles, and our own graph view in a frame.
PAGE_POLICY = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
    "frame-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
)


def resolve_spa() -> Path | None:
    return DEFAULT_DIST if (DEFAULT_DIST / "index.html").is_file() else None


def mount_spa(app: FastAPI, dist: Path) -> None:
    """`/`, `/app` and `/app/...` return the built index; `/assets` serves the bundle.

    Every other path keeps its normal (JSON) answer. Only index.html is ever sent by the
    fallback, never a path made from the request.
    """
    index = dist / "index.html"

    async def page() -> FileResponse:
        return FileResponse(
            index, headers={"Cache-Control": "no-cache", "Content-Security-Policy": PAGE_POLICY}
        )

    def fixed(path: Path, headers=None, media_type=None):
        async def send() -> FileResponse:
            return FileResponse(path, headers=headers, media_type=media_type)

        return send

    for path in ("/", "/app", "/app/{path:path}"):
        app.add_api_route(path, page, methods=["GET", "HEAD"], include_in_schema=False)
    for name, headers, media_type in (
        ("sw.js", {"Cache-Control": "no-cache"}, "text/javascript"),
        ("manifest.webmanifest", None, "application/manifest+json"),
    ):
        if (dist / name).is_file():
            app.add_api_route(
                f"/{name}",
                fixed(dist / name, headers, media_type),
                methods=["GET", "HEAD"],
                include_in_schema=False,
            )
    for folder in ("assets", "icons"):
        if (dist / folder).is_dir():
            app.mount(f"/{folder}", StaticFiles(directory=dist / folder), name=folder)
