"""Bound incoming request bytes without buffering request bodies."""

from starlette.responses import JSONResponse


class _TooLarge(Exception):
    pass


class BodyLimit:
    def __init__(
        self, app, *, default: int, overrides=None, messages: dict[str, str] | None = None
    ):
        self.app = app
        self.default = default
        self.overrides = overrides or {}
        self.messages = messages or {}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            await self.app(scope, receive, send)
            return
        limit = self.overrides.get(scope["path"], self.default)
        detail = self.messages.get(scope["path"], "request body too large")
        response = JSONResponse({"detail": detail}, status_code=413)
        for name, value in scope.get("headers", []):
            if name.lower() == b"content-length":
                try:
                    length = int(value)
                except ValueError:
                    continue
                if length > limit:
                    await response(scope, receive, send)
                    return
        seen = 0
        response_started = False

        async def bounded_receive():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise _TooLarge
            return message

        async def track_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, bounded_receive, track_send)
        except _TooLarge:
            if not response_started:
                await response(scope, receive, send)
