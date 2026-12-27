"""Rate limits, request guards, admin session and anonymous flowers."""
import hashlib
import hmac
import ipaddress
import logging
import secrets
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from itsdangerous import BadSignature, URLSafeTimedSerializer
from starlette.responses import PlainTextResponse, Response

from .config import Settings
from .domains import DOCS_HOSTS, SITE_LANGUAGE, host_name

TASHKENT = timezone(timedelta(hours=5))
log = logging.getLogger("uvicorn.error")
SESSION_COOKIE = "admin_session"
SESSION_SECONDS = 8 * 3600
PUBLIC_BODY_LIMIT = 64 * 1024
ADMIN_BODY_LIMIT = 16 * 1024 * 1024


def today():
    return datetime.now(TASHKENT).date()


def visitor_key(address: str) -> str:
    """One visitor for limits and flowers. An IPv6 subscriber owns a whole /64."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6:
        return str(ip.ipv4_mapped or ipaddress.ip_network((ip, 64), strict=False))
    return address


class RateLimiter:
    """Sliding window in memory. Enough for the single process this site runs in."""

    def __init__(self):
        self._hits: dict[tuple, deque] = {}
        self._lock = threading.Lock()

    def prune(self) -> None:
        """Forget addresses not seen for an hour, the longest window in use."""
        oldest = time.monotonic() - 3600
        with self._lock:
            self._hits = {k: v for k, v in self._hits.items() if v and v[-1] > oldest}

    def allow(self, bucket: str, client: str, limit: int, seconds: int) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault((bucket, client), deque())
            while hits and hits[0] <= now - seconds:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True


class Guard:
    """ASGI middleware: body size limit, same-origin POSTs, security headers."""

    def __init__(self, app, secure: bool):
        self.app = app
        self.headers = [
            (b"content-security-policy", b"default-src 'none'; style-src 'self'; script-src 'self'; font-src 'self';"
             b" img-src 'self' data:; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"),
            (b"x-content-type-options", b"nosniff"),
            (b"referrer-policy", b"strict-origin-when-cross-origin"),
            (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
            (b"cross-origin-opener-policy", b"same-origin"),
            (b"cross-origin-resource-policy", b"same-origin"),
        ]
        if secure:
            self.headers.append((b"strict-transport-security", b"max-age=31536000"))
        # The open data may be read by scripts of any website, never with credentials.
        self.open_headers = [(k, b"cross-origin" if k == b"cross-origin-resource-policy" else v)
                             for k, v in self.headers] + [(b"access-control-allow-origin", b"*")]

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        host = host_name(headers.get(b"host", b"").decode("latin-1"))
        docs_host = host in DOCS_HOSTS
        if docs_host and scope["path"] == "/":
            scope = scope | {"path": "/api/docs", "raw_path": b"/api/docs"}
        path = scope["path"]
        scope.setdefault("state", {})["language"] = SITE_LANGUAGE.get(host.removeprefix("docs.") if docs_host else host)
        admin = path.startswith("/admin")
        open_data = path.startswith("/api/v1/") or path == "/api/openapi.json"
        started = False

        async def send_with_headers(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                extra = self.open_headers if open_data else self.headers
                if admin:
                    extra = [*extra, (b"cache-control", b"no-store")]
                message = message | {"headers": [*message["headers"], *extra]}
            await send(message)

        # A docs host serves the documentation, the API it describes and nothing else.
        if docs_host and not path.startswith(("/api/", "/static/")) and path not in ("/healthz", "/robots.txt"):
            return await PlainTextResponse("Not Found", 404)(scope, receive, send_with_headers)
        if open_data and scope["method"] == "OPTIONS":
            preflight = Response(status_code=204, headers={"Access-Control-Allow-Methods": "GET",
                                                           "Access-Control-Allow-Headers": "*",
                                                           "Access-Control-Max-Age": "86400"})
            return await preflight(scope, receive, send_with_headers)
        if scope["method"] not in ("GET", "HEAD") and not _same_origin(headers):
            return await PlainTextResponse("Cross-site request refused", 403)(scope, receive, send_with_headers)

        signing_in = scope["path"].rstrip("/") == "/admin/login"
        limit = ADMIN_BODY_LIMIT if admin and not signing_in else PUBLIC_BODY_LIMIT
        too_large = PlainTextResponse("Request is too large", 413)
        declared = headers.get(b"content-length", b"0")
        if not declared.isdigit() or int(declared) > limit:
            return await too_large(scope, receive, send_with_headers)
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise _TooLarge
            return message

        try:
            await self.app(scope, limited_receive, send_with_headers)
        except _TooLarge:
            if not started:
                await too_large(scope, receive, send_with_headers)
        except Exception:
            # Starlette's own handler sits outside this middleware and would omit the headers.
            log.exception("Unhandled error in %s", scope["method"])
            if started:
                raise
            await PlainTextResponse("Internal server error", 500)(scope, receive, send_with_headers)


class _TooLarge(Exception):
    pass


def _same_origin(headers: dict) -> bool:
    """Browsers always send Origin with cross-site POSTs. Scripts without it carry no
    visitor's cookies, so they are not a forgery risk."""
    if headers.get(b"sec-fetch-site", b"same-origin") not in (b"same-origin", b"none"):
        return False
    origin = headers.get(b"origin")
    return origin is None or urlsplit(origin.decode("latin-1")).netloc == headers.get(b"host", b"").decode("latin-1")


