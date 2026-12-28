import { SELF } from "cloudflare:test";
import { expect, test } from "vitest";

const BASE = "https://remembrance.uz";
const get = (path, init = {}) => SELF.fetch(new URL(path, BASE), { redirect: "manual", ...init });
const form = (data) => {
  const body = new FormData();
  for (const [key, value] of Object.entries(data)) for (const v of [value].flat()) body.append(key, v);
  return body;
};
const post = (path, data, headers = {}) => get(path, { method: "POST", body: form(data), headers });
const text = async (path, init) => (await get(path, init)).text();

async function signIn() {
  const response = await post("/admin/login", { username: "editor", password: "correct horse" });
  expect(response.status).toBe(303);
  const cookie = response.headers.get("set-cookie").split(";")[0];
  const csrf = /name="csrf" value="([^"]+)"/.exec(await text("/admin", { headers: { cookie } }))[1];
  return {
    cookie,
    get: (path) => get("/admin" + path, { headers: { cookie } }),
    post: (path, data = {}) => post("/admin" + path, { csrf, ...data }, { cookie }),
  };
}

async function newPerson(admin, fields = {}) {
  const response = await admin.post("/people/new", {
    "name.uz_latn": "Sinovov Oʻktam", status: "fallen", category_id: "1", sources: "Архив", ...fields });
  expect(response.status, await response.clone().text()).toBe(303);
  return Number(/people\/(\d+)/.exec(response.headers.get("location"))[1]);
}
const publish = (admin, id) => admin.post(`/people/${id}/state`, { state: "published", confirmed: "1" });

const PAGES = ["", "/people", "/photos", "/calendar", "/map", "/stories", "/thanks", "/stats", "/suggest", "/about", "/privacy"];

test("every public page opens in every language, with security headers", async () => {
  for (const lang of ["uz", "uz-cyrl", "uz-new", "ru", "en"]) {
    for (const page of PAGES) {
      const response = await get(`/${lang}${page}`);
      expect(response.status, `/${lang}${page}: ${await response.clone().text()}`).toBe(200);
      expect(response.headers.get("content-security-policy")).toContain("default-src 'none'");
    }
  }
  expect((await get("/ru/nothing")).status).toBe(404);
  expect(await text("/en/nothing")).toContain('class="empty"');
});

test("the domain picks the first language", async () => {
  expect((await get("/")).headers.get("location")).toBe("/ru");
  expect((await SELF.fetch("https://xotira-abadiy.uz/", { redirect: "manual" })).headers.get("location")).toBe("/uz");
});

test("the main page names the author", async () => {
  const home = await text("/ru");
  expect(home).toContain("https://t.me/megaplov");
  expect(home).toContain("linkedin.com/in/alexsayfi");
  expect(await text("/ru/people")).not.toContain("megaplov");
});

test("the admin panel needs the password and a token", async () => {
  expect((await get("/admin")).headers.get("location")).toBe("/admin/login");
  expect((await post("/admin/login", { username: "editor", password: "wrong" })).status).toBe(401);
  const admin = await signIn();
  expect((await admin.post("/people/new", { csrf: "forged" })).status).toBe(403);
  expect((await post("/admin/login", { username: "a", password: "b" }, { origin: "https://evil.example" })).status).toBe(403);
  for (const path of ["", "/people", "/people/new", "/import", "/texts", "/texts/about.text", "/suggestions", "/messages",
    "/lists/categories", "/lists/regions/1", "/lists/portraits/1", "/lists/quotes/new", "/import/template.csv"]) {
    const response = await admin.get(path);
    expect(response.status, `${path}: ${await response.clone().text()}`).toBe(200);
  }
});

