// Small helpers shared by the routes.
import { HTTPException } from "hono/http-exception";
import { render } from "./views.js";

export const MEDIA_TYPES = { webp: "image/webp", jpg: "image/jpeg", png: "image/png", pdf: "application/pdf" };

export const html = (c, template, context, status = 200) => c.html(render(template, context), status);

export const fail = (status, message = "Not Found", headers) =>
  new HTTPException(status, { res: new Response(message, { status, headers }) });

export const notFound = () => fail(404);

// Path ids are positive whole numbers; anything else is a 404.
export function id(c, name) {
  const text = c.req.param(name);
  const value = Number(text);
  if (!/^\d+$/.test(text) || !Number.isSafeInteger(value) || value < 1) throw notFound();
  return value;
}

export const toInt = (value) => (typeof value === "string" && /^\d{1,9}$/.test(value) ? Number(value) : null);

export function textField(form, name) {
  const value = form.get(name);
  return typeof value === "string" ? value.replace(/\r\n/g, "\n").trim() : "";
}

// The url as templates use it.
export function requestView(c) {
  const url = new URL(c.req.url);
  return { url: { scheme: url.protocol.slice(0, -1), netloc: url.host, path: url.pathname } };
}

// The request's form, read only as far as `limit` allows.
export async function readForm(c, limit) {
  const tooLarge = () => fail(413, "Request is too large");
  if (Number(c.req.header("content-length") ?? 0) > limit) throw tooLarge();
  const chunks = [];
  let size = 0;
  for await (const chunk of c.req.raw.body ?? []) {
    size += chunk.byteLength;
    if (size > limit) throw tooLarge();
    chunks.push(chunk);
  }
  try {
    return await new Response(new Blob(chunks), {
      headers: { "content-type": c.req.header("content-type") ?? "application/x-www-form-urlencoded" },
    }).formData();
  } catch {
    throw fail(400, "Bad form");
  }
}

// A stored file.
export function fileResponse(c, path, { type, headers = {}, filename } = {}) {
  const content = c.env.files.read(path);
  if (!content) throw notFound();
  if (filename) headers["Content-Disposition"] = `inline; filename="${filename}"`;
  headers["Content-Type"] = type ?? MEDIA_TYPES[path.split(".").pop()] ?? "application/octet-stream";
  return c.body(content, 200, headers);
}
