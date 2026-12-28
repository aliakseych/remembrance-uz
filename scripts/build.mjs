// Compile the templates, tag the static files and carry the seed files into the code.
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import nunjucks from "nunjucks";

const files = (dir) => readdirSync(dir, { withFileTypes: true, recursive: true })
  .filter((f) => f.isFile()).map((f) => join(f.parentPath, f.name)).sort();

const env = new nunjucks.Environment([], { autoescape: true, trimBlocks: true, lstripBlocks: true });
const compiled = files("templates").map((file) =>
  nunjucks.precompileString(readFileSync(file, "utf8"), { name: relative("templates", file), env }));

const digest = createHash("sha256");
for (const file of files("public/static")) digest.update(readFileSync(file));

mkdirSync("src/generated", { recursive: true });
// Files the Worker carries in its code: the database schema and the pictures of the first portraits.
writeFileSync("src/generated/seed.js", [
  "// Made by scripts/build.mjs.",
  `export const schema = ${JSON.stringify(readFileSync("src/schema.sql", "utf8"))};`,
  `export const pictures = { "president.jpg": "${readFileSync("seed/president.jpg").toString("base64")}" };`,
  "",
].join("\n"));
writeFileSync("src/generated/templates.js", [
  "// Made by scripts/build.mjs.",
  "const window = {};",
  ...compiled,
  "export const templates = window.nunjucksPrecompiled;",
  `export const assetVersion = "${digest.digest("hex").slice(0, 12)}";`,
  "",
].join("\n"));
