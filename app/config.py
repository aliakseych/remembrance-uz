"""Runtime settings, read from environment variables only."""
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    secret_key: str
    admin_username: str = ""
    admin_password: str = ""
    cookie_secure: bool = True
    show_uncleared_photos: bool = False
    seed_dir: Path = ROOT / "seed"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "memorial.db"

    @property
    def documents_dir(self) -> Path:
        return self.data_dir / "documents"

    @property
    def photos_dir(self) -> Path:
        return self.data_dir / "photos"

    @property
    def admin_enabled(self) -> bool:
        return bool(self.admin_username and self.admin_password)


def _secret_key(data_dir: Path) -> str:
    """SECRET_KEY from the environment, else a random one kept in the data volume."""
    if key := os.environ.get("SECRET_KEY"):
        return key
    path = data_dir / "secret.key"
    if not path.exists():
        path.touch(mode=0o600)
        path.write_text(secrets.token_urlsafe(48))
    return path.read_text().strip()


def load_settings() -> Settings:
    data_dir = Path(os.environ.get("DATA_DIR") or ROOT / "data")
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=data_dir,
        secret_key=_secret_key(data_dir),
        admin_username=os.environ.get("ADMIN_USERNAME", ""),
        admin_password=os.environ.get("ADMIN_PASSWORD", ""),
        cookie_secure=os.environ.get("COOKIE_SECURE", "true").lower() != "false",
        show_uncleared_photos=os.environ.get("SHOW_UNCLEARED_PHOTOS", "false").lower() == "true",
    )
