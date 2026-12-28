"""Put the application where Wrangler looks for it: code beside the Worker, static files apart."""
import hashlib
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
APP, SEED, ASSETS = HERE / "src/app", HERE / "src/seed", HERE / "assets"

for folder in (APP, SEED, ASSETS):
    shutil.rmtree(folder, ignore_errors=True)
shutil.copytree(ROOT / "app", APP, ignore=shutil.ignore_patterns("__pycache__", "static", "*.pyc"))
shutil.copytree(ROOT / "seed", SEED)
shutil.copytree(ROOT / "app/static", ASSETS / "static")

digest = hashlib.sha256()
for file in sorted((ROOT / "app/static").rglob("*.*")):
    digest.update(file.read_bytes())
(APP / "asset_version.txt").write_text(digest.hexdigest()[:12])

# Static files do not pass through the app, so their headers are set here (compare app/security.py).
(ASSETS / "_headers").write_text("""/static/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  Cross-Origin-Resource-Policy: same-origin
  Strict-Transport-Security: max-age=31536000
  Cache-Control: public, max-age=86400
""")
