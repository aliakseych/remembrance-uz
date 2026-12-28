// The site on Cloudflare: a Worker that hands every request to one Durable Object, which holds the
// database and the uploaded files in its SQLite storage. Static files are served as Workers assets.
import { DurableObject } from "cloudflare:workers";
import { handle } from "./app.js";
import { Database, Files } from "./db.js";
import { AdminAuth, RateLimiter, purge } from "./security.js";

const HOUR = 3600_000;

export class Memorial extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    const db = new Database(ctx.storage);
    const files = new Files(db);
    db.init(files);
    const settings = {
      secretKey: env.SECRET_KEY ?? "",
      adminUsername: env.ADMIN_USERNAME ?? "",
      adminPassword: env.ADMIN_PASSWORD ?? "",
      cookieSecure: env.COOKIE_SECURE !== "false",
      showUncleared: env.SHOW_UNCLEARED_PHOTOS === "true",
      images: env.IMAGES,
    };
    this.services = { db, files, settings, auth: new AdminAuth(settings), limiter: new RateLimiter() };
  }

  async fetch(request) {
    // Clean-up runs every hour; the first request starts it.
    if ((await this.ctx.storage.getAlarm()) === null) await this.ctx.storage.setAlarm(Date.now() + 1000);
    return handle(request, this.services, this.ctx);
  }

  async alarm() {
    purge(this.services.db);
    this.services.limiter.prune();
    await this.ctx.storage.setAlarm(Date.now() + HOUR);
  }
}

export default {
  fetch(request, env) {
    // Where the object is created, on its first request: the nearest hint to the visitors in Uzbekistan.
    return env.MEMORIAL.getByName("main", { locationHint: "eeur" }).fetch(request);
  },
};
