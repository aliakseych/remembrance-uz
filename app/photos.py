"""Photographs of the people remembered on the site.

One per person, kept in the data volume in three sizes. Originals are not kept, and neither is
their metadata. The small sizes are black and white, so that the wall of photographs is one whole.
A photograph is public only if its person is published, it is not hidden, and either its licence
is free or the site is told to show unclear ones (SHOW_UNCLEARED_PHOTOS)."""
import io
import re
import secrets
from pathlib import Path

from PIL import Image, ImageOps

from .db import atomic

SIZES = {"small": (120, 150), "medium": (320, 400), "large": (800, 800)}
CREDIT_LIMIT = 300
# Columns of `photos ph` read together with a person; none of them is called like a column of people.
COLUMNS = ("ph.id AS photo_id, ph.free AS photo_free, ph.license AS photo_license, ph.credit AS photo_credit,"
           " ph.source_url AS photo_source, ph.width AS photo_width, ph.height AS photo_height")


def is_free(license: str) -> bool:
    """CC0, public domain, CC BY and CC BY-SA; not the variants that forbid something."""
    return bool(re.match(r"(CC[ -]?0|PD|public domain|CC[ -]BY)\b", license, re.I)) and not re.search(r"\b(NC|ND)\b", license, re.I)


def is_public(row, settings) -> bool:
    """Whether a published person's row with COLUMNS has a photograph to show."""
    return bool(row["photo_id"] and (row["photo_free"] or settings.show_uncleared_photos))


def files(name: str) -> list[str]:
    """Files of one photograph inside the data folder."""
    return [f"photos/{name}-{size}.webp" for size in SIZES]


def render(content: bytes) -> tuple[dict[str, bytes], int, int]:
    """Every size of a picture, and width and height of the large one; ValueError if it is not a picture."""
    try:
        with Image.open(io.BytesIO(content), formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > 50_000_000 or min(source.size) < 60:
                raise ValueError("снимок слишком мал или слишком велик")
            image = ImageOps.exif_transpose(source).convert("RGB")
    except (OSError, SyntaxError, Image.DecompressionBombError) as e:
        raise ValueError("файл не читается как снимок") from e
    image.thumbnail(SIZES["large"], Image.Resampling.LANCZOS)
    # Faces are above the middle, so a tall picture loses more at the bottom.
    versions = {"large": image} | {
        size: ImageOps.fit(image.convert("L"), SIZES[size], Image.Resampling.LANCZOS, centering=(0.5, 0.25))
        for size in ("medium", "small")}
    pictures = {}
    for size, version in versions.items():
        version.info.clear()
        version.save(out := io.BytesIO(), "WEBP", quality=82 if size == "large" else 74, method=6)
        pictures[size] = out.getvalue()
    return pictures, *image.size


def store(db, data_dir: Path, person_id: int, content: bytes, *, source_url: str, license: str, credit: str) -> None:
    """Give a person this photograph instead of the present one, if any, in one transaction.
    Raises ValueError if the content is not a picture."""
    pictures, width, height = render(content)
    name = secrets.token_hex(16)
    old = db.execute("SELECT file FROM photos WHERE person_id = ?", (person_id,)).fetchone()
    paths = [data_dir / f for f in files(name)]
    try:
        for size, path in zip(SIZES, paths):
            path.write_bytes(pictures[size])
        def replace():
            db.execute("DELETE FROM photos WHERE person_id = ?", (person_id,))
            db.execute("INSERT INTO photos (person_id, file, width, height, source_url, license, free, credit)"
                       " VALUES (?,?,?,?,?,?,?,?)",
                       (person_id, name, width, height, source_url, license, is_free(license), credit))

        atomic(db, replace)
    except BaseException:
        remove(data_dir, paths)
        raise
    if old:
        remove(data_dir, files(old["file"]))


def remove(data_dir: Path, names) -> None:
    for name in names:
        (data_dir / name).unlink(missing_ok=True)
