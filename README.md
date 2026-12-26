# Remembrance

A memorial website for people who gave their lives for the independence, peace and stability of Uzbekistan. FastAPI, SQLite and server-rendered pages in one container.

The site is available in Russian, English and Uzbek in three scripts: old Latin, Cyrillic, and the new Latin alphabet of [Law ZRU-1184](https://lex.uz/ru/docs/8549958), in force from 22 April 2027.

## Run

```sh
cp .env.example .env   # set ADMIN_USERNAME and ADMIN_PASSWORD
docker compose up -d --build
```

The site opens at http://localhost:8200, the admin panel at http://localhost:8200/admin. For plain `http://` on your own machine set `COOKIE_SECURE=false`.

A prebuilt image of `main` is published as `ghcr.io/aliakseych/remembrance-uz:latest`.

Without Docker:

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
set -a; . ./.env; set +a
.venv/bin/uvicorn --factory app.main:create_app --port 8200 --no-access-log
```

Run a single process: rate limits are kept in memory.

## Data

Everything lives in the `/data` volume (`./data` without Docker): `memorial.db`, uploaded scans in `documents/` and the session key. Copy the database with `sqlite3 memorial.db ".backup copy.db"`, not as a plain file, while the site is running.

The first start creates the categories, regions, medals, the quotes from `seed/quotes.json` and the portrait shown next to them from `seed/portraits.json`. After that they are edited only in the admin panel, as are the page texts and interface strings. A database of an older version is upgraded at start; copy it first.

To preview the site with invented records marked TEST:

```sh
docker compose exec web python -m scripts.load_test_data            # add
docker compose exec web python -m scripts.load_test_data --remove   # delete
```

## Publishing rules

- Suggestions, messages and imported rows never appear on the site by themselves.
- A person is published only with at least one source. A cause of death, a sensitive category or veteran status also needs a legal basis with a note.
- Publishing a person, a scan or a message, and editing a published person, requires confirming that sensitive details were checked.
- Deleting a person can also delete the linked suggestions. Old values in the change history can be erased one entry at a time.
- Photographs of the people remembered here are not published. A portrait next to a quote shows only the author of the quote, with the photographer's credit and licence.
- Visitors can thank everyone at once or lay flowers for everyone; these messages go through the same review.
- Files are uploaded only by the administrator and are served as they are, so remove ID numbers and photo metadata first.
- The people list in the admin panel can set a legal basis, publish, unpublish or delete for every record found by the filters. Each action opens a review page first; records that may not be published stay drafts and are listed.
- Names are stored per language. Missing spellings are produced automatically and can be overridden.

Read [docs/legal.md](docs/legal.md) before a public launch. Fill in `operator.name` and `operator.contact` under «Тексты» in the admin panel.

## Behind a reverse proxy

Run the proxy on the same host and point it to `127.0.0.1:8200`. Serve the site over HTTPS, keep `COOKIE_SECURE=true`, pass the original `Host` header and overwrite `X-Forwarded-For` with the visitor's address:

```nginx
proxy_set_header Host $host;
proxy_set_header X-Forwarded-For $remote_addr;
```

The container sees such a proxy as the gateway of its network, `172.30.82.1`, and `compose.yml` trusts only that address. If you change the subnet or run the proxy in a container, change `FORWARDED_ALLOW_IPS` there too. With a wrong value all visitors share one rate limit. Never set it to `*`.

The site keeps no access log. If the proxy does, limit how long it is stored: it holds visitors' addresses and searched names.

## Tests

```sh
.venv/bin/python -m pytest
```

## Licences of bundled assets

Literata (text) and Remembrance Display, which is the Forum font, renamed as its licence requires, with the Uzbek letters ʻ and ʼ added: SIL Open Font License (`app/static/fonts/OFL-Literata.txt`, `app/static/fonts/OFL-Forum.txt`). President's portrait (`seed/president.jpg`): Press Service of the President of the Republic of Uzbekistan / president.uz, CC BY-SA 4.0, credit in `seed/portraits.json`. Region outlines: Natural Earth, public domain.

Flowers (`app/static/img/`) are CC0 photographs, no attribution required:

| File | Original | Changes |
| --- | --- | --- |
| `ledge*.webp` | [Alexei, PxHere 1634887](https://pxhere.com/en/photo/1634887) | toned, enlarged |
| `tribute*.webp` | [rawpixel 6016624](https://www.rawpixel.com/image/6016624/photo-image-background-flower-public-domain) | toned, enlarged |
| `carnation-1` to `-4.webp` | [rawpixel 5966588](https://www.rawpixel.com/image/5966588/pink-carnation-flowers) | cut out, pink made red, stems lengthened |
| `carnation-5` to `-7.webp` | [rawpixel 5966323](https://www.rawpixel.com/image/5966323/yellow-carnation-flowers) | cut out, yellow made red, stems lengthened |
| `field*.webp` | the same stems | composed into one picture |
| `granite.webp` | generated noise | |
