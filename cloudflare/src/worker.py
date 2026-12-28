"""The site on Cloudflare: a Python Worker that hands every request to one Durable Object.

The object holds the database and uploaded files in its SQLite storage and runs the same
application as the Docker image. One object, so that rate limits in memory hold, as with
the single process there."""
import time

import anyio.to_thread
import asgi
from js import Object
from pyodide.ffi import create_proxy, jsnull, to_js
from workers import DurableObject, WorkerEntrypoint

from app import db as database
from app.config import ROOT, Settings
from app.dofs import StorePath
from app.dosql import Connection
from app.main import create_app
from app.security import purge

HOUR = 3600 * 1000


async def _run_inline(func, *args, **_):
    """Workers have no threads: what Starlette would run in one runs here."""
    return func(*args)


anyio.to_thread.run_sync = _run_inline


def _to_sql(value):
    if value is None:
        return jsnull
    if isinstance(value, int) and abs(value) > 2**53:
        return float(value)
    if isinstance(value, (bytes, bytearray)):
        return to_js(value).slice().buffer
    return value


def _from_sql(value):
    if value is None or value is jsnull:
        return None
    if hasattr(value, "byteLength"):
        from js import Uint8Array

        return Uint8Array.new(value).to_bytes()
    return value


class _Storage:
    """The two functions app/dosql.py needs, over the object's storage."""

    def __init__(self, storage):
        self.storage = storage

    def run(self, sql, params=()):
        cursor = self.storage.sql.exec(sql, *map(_to_sql, params))
        rows = [[_from_sql(v) for v in row] for row in cursor.raw().toArray().to_py()]
        return list(cursor.columnNames.to_py()), rows

    def transaction(self, fn):
        result, failure = [None], [None]

        def body(*_):
            try:
                result[0] = fn()
            except BaseException as e:
                failure[0] = e
                raise  # rolls back

        proxy = create_proxy(body)
        try:
            self.storage.transactionSync(proxy)
        except Exception:
            if failure[0] is None:
                raise
        finally:
            proxy.destroy()
        if failure[0] is not None:
            raise failure[0]
        return result[0]


class _Visitor:
    """The visitor's address, which Cloudflare gives in a header."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            address = dict(scope["headers"]).get(b"cf-connecting-ip", b"").decode("latin-1")
            if address:
                scope = scope | {"client": (address, 0)}
        await self.app(scope, receive, send)


class Memorial(DurableObject):
    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        # The JavaScript storage itself, without the SDK's conversions.
        self.storage = getattr(ctx, "_ctx", ctx).storage
        storage = _Storage(self.storage)

        def connect():
            return Connection(storage.run, storage.transaction)

        database.backend = connect

        def setting(name, default=""):
            return str(getattr(env, name, None) or default)

        settings = Settings(
            data_dir=StorePath(connect),
            secret_key=setting("SECRET_KEY"),
            admin_username=setting("ADMIN_USERNAME"),
            admin_password=setting("ADMIN_PASSWORD"),
            show_uncleared_photos=setting("SHOW_UNCLEARED_PHOTOS").lower() == "true",
            seed_dir=ROOT / "seed",
        )
        if not settings.secret_key:
            raise RuntimeError("The SECRET_KEY secret is not set")
        self.app = _Visitor(create_app(settings))
        self.purged = 0.0

    async def fetch(self, request):
        # The hourly clean-up of the server is an alarm here, set by the first request.
        if time.time() - self.purged > 3600:
            self.purged = time.time()
            purge(database.connect(None))
            await self.storage.setAlarm(int(time.time() * 1000) + HOUR)
        return await asgi.fetch(self.app, request, self.env)

    async def alarm(self, *_):
        purge(database.connect(None))
        await self.storage.setAlarm(int(time.time() * 1000) + HOUR)


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        stub = self.env.MEMORIAL.getByName("main")
        return await stub.fetch(getattr(request, "js_object", request))
