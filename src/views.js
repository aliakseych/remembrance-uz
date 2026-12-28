// Templates are compiled at build time (scripts/build.mjs): Workers do not run code made at runtime.
import nunjucks from "nunjucks/browser/nunjucks-slim.js";
import { templates, assetVersion } from "./generated/templates.js";
import { HTML_LANG, LABELS, SLUG_OF } from "./i18n.js";
import { displayName } from "./people.js";
import { nameParts, personName, splitWords } from "./translit.js";

export const env = new nunjucks.Environment(new nunjucks.PrecompiledLoader(templates), {
  autoescape: true, trimBlocks: true, lstripBlocks: true,
});

for (const [name, value] of Object.entries({ asset_version: assetVersion, LABELS, SLUG_OF, HTML_LANG })) {
  env.addGlobal(name, value);
}

env.addFilter("fromjson", (s) => JSON.parse(s));
env.addFilter("ru_name", displayName);
env.addFilter("name_in", personName);
env.addFilter("name_parts", nameParts);
// '1943-05-09' as 09.05.1943, for tables.
env.addFilter("dotted", (value) => (value || "").split("-").reverse().join("."));
env.addFilter("year", (value) => (value || "?").slice(0, 4));
env.addFilter("compact", (list) => list.filter(Boolean));
env.addFilter("lines", (text) => text.split("\n").filter((line) => line.trim()));
env.addFilter("ids", (rows) => rows.map((r) => r.id).join(","));
env.addFilter("words", splitWords);
env.addFilter("entries", (object) => Object.entries(object));
// The name cut around the part the list is sorted by: [before, part, after].
env.addFilter("around", (name, part) => {
  const at = part ? name.indexOf(part) : -1;
  return at < 0 ? [name, "", ""] : [name.slice(0, at), part, name.slice(at + part.length)];
});

export const render = (name, context) => env.render(name, context);
