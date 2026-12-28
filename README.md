![Red carnations on granite behind the words "Xotira abadiy"](misc/images/hero.webp)

# Remembrance

A memorial website for people who gave their lives for the independence, peace and stability of Uzbekistan, in Russian, English and Uzbek.

## Run

The site is a [Cloudflare Worker](https://developers.cloudflare.com/workers/) written in JavaScript. One [Durable Object](https://developers.cloudflare.com/durable-objects/) holds the database and the uploaded files in its SQLite storage, [Cloudflare Images](https://developers.cloudflare.com/images/optimization/binding/) resizes photographs, and static files are served as Workers assets.

```sh
npm install
cp .dev.vars.example .dev.vars   # set ADMIN_USERNAME, ADMIN_PASSWORD, SECRET_KEY
npm run dev
```

The site opens at http://localhost:8787, the admin panel at `/admin`. Locally, photographs stay in colour: the image simulator only resizes.

On a first visit `xotira-abadiy.uz` opens in Uzbek and `remembrance.uz` in Russian. Researchers can read the published records through the open, read-only API under `/api/v1`, documented at `docs.xotira-abadiy.uz`, `docs.remembrance.uz` or `/api/docs`.

## Deploy

```sh
npm run deploy
npx wrangler secret put ADMIN_USERNAME
npx wrangler secret put ADMIN_PASSWORD
npx wrangler secret put SECRET_KEY      # a long random string
```

The custom domains are listed in `wrangler.jsonc`; their zones must be in the same Cloudflare account.

| Secret or variable | Use |
| --- | --- |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `SECRET_KEY` | required to open the admin panel; a new password signs everyone out |
| `SHOW_UNCLEARED_PHOTOS` | optional, `true` also shows photographs whose licence is unclear |
| `COOKIE_SECURE` | keep unset in production, `false` for plain `http://` |

Backups are Cloudflare's [point-in-time recovery](https://developers.cloudflare.com/durable-objects/api/sqlite-storage-api/#pitr-point-in-time-recovery-api), 30 days back. A CSV import must stay under 1.9 MB.

## Photographs of people

Photographs under a free licence (CC0, public domain, CC BY, CC BY-SA) are shown with their credit once the person is published. Others are shown only with `SHOW_UNCLEARED_PHOTOS=true`. Add, hide or delete one in the person's record in the admin panel.

## Test

```sh
npm test
```

The tests run inside the Workers runtime.

## Credits

- Flower photographs, CC0: [Alexei, PxHere](https://pxhere.com/en/photo/1634887), rawpixel [6016624](https://www.rawpixel.com/image/6016624/photo-image-background-flower-public-domain), [5966588](https://www.rawpixel.com/image/5966588/pink-carnation-flowers), [5966323](https://www.rawpixel.com/image/5966323/yellow-carnation-flowers).
- President's portrait: Press Service of the President of the Republic of Uzbekistan / president.uz, via [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Shavkat_Mirziyoyev_official_portrait.jpg), [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- Fonts, SIL Open Font License: [Literata](public/static/fonts/OFL-Literata.txt) and Remembrance Display, a modified [Forum](public/static/fonts/OFL-Forum.txt).
- Region outlines: Natural Earth, public domain.
- API documentation: [Swagger UI](https://github.com/swagger-api/swagger-ui), [Apache 2.0](public/static/vendor/swagger-ui/LICENSE).
