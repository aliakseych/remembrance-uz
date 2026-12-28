"""Uploaded files kept in the database, in place of the data folder, on Cloudflare Workers.

StorePath offers the few pathlib.Path methods the app uses. A row holds at most 2 MB, so files
are cut into parts."""
PART = 1_000_000


class StorePath:
    def __init__(self, connect, name: str = ""):
        self._connect, self.name_in_store = connect, name

    def __truediv__(self, other: str) -> "StorePath":
        return StorePath(self._connect, f"{self.name_in_store}/{other}" if self.name_in_store else str(other))

    @property
    def name(self) -> str:
        return self.name_in_store.rpartition("/")[2]

    def mkdir(self, **_) -> None:
        pass

    def write_bytes(self, content: bytes) -> None:
        db = self._connect()
        db.execute("CREATE TABLE IF NOT EXISTS files (path TEXT, part INTEGER, data BLOB NOT NULL,"
                   " PRIMARY KEY (path, part))")

        def write():
            db.execute("DELETE FROM files WHERE path = ?", (self.name_in_store,))
            for part, start in enumerate(range(0, max(len(content), 1), PART)):
                db.execute("INSERT INTO files VALUES (?, ?, ?)",
                           (self.name_in_store, part, content[start:start + PART]))

        db.atomic(write)

    def _parts(self) -> list:
        db = self._connect()
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'files'").fetchone():
            return []
        return db.execute("SELECT data FROM files WHERE path = ? ORDER BY part", (self.name_in_store,)).fetchall()

    def exists(self) -> bool:
        return bool(self._parts())

    def read_bytes(self) -> bytes:
        parts = self._parts()
        if not parts:
            raise FileNotFoundError(self.name_in_store)
        return b"".join(bytes(row[0]) for row in parts)

    def unlink(self, missing_ok: bool = False) -> None:
        if self.exists():
            self._connect().execute("DELETE FROM files WHERE path = ?", (self.name_in_store,))
        elif not missing_ok:
            raise FileNotFoundError(self.name_in_store)
