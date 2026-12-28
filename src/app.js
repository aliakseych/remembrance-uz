// The application: request guards and routes. It runs inside the Durable Object.
import { Hono } from "hono";
import { getCookie } from "hono/cookie";
import { HTTPException } from "hono/http-exception";
import { DOCS_HOSTS, SITE_LANGUAGE } from "./domains.js";
import { html, requestView } from "./http.js";
import { SLUGS, preferredSlug, translator } from "./i18n.js";
import { router as admin } from "./routes/admin.js";
import { router as api } from "./routes/api.js";
import { router as site } from "./routes/public.js";

const SECURITY_HEADERS = {
  "content-security-policy": "default-src 'none'; style-src 'self'; script-src 'self'; font-src 'self';" +
    " img-src 'self' data:; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
  "x-content-type-options": "nosniff",
  "referrer-policy": "strict-origin-when-cross-origin",
  "permissions-policy": "camera=(), microphone=(), geolocation=()",
  "cross-origin-opener-policy": "same-origin",
  "cross-origin-resource-policy": "same-origin",
  "strict-transport-security": "max-age=31536000",
};
// The open data may be read by scripts of any website, never with credentials.
const OPEN_HEADERS = { "cross-origin-resource-policy": "cross-origin", "access-control-allow-origin": "*" };

const app = new Hono({ strict: false });

app.use("*", async (c, next) => {
  c.set("language", c.env.language);
  await next();
});

// Browsers always send Origin with cross-site POSTs. Scripts without it carry no visitor's
// cookies, so they are not a forgery risk.
function sameOrigin(request) {
  const site = request.headers.get("sec-fetch-site") ?? "same-origin";
  if (site !== "same-origin" && site !== "none") return false;
  const origin = request.headers.get("origin");
  if (origin === null) return true;
  return URL.canParse(origin) && new URL(origin).host === new URL(request.url).host;
}

function pageError(c, status) {
  const path = new URL(c.req.url).pathname.split("/");
  if (status !== 404 || ["static", "admin"].includes(path[1])) return null;
  const slug = Object.hasOwn(SLUGS, path[1]) ? path[1]
    : preferredSlug(getCookie(c, "lang"), c.req.header("accept-language"), c.var.language);
  return html(c, "404.njk", {
    t: translator(c.env.db, SLUGS[slug]), rest: "", query: "", section: "", request: requestView(c) }, 404);
}

app.get("/healthz", (c) => {
  c.env.db.get("SELECT 1 FROM people LIMIT 1");
  return c.json({ status: "ok" });
});
app.get("/robots.txt", (c) => c.text("User-agent: *\nDisallow: /admin\n"));
app.route("/admin", admin);
app.route("/api", api);
app.route("/", site);

app.notFound((c) => {
  if (c.req.path.startsWith("/api/")) return c.json({ detail: "Not Found" }, 404);
  return pageError(c, 404) ?? c.text("Not Found", 404);
});

app.onError((e, c) => {
  if (e instanceof HTTPException) return pageError(c, e.status) ?? e.getResponse();
  console.error("Unhandled error", e);
  return c.text("Internal server error", 500);
});

// One request, with the headers every answer carries.
export async function handle(request, env, ctx) {
  const url = new URL(request.url);
  const docsHost = DOCS_HOSTS.has(url.hostname);
  if (docsHost && url.pathname === "/") {
    url.pathname = "/api/docs";
    request = new Request(url, request);
  }
  const path = url.pathname;
  const isAdmin = path === "/admin" || path.startsWith("/admin/");
  const openData = path.startsWith("/api/v1/") || path === "/api/openapi.json";
  const language = SITE_LANGUAGE[docsHost ? url.hostname.slice("docs.".length) : url.hostname];

  let response;
  if (docsHost && !path.startsWith("/api/") && !path.startsWith("/static/") && path !== "/healthz" && path !== "/robots.txt") {
    // A docs host serves the documentation, the API it describes and nothing else.
    response = new Response("Not Found", { status: 404 });
  } else if (openData && request.method === "OPTIONS") {
    response = new Response(null, { status: 204, headers: {
      "Access-Control-Allow-Methods": "GET", "Access-Control-Allow-Headers": "*", "Access-Control-Max-Age": "86400" } });
  } else if (!["GET", "HEAD"].includes(request.method) && !sameOrigin(request)) {
    response = new Response("Cross-site request refused", { status: 403 });
  } else {
    response = await app.fetch(request, { ...env, language }, ctx);
  }

  response = new Response(response.body, response);
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) response.headers.set(name, value);
  if (openData) for (const [name, value] of Object.entries(OPEN_HEADERS)) response.headers.set(name, value);
  if (isAdmin) response.headers.set("cache-control", "no-store");
  return response;
}
