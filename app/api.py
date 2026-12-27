"""Read-only open API for researchers: /api/v1, its OpenAPI schema and the page that renders it.

Only published records and only what the public pages show. Response models list every
field by name, so a new database column never appears here by itself."""
import json
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import people
from .domains import DOCS_HOSTS, api_title, host_name
from .i18n import SLUG_OF
from .web import Id, client_key, get_db, templates

REQUESTS_PER_MINUTE = 120
PAGE_SIZE = 50
MAX_PAGE_SIZE = 100

DESCRIPTION = f"""Read-only access to the published records of the memorial.

No key is needed. Each address may send {REQUESTS_PER_MINUTE} requests a minute. Requests from other
websites are allowed (CORS, without credentials). Texts are given in every language they were
entered in: `ru`, `en`, `uz_latn`, `uz_cyrl`, `uz_new`."""


class Text(BaseModel):
    ru: str | None = None
    en: str | None = None
    uz_latn: str | None = None
    uz_cyrl: str | None = None
    uz_new: str | None = None


class Reference(BaseModel):
    slug: str
    name: Text


class Count(Reference):
    people: int


class Category(Count):
    description: Text


class Photo(BaseModel):
    url: str
    license: str
    credit: str
    source_url: str


class PersonSummary(BaseModel):
    id: int
    name: Text
    rank: Text
    unit: Text
    birth: str | None
    death: str | None
    status: Literal["fallen", "veteran"]
    category: Reference
    region: Reference | None
    photo: Photo | None = Field(description="Only a photograph under a free licence")
    url: str


class PeoplePage(BaseModel):
    total: int
    page: int
    per_page: int
    pages: int
    items: list[PersonSummary]


class Source(BaseModel):
    title: str
    url: str


class Memorial(BaseModel):
    name: Text
    description: Text
    latitude: float | None
    longitude: float | None
    source_url: str


class Document(BaseModel):
    title: Text
    rights_note: str
    url: str


class Person(PersonSummary):
    cause: Text
    biography: Text
    flowers: int
    medals: list[Reference]
    memorials: list[Memorial]
    sources: list[Source]
    documents: list[Document]


class Year(BaseModel):
    year: str
    people: int


class Statistics(BaseModel):
    total: int
    fallen: int
    veterans: int
    by_category: list[Count]
    by_region: list[Count]
    without_region: int
    by_death_year: list[Year]
    without_death_year: int


class Error(BaseModel):
    detail: str


def limit_rate(request: Request) -> None:
    if not request.app.state.limiter.allow("api", client_key(request), REQUESTS_PER_MINUTE, 60):
        raise HTTPException(429, "Too many requests, try again in a minute", {"Retry-After": "60"})


router = APIRouter(prefix="/api/v1", tags=["Published records"], dependencies=[Depends(limit_rate)], default_response_class=JSONResponse,
                   responses={429: {"model": Error, "description": "Too many requests"}})
DB = Annotated[sqlite3.Connection, Depends(get_db)]


def _site(request: Request) -> str:
    """Address of the website itself, also when asked on a docs host."""
    netloc = request.url.netloc
    if host_name(netloc) in DOCS_HOSTS:
        netloc = netloc.partition(".")[2]
    return f"{request.url.scheme}://{netloc}"


def _page_url(request: Request) -> str:
    """Address of the public pages, in the language of this domain."""
    return f"{_site(request)}/{request.state.language or SLUG_OF['uz_latn']}"


def _summary(row: sqlite3.Row, url: str) -> dict:
    site = url.rpartition("/")[0]
    return {
        "id": row["id"], "name": json.loads(row["name"]), "rank": json.loads(row["rank"]),
        "unit": json.loads(row["unit"]), "birth": row["birth"], "death": row["death"], "status": row["status"],
        "category": {"slug": row["category_slug"], "name": json.loads(row["category_name"])},
        "region": row["region_slug"] and {"slug": row["region_slug"], "name": json.loads(row["region_name"])},
        "photo": {"url": f"{site}/photo/large/{row['photo_id']}.webp", "license": row["photo_license"],
                  "credit": row["photo_credit"], "source_url": row["photo_source"]} if row["photo_free"] else None,
        "url": f"{url}/person/{row['id']}",
    }


