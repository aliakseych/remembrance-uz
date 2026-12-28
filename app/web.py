"""Shared pieces of the public and admin routers."""
import json
from pathlib import Path as FilePath
from typing import Annotated

from fastapi import Path, Request
from fastapi.responses import FileResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.datastructures import FormData, UploadFile

from . import i18n, people
from .db import connect
from .security import visitor_key
from .translit import name_parts, person_name

STATIC = FilePath(__file__).parent / "static"
# Cache-busting tag for the stylesheet, script and pictures.
# On Cloudflare the static files are not beside the code, so their tag is written at build time.
_VERSION_FILE = STATIC.parent / "asset_version.txt"
ASSET_VERSION = (_VERSION_FILE.read_text().strip() if _VERSION_FILE.exists()
                 else str(int(max(f.stat().st_mtime for f in STATIC.rglob("*.*")))))

templates = Jinja2Templates(FilePath(__file__).parent / "templates")
templates.env.trim_blocks = templates.env.lstrip_blocks = True
templates.env.globals.update(asset_version=ASSET_VERSION, LABELS=i18n.LABELS, SLUG_OF=i18n.SLUG_OF,
                             HTML_LANG=i18n.HTML_LANG)
templates.env.filters.update(fromjson=json.loads, ru_name=people.display_name, name_in=person_name, name_parts=name_parts)


def dotted(value: str | None) -> str:
    """'1943-05-09' as 09.05.1943, for tables."""
    return ".".join(reversed((value or "").split("-")))


templates.env.filters["dotted"] = dotted


MEDIA_TYPES = {".webp": "image/webp", ".jpg": "image/jpeg", ".png": "image/png", ".pdf": "application/pdf"}


def file_response(path, media_type: str | None = None, headers: dict | None = None, filename: str | None = None):
    """A stored file: from the data folder, or from the database (app/dofs.py)."""
    if isinstance(path, FilePath):
        return FileResponse(path, media_type=media_type, headers=headers, filename=filename,
                            content_disposition_type="inline")
    headers = dict(headers or {})
    if filename:
        headers["Content-Disposition"] = f'inline; filename="{filename}"'
    return Response(path.read_bytes(), media_type=media_type or MEDIA_TYPES.get(FilePath(path.name).suffix),
                    headers=headers)


def get_db(request: Request):
    db = connect(request.app.state.settings.db_path)
    try:
        yield db
    finally:
        db.close()


def client_key(request: Request) -> str:
    """The visitor's address; uvicorn takes it from X-Forwarded-For if FORWARDED_ALLOW_IPS trusts the proxy."""
    return visitor_key(request.client.host) if request.client else ""


# Path ids stay within SQLite's integer range; anything else is a 404.
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]


def text_field(form: FormData, name: str) -> str:
    value = form.get(name, "")
    return "" if isinstance(value, UploadFile) else value.replace("\r\n", "\n").strip()


def to_int(value: str | None) -> int | None:
    return int(value) if value and value.isascii() and value.isdigit() and len(value) < 10 else None
