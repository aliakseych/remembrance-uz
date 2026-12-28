import { Buffer } from "node:buffer";
// The database is the SQLite storage of one Durable Object. Everything here is synchronous.
import { pictures, schema } from "./generated/seed.js";
import categories from "./data/categories.json";
import medals from "./data/medals.json";
import regions from "./data/regions.json";
import quotes from "../seed/quotes.json";
import portraits from "../seed/portraits.json";

export const dumps = (value) => JSON.stringify(value);
export const marks = (list) => list.map(() => "?").join(", ");

export class Database {
  constructor(storage) {
    this.storage = storage;
  }

  all(sql, ...args) {
    return this.storage.sql.exec(sql, ...args).toArray();
  }

  get(sql, ...args) {
    return this.all(sql, ...args)[0] ?? null;
  }

  // The first column of the first row.
  value(sql, ...args) {
    const row = this.get(sql, ...args);
    return row ? Object.values(row)[0] : null;
  }

  // A writing statement; returns the number of changed rows and the last inserted id.
  run(sql, ...args) {
    this.storage.sql.exec(sql, ...args).toArray();
    return this.get("SELECT changes() AS changes, last_insert_rowid() AS id");
  }

  // All of fn's writes are kept, or none if it throws.
  tx(fn) {
    return this.storage.transactionSync(fn);
  }

  // Create and fill the database on first start. Later versions of the schema add steps here.
  init(files) {
    if (this.get("SELECT 1 FROM sqlite_master WHERE name = 'app_version'")) return;
    this.tx(() => {
      this.storage.sql.exec(schema);
      this.storage.sql.exec("CREATE TABLE app_version (version INTEGER NOT NULL)");
      this.run("INSERT INTO app_version VALUES (1)");
      categories.forEach((c, i) =>
        this.run("INSERT INTO categories (slug, name, description, sensitive, sort) VALUES (?,?,?,?,?)",
          c.slug, dumps(c.name), dumps(c.description), Number(c.sensitive), i));
      regions.forEach((r, i) =>
        this.run("INSERT INTO regions (slug, name, map_path, sort) VALUES (?,?,?,?)", r.slug, dumps(r.name), r.map_path, i));
      medals.forEach((m, i) => this.run("INSERT INTO medals (slug, name, sort) VALUES (?,?,?)", m.slug, dumps(m.name), i));
      for (const q of quotes) {
        this.run("INSERT INTO quotes (text, lang, author, date, occasion, source_url) VALUES (?,?,?,?,?,?)",
          q.text, q.lang, q.author, q.date, q.occasion, q.source_url);
      }
      for (const p of portraits) {
        files.write(`documents/${p.file}`, Buffer.from(pictures[p.file], "base64"));
        const { id } = this.run(
          "INSERT INTO portraits (name, filename, credit, license, license_url, source_url) VALUES (?,?,?,?,?,?)",
          dumps(p.name), p.file, p.credit, p.license, p.license_url, p.source_url);
        for (const author of p.quotes_by) this.run("UPDATE quotes SET portrait_id = ? WHERE author = ?", id, author);
      }
    });
  }
}

// Uploaded files, cut into parts because a row holds at most 2 MB.
const PART = 1_000_000;

export class Files {
  constructor(db) {
    this.db = db;
  }

  write(path, bytes) {
    this.db.storage.sql.exec(
      "CREATE TABLE IF NOT EXISTS files (path TEXT, part INTEGER, data BLOB NOT NULL, PRIMARY KEY (path, part))");
    const content = new Uint8Array(bytes);
    this.db.tx(() => {
      this.db.run("DELETE FROM files WHERE path = ?", path);
      for (let part = 0, start = 0; part === 0 || start < content.length; part++, start += PART) {
        this.db.run("INSERT INTO files VALUES (?, ?, ?)", path, part, content.slice(start, start + PART).buffer);
      }
    });
  }

  read(path) {
    const parts = this.db.all("SELECT data FROM files WHERE path = ? ORDER BY part", path);
    if (!parts.length) return null;
    const out = new Uint8Array(parts.reduce((n, p) => n + p.data.byteLength, 0));
    let at = 0;
    for (const { data } of parts) {
      out.set(new Uint8Array(data), at);
      at += data.byteLength;
    }
    return out;
  }

  remove(...paths) {
    for (const path of paths) this.db.run("DELETE FROM files WHERE path = ?", path);
  }
}