def _named(rows) -> list[dict]:
    return [{"slug": r["slug"], "name": json.loads(r["name"]), "people": r["n"]} for r in rows]


@router.get("/people", response_model=PeoplePage, summary="Search and list people")
def list_people(
        request: Request, db: DB,
        q: Annotated[str, Query(max_length=100, description="Words of a name, in any alphabet")] = "",
        category: Annotated[str, Query(max_length=100, description="Category slug")] = "",
        region: Annotated[str, Query(max_length=100, description="Region slug")] = "",
        medal: Annotated[str, Query(max_length=100, description="Medal slug")] = "",
        status: Literal["fallen", "veteran"] | None = None,
        year: Annotated[int | None, Query(ge=1800, le=2999, description="Year of death")] = None,
        page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
        per_page: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = PAGE_SIZE):
    ids, unknown = {}, False
    for name, table, slug in (("category", "categories", category), ("region", "regions", region),
                              ("medal", "medals", medal)):
        if slug:
            row = db.execute(f"SELECT id FROM {table} WHERE slug = ?", (slug,)).fetchone()
            unknown = unknown or not row
            ids[name] = row and row["id"]
    rows, total = ([], 0) if unknown else people.query(
        db, page=page, size=per_page, q=q.strip(), status=status or "", year=year and (str(year), str(year)), **ids)
    url = _page_url(request)
    return {"total": total, "page": page, "per_page": per_page, "pages": -(-total // per_page),
            "items": [_summary(r, url) for r in rows]}


@router.get("/people/{person_id}", response_model=Person, summary="One person",
            responses={404: {"model": Error, "description": "No published record with this id"}})
def get_person(request: Request, db: DB, person_id: Id):
    row = people.published(db, person_id)
    if not row:
        raise HTTPException(404, "Not found")
    url = _page_url(request)
    return _summary(row, url) | {
        "cause": json.loads(row["cause"]), "biography": json.loads(row["bio"]), "flowers": row["flowers"],
        "medals": [{"slug": m["slug"], "name": json.loads(m["name"])} for m in people.medals_of(db, person_id)],
        "memorials": [{"name": json.loads(m["name"]), "description": json.loads(m["description"]),
                       "latitude": m["lat"], "longitude": m["lon"], "source_url": m["source_url"]}
                      for m in people.memorials_of(db, person_id)],
        "sources": json.loads(row["sources"]),
        "documents": [{"title": json.loads(d["title"]), "rights_note": d["rights_note"],
                       "url": f"{url}/document/{d['id']}"} for d in people.documents_of(db, person_id)],
    }


@router.get("/categories", response_model=list[Category], summary="Categories")
def categories(db: DB):
    rows = people.counted(db, "categories", "active")
    return [c | {"description": json.loads(r["description"])} for c, r in zip(_named(rows), rows)]


@router.get("/regions", response_model=list[Count], summary="Regions")
def regions(db: DB):
    return _named(people.counted(db, "regions"))


@router.get("/medals", response_model=list[Count], summary="Medals and orders")
def medals(db: DB):
    return _named(people.counted(db, "medals"))


@router.get("/statistics", response_model=Statistics, summary="Totals by category, region and year")
def statistics(db: DB):
    s = people.statistics(db)
    return {
        "total": s["total"], "fallen": s["statuses"].get("fallen", 0), "veterans": s["statuses"].get("veteran", 0),
        "by_category": _named(s["by_category"]), "by_region": _named(s["by_region"]),
        "without_region": s["no_region"], "by_death_year": [{"year": y["year"], "people": y["n"]} for y in s["years"]],
        "without_death_year": s["no_year"],
    }


docs = APIRouter(prefix="/api", include_in_schema=False)
_schema = get_openapi(title="Open API", version="1.0.0", description=DESCRIPTION, routes=router.routes)


@docs.get("/openapi.json")
def openapi(request: Request):
    title = api_title(host_name(request.headers.get("host", "")))
    return JSONResponse(_schema | {"info": _schema["info"] | {"title": title}})


@docs.get("/docs")
def documentation(request: Request):
    """Swagger UI, served from our own static files."""
    return templates.TemplateResponse(request, "api_docs.html",
                                      {"title": api_title(host_name(request.headers.get("host", "")))})
