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
| `COOKIE_SECURE` | keep `true` behind HTTPS, set `false` for plain `http://` |
| `SECRET_KEY` | optional, created in `/data` if empty |
| `PORT` | optional, local port for compose, default 8200 |

Records, uploaded scans and the session key live in the `/data` volume. Behind a reverse proxy, pass the original `Host` header, overwrite `X-Forwarded-For` with the visitor's address and set `FORWARDED_ALLOW_IPS` to the proxy's address (see `compose.yml`).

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
