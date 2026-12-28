// Photographs of the people remembered on the site: one per person, in three sizes, without metadata.
// The small sizes are black and white, so that the wall of photographs is one whole. Cloudflare Images
// does the resizing. A photograph is public only if its person is published, it is not hidden, and
// either its licence is free or the site is told to show unclear ones (SHOW_UNCLEARED_PHOTOS).
import { randomBytes } from "node:crypto";

export const SIZES = {
  small: { width: 120, height: 150 },
  medium: { width: 320, height: 400 },
  large: { width: 800, height: 800 },
};
export const CREDIT_LIMIT = 300;
// Columns of `photos ph` read together with a person; none of them is called like a column of people.
export const PHOTO_COLUMNS = "ph.id AS photo_id, ph.free AS photo_free, ph.license AS photo_license," +
  " ph.credit AS photo_credit, ph.source_url AS photo_source, ph.width AS photo_width, ph.height AS photo_height";

// CC0, public domain, CC BY and CC BY-SA; not the variants that forbid something.
export const isFree = (license) => /^(CC[ -]?0|PD|public domain|CC[ -]BY)\b/i.test(license) && !/\b(NC|ND)\b/i.test(license);

export const isPublic = (row, settings) => Boolean(row.photo_id && (row.photo_free || settings.showUncleared));

export const photoFiles = (name) => Object.keys(SIZES).map((size) => `photos/${name}-${size}.webp`);

const stream = (bytes) => new Response(bytes).body;

// Every size of a picture, and width and height of the large one; throws if it is not a picture.
export async function render(images, content) {
  const unreadable = new Error("файл не читается как снимок");
  let info;
  try {
    info = await images.info(stream(content));
  } catch {
    throw unreadable;
  }
  if (!["image/jpeg", "image/png", "image/webp"].includes(info.format)) throw unreadable;
  if (info.width * info.height > 50_000_000 || Math.min(info.width, info.height) < 60) {
    throw new Error("снимок слишком мал или слишком велик");
  }
  const make = async (bytes, transform, quality) => {
    const out = await images.input(stream(bytes)).transform(transform).output({ format: "image/webp", quality });
    return new Uint8Array(await out.response().arrayBuffer());
  };
  try {
    const large = await make(content, { ...SIZES.large, fit: "scale-down" }, 82);
    // Faces are above the middle, so a tall picture loses more at the bottom.
    const small = async (size) => make(large, { ...SIZES[size], fit: "cover", gravity: { x: 0.5, y: 0.25 }, saturation: 0 }, 74);
    const pictures = { large, medium: await small("medium"), small: await small("small") };
    const { width, height } = await images.info(stream(large));
    return { pictures, width, height };
  } catch {
    throw unreadable;
  }
}

// Give a person this photograph instead of the present one, if any.
export async function store(db, files, images, personId, content, { source_url, license, credit }) {
  const { pictures, width, height } = await render(images, content);
  const name = randomBytes(16).toString("hex");
  db.tx(() => {
    const old = db.get("SELECT file FROM photos WHERE person_id = ?", personId);
    Object.keys(SIZES).forEach((size, i) => files.write(photoFiles(name)[i], pictures[size]));
    db.run("DELETE FROM photos WHERE person_id = ?", personId);
    db.run("INSERT INTO photos (person_id, file, width, height, source_url, license, free, credit) VALUES (?,?,?,?,?,?,?,?)",
      personId, name, width, height, source_url, license, Number(isFree(license)), credit);
    if (old) files.remove(...photoFiles(old.file));
  });
}
