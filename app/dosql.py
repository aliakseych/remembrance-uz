"""A sqlite3-like connection over a Durable Object's SQLite storage, used on Cloudflare Workers.

The storage differs from sqlite3: only `?` parameters, at most 100 of them, no BEGIN or PRAGMA,
and transactions only as a callback. This adapter hides that from the rest of the app.
It takes two functions, so that tests can run it over an ordinary SQLite database."""
import re
import sqlite3

MAX_PARAMETERS = 100
_TOKEN = re.compile(r"--[^\n]*|'(?:[^']|'')*'|\?|:(\w+)")
_IGNORED = re.compile(r"\s*(BEGIN\b|PRAGMA (journal_mode|secure_delete|foreign_keys)\b)", re.I)
_WRITE = re.compile(r"\s*(INSERT|UPDATE|DELETE|REPLACE)\b", re.I)
_VERSION = re.compile(r"\s*PRAGMA user_version(?:\s*=\s*(\d+))?\s*$", re.I)


class Row:
    __slots__ = ("_names", "_values")

    def __init__(self, names: list[str], values: list):
        self._names, self._values = names, values

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                key = self._names.index(key)
            except ValueError:
                raise IndexError(f"No column {key}") from None
        return self._values[key]

    def keys(self) -> list[str]:
        return list(self._names)

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


class Cursor:
    def __init__(self, rows=(), lastrowid=None, rowcount=-1):
        self._rows, self._next = list(rows), 0
        self.lastrowid, self.rowcount = lastrowid, rowcount

    def fetchone(self):
        if self._next >= len(self._rows):
            return None
        self._next += 1
        return self._rows[self._next - 1]

    def fetchall(self) -> list:
        rows, self._next = self._rows[self._next:], len(self._rows)
        return rows

    def __iter__(self):
        return iter(self.fetchall())


def _literal(value) -> str:
    """A value written into the statement, for what exceeds the limit of parameters."""
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return repr(int(value) if isinstance(value, bool) else value)
    if isinstance(value, str) and "\0" not in value:
        return "'" + value.replace("'", "''") + "'"
    raise sqlite3.OperationalError("Too many parameters")


def positional(sql: str, params) -> tuple[str, list]:
    """`?` and `:name` placeholders as at most MAX_PARAMETERS `?`, the rest as literals."""
    named = isinstance(params, dict)
    values, bound = ([] if named else list(params)), []
    taken = iter(values)

    def place(match):
        token = match[0]
        if token.startswith(("'", "--")):
            return token
        value = params[match[1]] if match[1] else next(taken)
        if len(bound) >= MAX_PARAMETERS:
            return _literal(value)
        bound.append(int(value) if isinstance(value, bool) else value)
        return "?"

    return _TOKEN.sub(place, sql), bound


def _error(e: Exception) -> sqlite3.Error:
    message = str(e)
    kind = sqlite3.IntegrityError if "constraint" in message.lower() else sqlite3.OperationalError
    return kind(message)


class Connection:
    def __init__(self, run, transaction):
        """`run(sql, params)` returns (column names, rows as lists); `transaction(fn)` calls fn
        and rolls its writes back if it raises."""
        self._run, self._transaction = run, transaction

    def _exec(self, sql: str, params=()):
        try:
            return self._run(sql, params)
        except sqlite3.Error:
            raise
        except Exception as e:
            raise _error(e) from e

    def execute(self, sql: str, params=()) -> Cursor:
        if _IGNORED.match(sql):
            return Cursor()
        if version := _VERSION.match(sql):
            return self._user_version(version[1])
        names, rows = self._exec(*positional(sql, params))
        rows = [Row(names, list(r)) for r in rows]
        if not _WRITE.match(sql):
            return Cursor(rows)
        _, [[changes, last]] = self._exec("SELECT changes(), last_insert_rowid()")
        return Cursor(rows, last, changes)

    def executemany(self, sql: str, seq) -> None:
        for params in seq:
            self.execute(sql, params)

    def executescript(self, script: str) -> None:
        script = re.sub(r"^\s*BEGIN IMMEDIATE;", "", script)
        self._exec(script)

    def _user_version(self, value: str | None) -> Cursor:
        self._exec("CREATE TABLE IF NOT EXISTS app_version (version INTEGER NOT NULL)")
        if value is None:
            _, rows = self._exec("SELECT coalesce(max(version), 0) FROM app_version")
            return Cursor([Row(["user_version"], list(rows[0]))])
        self._exec("DELETE FROM app_version")
        self._exec("INSERT INTO app_version VALUES (?)", [int(value)])
        return Cursor()

    def atomic(self, fn):
        return self._transaction(fn)

    def commit(self) -> None:
        """Writes are committed by the storage itself."""

    # `with db:` only groups statements: each request's writes are committed together.
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def rollback(self) -> None:
        """Nothing to do: raise inside atomic() to undo."""

    def close(self) -> None:
        pass
