// Rate limits, request guards, admin session and anonymous flowers.
import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";

export const SESSION_COOKIE = "admin_session";
export const SESSION_SECONDS = 8 * 3600;
export const PUBLIC_BODY_LIMIT = 64 * 1024;
export const ADMIN_BODY_LIMIT = 16 * 1024 * 1024;

// The date in Tashkent, UTC+5.
export const today = () => new Date(Date.now() + 5 * 3600_000).toISOString().slice(0, 10);
export const dayNumber = () => Date.parse(today()) / 86_400_000 + 719163;

// One visitor for limits and flowers. An IPv6 subscriber owns a whole /64.
export function visitorKey(address) {
  if (!address.includes(":")) return address;
  const mapped = /^::ffff:(\d+\.\d+\.\d+\.\d+)$/i.exec(address);
  if (mapped) return mapped[1];
  const [head, tail] = address.toLowerCase().split("::");
  const front = head ? head.split(":") : [];
  const back = tail ? tail.split(":") : [];
  const groups = tail === undefined ? front : [...front, ...Array(Math.max(8 - front.length - back.length, 0)).fill("0"), ...back];
  return groups.slice(0, 4).map((g) => parseInt(g, 16).toString(16)).join(":") + "::/64";
}

// Sliding window in memory. Enough for the single Durable Object this site runs in.
export class RateLimiter {
  hits = new Map();

  // Forget addresses not seen for an hour, the longest window in use.
  prune() {
    const oldest = Date.now() - 3600_000;
    for (const [key, list] of this.hits) if (!list.length || list.at(-1) <= oldest) this.hits.delete(key);
  }

  allow(bucket, client, limit, seconds) {
    const now = Date.now();
    const key = `${bucket}\n${client}`;
    const list = (this.hits.get(key) ?? []).filter((at) => at > now - seconds * 1000);
    const ok = list.length < limit;
    if (ok) list.push(now);
    this.hits.set(key, list);
    return ok;
  }
}

const same = (a, b) => {
  // Hashed first: timingSafeEqual needs equal lengths.
  const hash = (s) => createHash("sha256").update(s).digest();
  return timingSafeEqual(hash(a), hash(b));
};
export { same };
const sha256 = (s) => createHash("sha256").update(s).digest("hex");

export class AdminAuth {
  constructor(settings) {
    this.settings = settings;
    // A new password makes old sessions invalid.
    this.key = settings.secretKey + "\n" + settings.adminPassword;
  }

  get enabled() {
    return Boolean(this.settings.adminUsername && this.settings.adminPassword && this.settings.secretKey);
  }

  check(username, password) {
    if (!this.enabled) return false;
    const user = same(username, this.settings.adminUsername);
    const pass = same(password, this.settings.adminPassword);
    return user && pass;
  }

  sign(token) {
    return createHmac("sha256", this.key).update(token).digest("base64url");
  }

  // Cookie for a new session. The database keeps a hash, so that signing out revokes it.
  newSession(db) {
    const token = randomBytes(32).toString("base64url");
    db.run("INSERT INTO admin_sessions (token_hash) VALUES (?)", sha256(token));
    return `${token}.${this.sign(token)}`;
  }

  endSession(db, token) {
    db.run("DELETE FROM admin_sessions WHERE token_hash = ?", sha256(token));
  }

  // The CSRF token of a valid session, null if there is no valid session.
  csrfToken(db, cookie) {
    if (!cookie || !this.enabled) return null;
    const [token, signature] = cookie.split(".");
    if (!signature || !same(signature, this.sign(token))) return null;
    const known = db.get("SELECT 1 FROM admin_sessions WHERE token_hash = ? AND created_at > datetime('now', ?)",
      sha256(token), `-${SESSION_SECONDS} seconds`);
    return known ? token : null;
  }
}

function purgeFlowers(db, day) {
  db.run("DELETE FROM flower_salt WHERE day <> ?", day);
  for (const table of ["flower_visits", "common_flower_visits"]) {
    db.run(`DELETE FROM ${table} WHERE NOT EXISTS (SELECT 1 FROM flower_salt)`);
  }
}

// Delete personal data that has outlived its purpose. Runs every hour.
export function purge(db) {
  db.tx(() => {
    purgeFlowers(db, today());
    db.run("DELETE FROM imports WHERE created_at < datetime('now', '-1 day')");
    db.run("DELETE FROM admin_sessions WHERE created_at < datetime('now', ?)", `-${SESSION_SECONDS} seconds`);
  });
}

// Count one flower per visitor, person and day; false if already laid today.
// Without a person the flower is for everyone.
export function layFlower(db, personId, visitor) {
  const day = today();
  return db.tx(() => {
    let salt = db.value("SELECT salt FROM flower_salt WHERE day = ?", day);
    if (!salt) {
      salt = new Uint8Array(randomBytes(32)).buffer;
      purgeFlowers(db, day);
      db.run("INSERT INTO flower_salt VALUES (?, ?)", day, salt);
    }
    const digest = createHmac("sha256", new Uint8Array(salt)).update(visitor).digest("hex");
    if (personId === null) {
      const added = db.run("INSERT OR IGNORE INTO common_flower_visits VALUES (?)", digest).changes;
      if (added) db.run("INSERT INTO common_flowers VALUES (?, 1) ON CONFLICT (day) DO UPDATE SET n = n + 1", day);
      return added > 0;
    }
    const added = db.run("INSERT OR IGNORE INTO flower_visits VALUES (?, ?)", personId, digest).changes;
    if (added) db.run("UPDATE people SET flowers = flowers + 1 WHERE id = ?", personId);
    return added > 0;
  });
}