test("a record is published, found in any alphabet, shown and served by the API", async () => {
  const admin = await signIn();
  const id = await newPerson(admin, { "bio.ru": "Первый абзац.\nВторой абзац.", death: "09.05.1943", region_id: "1", legal_note: "SECRET-LEGAL" });
  expect((await get(`/ru/person/${id}`)).status).toBe(404);
  expect((await publish(admin, id)).status).toBe(303);
  const page = await text(`/ru/person/${id}`);
  expect(page).toContain("Синовов Ўктам".replace("Ў", "У"));
  expect(page).toContain("Второй абзац.");
  for (const q of ["синовов", "Sinovov", "oktam", "Ўктам"]) {
    expect(await text(`/ru/people?q=${encodeURIComponent(q)}`), q).toContain(`/ru/person/${id}`);
  }
  expect(await text("/ru/people?q=" + encodeURIComponent("я".repeat(90)))).not.toContain(`/ru/person/${id}`);
  for (const query of ["view=table", "sort=first", "sort=patronymic&view=table", "status=fallen&year=1943", "rank=x"]) {
    expect((await get(`/uz/people?${query}`)).status, query).toBe(200);
  }
  expect((await get("/ru/calendar?month=5&day=9")).status).toBe(200);
  expect(await text("/ru/stats")).toContain("1943");
  const api = await (await get("/api/v1/people")).json();
  expect(api.items.map((p) => p.id)).toContain(id);
  const one = await get(`/api/v1/people/${id}`);
  expect(one.headers.get("access-control-allow-origin")).toBe("*");
  expect(await one.text()).not.toContain("SECRET-LEGAL");
  expect((await get("/api/v1/people?per_page=500")).status).toBe(422);
  expect((await admin.get(`/people/${id}`)).status).toBe(200);
  expect((await admin.get("/people?verification=published")).status).toBe(200);
});

test("an edit that would break a published record is rolled back", async () => {
  const admin = await signIn();
  const id = await newPerson(admin, { "name.uz_latn": "Qaytarilgan Odam" });
  await publish(admin, id);
  const response = await admin.post(`/people/${id}`, {
    "name.uz_latn": "Boshqa Ism", status: "fallen", category_id: "1", sources: "", confirmed: "1" });
  expect(response.status).toBe(422);
  expect(await text(`/uz/person/${id}`)).toContain("Qaytarilgan Odam");
});

test("flowers, messages, suggestions", async () => {
  const headers = { "cf-connecting-ip": "203.0.113.7" };
  const first = await post("/ru/flower", {}, headers);
  expect(first.headers.get("location")).toBe("/ru?done=flower#flowers");
  expect((await post("/ru/flower", {}, headers)).headers.get("location")).toBe("/ru?done=flower_already#flowers");
  expect((await post("/ru/thanks", { author: "A", text: "Спасибо", consent: "1" }, headers)).status).toBe(303);
  expect((await post("/ru/thanks", {}, headers)).status).toBe(422);
  expect((await post("/ru/suggest", { name: "Синовов Олим", category: "1", status: "fallen", sources: "Архив",
    submitter: "B", contact: "C", relation: "D", consent: "1" }, headers)).status).toBe(303);
  const admin = await signIn();
  expect(await (await admin.get("/messages")).text()).toContain("Спасибо");
  const list = await (await admin.get("/suggestions")).text();
  const suggestion = /\/admin\/suggestions\/(\d+)/.exec(list)[1];
  const approved = await admin.post(`/suggestions/${suggestion}`, { action: "approve" });
  expect(approved.headers.get("location")).toMatch(/people\/\d+\?done=created/);
});

test("CSV import checks first, then adds drafts", async () => {
  const admin = await signIn();
  const file = new File(['name_ru;category;birth;sources\r\n"Импортов Иван";military;1920;Архив\r\n;military;;\r\n'], "p.csv");
  const preview = await (await admin.post("/import", { file })).text();
  expect(preview).toContain("Готовы к импорту: 1. С ошибками: 1.");
  const batch = /action="\/admin\/import\/([^"]+)"/.exec(preview)[1];
  expect((await admin.post(`/import/${batch}`)).status).toBe(303);
  expect(await (await admin.get("/people?q=" + encodeURIComponent("Импортов"))).text()).toContain("Импортов Иван");
});

test("bulk actions work on more records than a statement takes parameters", async () => {
  const admin = await signIn();
  const letters = "abdfgmnprst";
  const rows = Array.from({ length: 120 }, (_, i) => `Kopov ${letters[i % 11]}${letters[Math.floor(i / 11)]}on,military,Arxiv`).join("\n");
  const preview = await (await admin.post("/import", { file: new File([`name_uz_latn,category,sources\n${rows}\n`], "m.csv") })).text();
  await admin.post(`/import/${/action="\/admin\/import\/([^"]+)"/.exec(preview)[1]}`);
  const review = await (await admin.post("/people/bulk/review", { action: "published", scope: "all", q: "Kopov" })).text();
  const ids = /name="id" value="([\d,]+)"/.exec(review)[1];
  expect(ids.split(",")).toHaveLength(120);
  expect((await admin.post("/people/bulk", { action: "published", id: ids, confirmed: "1" })).status).toBe(303);
  expect(await text("/uz/people?q=Kopov&view=table&p=2")).toContain("Kopov");
});