class AdminAuth:
    def __init__(self, settings: Settings):
        self.settings = settings
        # A new password makes old sessions invalid.
        self._signer = URLSafeTimedSerializer(settings.secret_key + settings.admin_password, salt="admin-session")

    def check(self, username: str, password: str) -> bool:
        if not self.settings.admin_enabled:
            return False
        ok_user = hmac.compare_digest(username.encode(), self.settings.admin_username.encode())
        ok_password = hmac.compare_digest(password.encode(), self.settings.admin_password.encode())
        return ok_user and ok_password

    def new_session(self, db: sqlite3.Connection) -> str:
        """Cookie for a new session. The database keeps a hash, so that signing out revokes it."""
        token = secrets.token_urlsafe(32)
        with db:
            db.execute("INSERT INTO admin_sessions (token_hash) VALUES (?)", (_hash(token),))
        return self._signer.dumps(token)

    def end_session(self, db: sqlite3.Connection, token: str) -> None:
        with db:
            db.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (_hash(token),))

    def csrf_token(self, db: sqlite3.Connection, cookie: str | None) -> str | None:
        """The CSRF token of a valid session, None if there is no valid session."""
        if not cookie or not self.settings.admin_enabled:
            return None
        try:
            token = self._signer.loads(cookie, max_age=SESSION_SECONDS)
        except BadSignature:
            return None
        known = db.execute("SELECT 1 FROM admin_sessions WHERE token_hash = ?", (_hash(token),)).fetchone()
        return token if known else None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def purge(db: sqlite3.Connection) -> None:
    """Delete personal data that has outlived its purpose. Runs at startup and every hour."""
    with db:
        _purge_flowers(db, today().isoformat())
        db.execute("DELETE FROM imports WHERE created_at < datetime('now', '-1 day')")
        db.execute("DELETE FROM admin_sessions WHERE created_at < datetime('now', ?)", (f"-{SESSION_SECONDS} seconds",))


def _purge_flowers(db: sqlite3.Connection, day: str) -> None:
    db.execute("DELETE FROM flower_salt WHERE day <> ?", (day,))
    for table in ("flower_visits", "common_flower_visits"):
        db.execute(f"DELETE FROM {table} WHERE NOT EXISTS (SELECT 1 FROM flower_salt)")


def lay_flower(db: sqlite3.Connection, person_id: int | None, visitor: str) -> bool:
    """Count one flower per visitor, person and day; False if already laid today.
    Without a person the flower is for everyone."""
    day = today().isoformat()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT salt FROM flower_salt WHERE day = ?", (day,)).fetchone()
        salt = row[0] if row else secrets.token_bytes(32)
        if not row:
            _purge_flowers(db, day)
            db.execute("INSERT INTO flower_salt VALUES (?, ?)", (day, salt))
        digest = hmac.new(salt, visitor.encode(), hashlib.sha256).hexdigest()
        if person_id is None:
            added = db.execute("INSERT OR IGNORE INTO common_flower_visits VALUES (?)", (digest,)).rowcount
            if added:
                db.execute("INSERT INTO common_flowers VALUES (?, 1) ON CONFLICT (day) DO UPDATE SET n = n + 1", (day,))
        else:
            added = db.execute("INSERT OR IGNORE INTO flower_visits VALUES (?, ?)", (person_id, digest)).rowcount
            if added:
                db.execute("UPDATE people SET flowers = flowers + 1 WHERE id = ?", (person_id,))
    return bool(added)
