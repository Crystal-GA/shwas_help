"""Request boundaries shared by the combined and standalone local APIs."""

import hashlib
import os
from email.message import Message

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse


def client_hash(request):
    # Proxy trust belongs to the ASGI server, which must validate the peer.
    # A raw forwarding header supplied by a caller is not a client identity.
    peer = request.client.host if request.client else "unknown"
    salt = os.environ.get("SHWAS_HASH_SALT", "shwas-community")
    return hashlib.sha256(f"{salt}:{peer}".encode()).hexdigest()[:32]


class RequestLimitsMiddleware:
    """Bound bytes before form parsing, including requests without Content-Length."""

    def __init__(self, app, default_limit=1024 * 1024):
        self.app = app
        self.default_limit = default_limit

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith(("/api/v2/operations", "/api/v2/alerts/subscriptions", "/api/v2/community/admin", "/api/v2/live-health")):
            original_send = send

            async def private_send(message):
                if message["type"] == "http.response.start":
                    headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                    message = {**message, "headers": [*headers, (b"cache-control", b"no-store")]}
                await original_send(message)

            send = private_send
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH", "DELETE"}:
            return await self.app(scope, receive, send)
        path = scope["path"]
        limit = self.default_limit
        if path == "/api/v2/community/reports":
            limit = 26 * 1024 * 1024
        elif path.startswith("/api/v2/community/reports/") and path.endswith("/resolve"):
            limit = 9 * 1024 * 1024
        for name, value in scope.get("headers", []):
            if name.lower() == b"content-length":
                try:
                    length = int(value)
                    if length < 0:
                        raise ValueError
                except ValueError:
                    return await JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)(scope, receive, send)
                if length > limit:
                    return await JSONResponse({"detail": "Upload is too large."}, status_code=413)(scope, receive, send)
            if name.lower() == b"content-type":
                header = Message()
                header["content-type"] = value.decode("latin-1")
                # Defense in depth for GHSA-g2cf-gvmv-xqv6, including older
                # local environments awaiting the dependency update.
                if header.get_content_type() == "multipart/form-data" and header.get_param("charset") is not None:
                    return await JSONResponse({"detail": "Multipart charset parameters are not supported."}, status_code=415)(scope, receive, send)
        consumed = 0

        async def bounded_receive():
            nonlocal consumed
            message = await receive()
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > limit:
                    raise HTTPException(413, "Upload is too large.")
            return message

        await self.app(scope, bounded_receive, send)
