![Red carnations on granite behind the words "Xotira abadiy"](misc/images/hero.webp)

# Remembrance

A memorial website for people who gave their lives for the independence, peace and stability of Uzbekistan, in Russian, English and Uzbek.

## Run

```sh
cp .env.example .env   # set ADMIN_USERNAME and ADMIN_PASSWORD
docker compose up -d --build
```

The site opens at http://localhost:8200, the admin panel at http://localhost:8200/admin.

On a first visit `xotira-abadiy.uz` opens in Uzbek and `remembrance.uz` in Russian.

Researchers can read the published records through the open, read-only API under `/api/v1`, documented at `docs.xotira-abadiy.uz`, `docs.remembrance.uz` or `/api/docs`.

Or run the published image:

```sh
docker run -d -p 127.0.0.1:8200:8000 --env-file .env -v remembrance-data:/data ghcr.io/aliakseych/remembrance-uz:latest
```

| Variable | Use |
| --- | --- |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | required to open the admin panel |
| `SHOW_UNCLEARED_PHOTOS` | optional, `true` also shows photographs whose licence is unclear, default `false` |
| `COOKIE_SECURE` | keep `true` behind HTTPS, set `false` for plain `http://` |
| `SECRET_KEY` | optional, created in `/data` if empty |
| `PORT` | optional, local port for compose, default 8200 |

Records, uploaded scans and the session key live in the `/data` volume. Behind a reverse proxy, pass the original `Host` header, overwrite `X-Forwarded-For` with the visitor's address and set `FORWARDED_ALLOW_IPS` to the proxy's address (see `compose.yml`).

## Cloudflare Workers

The same application runs as a [Python Worker](https://developers.cloudflare.com/workers/languages/python/) in `cloudflare/`. One Durable Object holds the database and uploaded files in its SQLite storage; static files are served as Workers assets.

```sh
cd cloudflare
npm install
uv run pywrangler deploy
npx wrangler secret put ADMIN_USERNAME
npx wrangler secret put ADMIN_PASSWORD
npx wrangler secret put SECRET_KEY      # a long random string
```

The custom domains are listed in `cloudflare/wrangler.jsonc`. Differences from the Docker image: no `scripts.import_photos` (add photographs in the admin panel), a CSV import must stay under 2 MB, and backups are Cloudflare's [point-in-time recovery](https://developers.cloudflare.com/durable-objects/api/sqlite-storage-api/#pitr-point-in-time-recovery-api).

## Photographs of people

Photographs under a free licence (CC0, public domain, CC BY, CC BY-SA) are shown with their credit once the person is published. Others are shown only with `SHOW_UNCLEARED_PHOTOS=true`. Add, hide or delete one in the person's record in the admin panel, or import many:

```sh
docker compose run --rm -v "$PWD/temp-data/photos:/photos:ro" web python -m scripts.import_photos /photos --dry-run
```

Without `--dry-run` it writes. Each folder inside holds `manifest.csv` and its pictures; the script describes the columns. To take a photograph down, hide it: an import never brings a hidden one back, but it may bring back a deleted one.

## Test

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

## Credits

- Flower photographs, CC0: [Alexei, PxHere](https://pxhere.com/en/photo/1634887), rawpixel [6016624](https://www.rawpixel.com/image/6016624/photo-image-background-flower-public-domain), [5966588](https://www.rawpixel.com/image/5966588/pink-carnation-flowers), [5966323](https://www.rawpixel.com/image/5966323/yellow-carnation-flowers).
- President's portrait: Press Service of the President of the Republic of Uzbekistan / president.uz, via [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Shavkat_Mirziyoyev_official_portrait.jpg), [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- Fonts, SIL Open Font License: [Literata](app/static/fonts/OFL-Literata.txt) and Remembrance Display, a modified [Forum](app/static/fonts/OFL-Forum.txt).
- Region outlines: Natural Earth, public domain.
- API documentation: [Swagger UI](https://github.com/swagger-api/swagger-ui), [Apache 2.0](app/static/vendor/swagger-ui/LICENSE).