const PNG = Uint8Array.from(atob(
  "iVBORw0KGgoAAAANSUhEUgAAAHgAAACWCAIAAACaSNt3AAABYUlEQVR4nO3QQRHAIADAMEDXlCAMvVOx8liioNd59jP43rod8BdGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6YnTE6IjREaMjRkeMjhgdMTpidMToiNERoyNGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6YnTE6IjREaMjRkeMjhgdMTpidMToiNERoyNGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6YnTE6IjREaMjRkeMjhgdMTpidMToiNERoyNGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6YnTE6IjREaMjRkeMjhgdMTpidMToiNERoyNGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6YnTE6IjREaMjRkeMjhgdMTpidMToiNERoyNGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6YnTE6IjREaMjRkeMjhgdMTpidMToiNERoyNGR4yOGB0xOvICuOACWI9qiWAAAAAASUVORK5CYII="),
  (c) => c.charCodeAt(0));

test("documents and photographs are stored, served and removed", async () => {
  const admin = await signIn();
  const id = await newPerson(admin, { "name.uz_latn": "Suratli Odam" });
  await publish(admin, id);
  const file = new File([PNG], "a.png", { type: "image/png" });
  expect((await admin.post(`/people/${id}/documents`, { "title.ru": "Скан", rights_note: "x", file, confirmed: "1" })).status).toBe(303);
  const documentId = /\/admin\/documents\/(\d+)/.exec(await (await admin.get(`/people/${id}`)).text())[1];
  expect((await get(`/ru/document/${documentId}`)).status).toBe(404);
  await admin.post(`/documents/${documentId}`, { action: "publish", confirmed: "1" });
  const served = await get(`/ru/document/${documentId}`);
  expect(new Uint8Array(await served.arrayBuffer())).toEqual(PNG);

  const uploaded = await admin.post(`/people/${id}/photo`, {
    action: "upload", file, credit: "Семья", license: "CC0", source_url: "", confirmed: "1" });
  expect(uploaded.status, /<div class="notice[^>]*>([\s\S]*?)<\/div>/.exec(await uploaded.clone().text())?.[1]).toBe(303);
  const photo = /\/photo\/large\/(\d+)\.webp/.exec(await text(`/ru/person/${id}`))[1];
  for (const size of ["small", "medium", "large"]) {
    expect((await get(`/photo/${size}/${photo}.webp`)).headers.get("content-type")).toBe("image/webp");
  }
  expect((await (await get("/ru/photos.json")).json()).length).toBe(1);
  expect((await get(`/ru/photos/${id}`)).status).toBe(200);
  expect((await get("/ru/photos")).status).toBe(200);
  expect((await admin.post(`/people/${id}/delete`)).status).toBe(303);
  expect((await get(`/photo/large/${photo}.webp`)).status).toBe(404);
});

test("lists and texts can be edited", async () => {
  const admin = await signIn();
  expect((await admin.post("/lists/medals/new", { "name.ru": "Медаль", slug: "test-medal", sort: "9" })).status).toBe(303);
  expect(await (await admin.post("/lists/medals/new", { "name.ru": "Медаль", slug: "test-medal" })).text()).toContain("Такой код уже есть.");
  expect(await (await admin.post("/lists/categories/1/delete")).text()).toContain("Нельзя удалить");
  expect((await admin.post("/texts/operator.name", { "value.ru": "Оператор" })).status).toBe(303);
  expect(await text("/ru/privacy")).toContain("Оператор");
});

test("the portrait of the seed, the docs host and health", async () => {
  expect((await get("/ru/portrait/1")).headers.get("content-type")).toBe("image/jpeg");
  const docs = await SELF.fetch("https://docs.remembrance.uz/");
  expect(await docs.text()).toContain("swagger-ui");
  expect((await SELF.fetch("https://docs.remembrance.uz/ru")).status).toBe(404);
  expect((await (await get("/api/openapi.json")).json()).info.title).toBe("Remembrance — Open API");
  expect((await get("/healthz")).status).toBe(200);
});
