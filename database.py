"""Dual-mode SQLite & Turso (libSQL) connection and schema management for Smart Library RecSys.

Optimized with persistent HTTPS Keep-Alive connections and a 45-second in-memory
SELECT read cache with automatic invalidation on any write/DDL statement.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import threading
import time
from typing import Any, Iterable, Iterator, Sequence
import urllib.parse

BASE_DIR = Path(__file__).resolve().parent
_SOURCE_DATABASE_PATH = BASE_DIR / "library.db"

TURSO_CACHE_TTL_SECONDS = 45.0
_TURSO_READ_CACHE: dict[tuple[str, str, tuple[Any, ...]], tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()
_THREAD_LOCAL = threading.local()


def _load_dotenv(env_path: Path) -> None:
    """Lightweight .env loader without requiring external dependencies."""
    if not env_path.exists():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if not key:
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            os.environ.setdefault(key, value)
    except OSError:
        pass


_load_dotenv(BASE_DIR / ".env")


def resolve_database_path(tmp_path_override: Path | None = None) -> Path:
    """Resolve SQLite path; on Vercel, copy bundled DB to writable /tmp once."""
    if os.environ.get("VERCEL"):
        # Vercel's deployed bundle is read-only. /tmp is writable per invocation.
        target_path = tmp_path_override or Path("/tmp/library.db")
        if not target_path.exists() and _SOURCE_DATABASE_PATH.exists():
            shutil.copy2(_SOURCE_DATABASE_PATH, target_path)
        return target_path
    return _SOURCE_DATABASE_PATH


_DEFAULT_DATABASE_PATH = resolve_database_path()
DATABASE_PATH = _DEFAULT_DATABASE_PATH


def _turso_credentials() -> tuple[str, str]:
    url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    return url, token


def is_turso_enabled() -> bool:
    """Return True when Turso env vars are set and DATABASE_PATH is not overridden (e.g. pytest)."""
    if DATABASE_PATH != _DEFAULT_DATABASE_PATH:
        return False
    url, token = _turso_credentials()
    return bool(url and token)


def invalidate_turso_cache() -> None:
    """Clear all cached Turso SELECT query results immediately."""
    with _CACHE_LOCK:
        _TURSO_READ_CACHE.clear()


def _is_cacheable_select(sql: str) -> bool:
    stripped = sql.lstrip()
    if not stripped:
        return False
    upper = stripped.upper()
    return upper.startswith("SELECT") or upper.startswith("WITH")


def _is_write_or_ddl(sql: str) -> bool:
    stripped = sql.lstrip()
    if not stripped:
        return False
    first_word = stripped.split(None, 1)[0].upper()
    return first_word in {
        "INSERT",
        "UPDATE",
        "DELETE",
        "REPLACE",
        "CREATE",
        "ALTER",
        "DROP",
        "VACUUM",
    }


def _to_pipeline_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if url.startswith("libsql://"):
        url = "https://" + url[len("libsql://"):]
    elif url.startswith("wss://"):
        url = "https://" + url[len("wss://"):]
    elif url.startswith("ws://"):
        url = "http://" + url[len("ws://"):]
    if not url.endswith("/v2/pipeline"):
        url += "/v2/pipeline"
    return url


def _encode_turso_arg(value: Any) -> dict[str, Any]:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": "1" if value else "0"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, (bytes, bytearray)):
        return {"type": "blob", "base64": base64.b64encode(bytes(value)).decode("ascii")}
    return {"type": "text", "value": str(value)}


def _decode_turso_cell(cell: dict[str, Any]) -> Any:
    cell_type = cell.get("type")
    if cell_type == "null" or ("value" not in cell and "base64" not in cell):
        return None
    if cell_type == "integer":
        return int(cell["value"])
    if cell_type == "float":
        return float(cell["value"])
    if cell_type == "blob":
        return base64.b64decode(cell.get("base64", ""))
    return cell.get("value")


def _split_sql_statements(script: str) -> list[str]:
    """Split a multi-statement SQL script into individual statements safely."""
    statements: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    in_line_comment = False
    in_block_comment = False
    i = 0
    length = len(script)

    while i < length:
        ch = script[i]
        nxt = script[i + 1] if i + 1 < length else ""

        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
                buf.append(ch)
            i += 1
            continue

        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
            else:
                i += 1
            continue

        if not in_single and not in_double:
            if ch == "-" and nxt == "-":
                in_line_comment = True
                i += 2
                continue
            if ch == "/" and nxt == "*":
                in_block_comment = True
                i += 2
                continue

        if ch == "'" and not in_double:
            if in_single and nxt == "'":
                buf.append("''")
                i += 2
                continue
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue

        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue

        if ch == ";" and not in_single and not in_double:
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
            i += 1
            continue

        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def _get_persistent_http_conn(
    scheme: str, host: str, port: int | None, timeout: float
) -> http.client.HTTPConnection:
    """Return a thread-local persistent HTTP(S) connection for TLS Keep-Alive reuse."""
    pool: dict[tuple[str, str, int | None], http.client.HTTPConnection] = getattr(
        _THREAD_LOCAL, "turso_conns", None
    )
    if pool is None:
        pool = {}
        _THREAD_LOCAL.turso_conns = pool

    key = (scheme, host, port)
    conn = pool.get(key)
    if conn is None:
        if scheme == "https":
            conn = http.client.HTTPSConnection(host, port=port, timeout=timeout)
        else:
            conn = http.client.HTTPConnection(host, port=port, timeout=timeout)
        pool[key] = conn
    return conn


def _reset_persistent_http_conn(scheme: str, host: str, port: int | None) -> None:
    pool: dict[tuple[str, str, int | None], http.client.HTTPConnection] | None = getattr(
        _THREAD_LOCAL, "turso_conns", None
    )
    if not pool:
        return
    key = (scheme, host, port)
    conn = pool.pop(key, None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


class TursoRow:
    """SQLite3.Row-compatible row supporting index, column name, and dict() conversion."""

    __slots__ = ("_columns", "_values", "_index_map")

    def __init__(self, columns: Sequence[str], values: Sequence[Any]) -> None:
        self._columns = tuple(columns)
        self._values = tuple(values)
        self._index_map = {col: idx for idx, col in enumerate(self._columns)}

    def keys(self) -> tuple[str, ...]:
        return self._columns

    def values(self) -> tuple[Any, ...]:
        return self._values

    def items(self) -> tuple[tuple[str, Any], ...]:
        return tuple(zip(self._columns, self._values))

    def get(self, key: str, default: Any = None) -> Any:
        idx = self._index_map.get(key)
        if idx is None:
            return default
        return self._values[idx]

    def __getitem__(self, key: int | slice | str) -> Any:
        if isinstance(key, str):
            idx = self._index_map.get(key)
            if idx is None:
                raise KeyError(key)
            return self._values[idx]
        return self._values[key]

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __contains__(self, item: Any) -> bool:
        return item in self._index_map or item in self._values

    def __repr__(self) -> str:
        pairs = ", ".join(f"{k}={v!r}" for k, v in zip(self._columns, self._values))
        return f"TursoRow({pairs})"


class TursoCursor:
    """DB-API 2.0 & sqlite3.Cursor-compatible cursor backed by Turso HTTP pipeline."""

    def __init__(self, connection: "TursoConnection") -> None:
        self._connection = connection
        self.description: tuple[tuple[Any, ...], ...] | None = None
        self.lastrowid: int | None = None
        self.rowcount: int = -1
        self._rows: list[Any] = []
        self._pos: int = 0

    def _populate_from_result(self, result: dict[str, Any]) -> None:
        cols_meta = result.get("cols") or []
        col_names = [c.get("name") or f"col_{idx}" for idx, c in enumerate(cols_meta)]
        self.description = (
            tuple((name, None, None, None, None, None, None) for name in col_names)
            if col_names
            else None
        )
        raw_last_id = result.get("last_insert_rowid")
        self.lastrowid = int(raw_last_id) if raw_last_id is not None else None
        affected = result.get("affected_row_count")
        self.rowcount = int(affected) if affected is not None else -1

        decoded_rows: list[Any] = []
        for raw_row in result.get("rows") or []:
            values = [_decode_turso_cell(cell) for cell in raw_row]
            if self._connection.row_factory is not None:
                decoded_rows.append(TursoRow(col_names, values))
            else:
                decoded_rows.append(tuple(values))
        self._rows = decoded_rows
        self._pos = 0

    def execute(self, sql: str, parameters: Sequence[Any] | None = None) -> "TursoCursor":
        params_tuple = tuple(parameters) if parameters else ()
        cacheable = _is_cacheable_select(sql)
        cache_key = (self._connection._pipeline_url, sql, params_tuple)

        if cacheable:
            now = time.monotonic()
            with _CACHE_LOCK:
                cached = _TURSO_READ_CACHE.get(cache_key)
                if cached is not None and (now - cached[0]) < TURSO_CACHE_TTL_SECONDS:
                    self._populate_from_result(cached[1])
                    return self

        stmt: dict[str, Any] = {"sql": sql}
        if params_tuple:
            stmt["args"] = [_encode_turso_arg(p) for p in params_tuple]
        results = self._connection._send_pipeline([{"type": "execute", "stmt": stmt}])
        result = results[0]

        if cacheable:
            with _CACHE_LOCK:
                _TURSO_READ_CACHE[cache_key] = (time.monotonic(), result)
        elif _is_write_or_ddl(sql):
            invalidate_turso_cache()

        self._populate_from_result(result)
        return self

    def executemany(self, sql: str, seq_of_parameters: Iterable[Sequence[Any]]) -> "TursoCursor":
        params_list = list(seq_of_parameters)
        if not params_list:
            self._rows = []
            self._pos = 0
            self.rowcount = 0
            return self

        total_affected = 0
        last_result: dict[str, Any] = {}
        chunk_size = 100
        for start in range(0, len(params_list), chunk_size):
            chunk = params_list[start : start + chunk_size]
            requests = [
                {
                    "type": "execute",
                    "stmt": {
                        "sql": sql,
                        "args": [_encode_turso_arg(p) for p in params],
                    },
                }
                for params in chunk
            ]
            results = self._connection._send_pipeline(requests)
            for res in results:
                total_affected += int(res.get("affected_row_count") or 0)
                last_result = res

        if _is_write_or_ddl(sql):
            invalidate_turso_cache()

        self._populate_from_result(last_result)
        self.rowcount = total_affected
        return self

    def executescript(self, sql_script: str) -> "TursoCursor":
        statements = _split_sql_statements(sql_script)
        if not statements:
            return self
        requests = [{"type": "execute", "stmt": {"sql": stmt}} for stmt in statements]
        results = self._connection._send_pipeline(requests)
        if any(_is_write_or_ddl(stmt) for stmt in statements):
            invalidate_turso_cache()
        if results:
            self._populate_from_result(results[-1])
        return self

    def fetchone(self) -> Any:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchmany(self, size: int | None = None) -> list[Any]:
        if size is None:
            size = 1
        end = min(len(self._rows), self._pos + size)
        batch = self._rows[self._pos : end]
        self._pos = end
        return batch

    def fetchall(self) -> list[Any]:
        remaining = self._rows[self._pos :]
        self._pos = len(self._rows)
        return remaining

    def close(self) -> None:
        self._rows = []
        self._pos = 0

    def __iter__(self) -> Iterator[Any]:
        return iter(self.fetchall())


class TursoConnection:
    """SQLite3.Connection-compatible wrapper over persistent Keep-Alive Turso /v2/pipeline API."""

    def __init__(self, database_url: str, auth_token: str, timeout: float = 30.0) -> None:
        self._pipeline_url = _to_pipeline_url(database_url)
        parsed = urllib.parse.urlsplit(self._pipeline_url)
        self._scheme = parsed.scheme or "https"
        self._host = parsed.hostname or ""
        self._port = parsed.port
        self._path = parsed.path or "/v2/pipeline"
        self._auth_token = auth_token
        self._timeout = timeout
        self.row_factory: Any = TursoRow

    def _post_json(self, body: bytes) -> tuple[int, str]:
        headers = {
            "Authorization": f"Bearer {self._auth_token}",
            "Content-Type": "application/json",
            "Connection": "keep-alive",
        }
        last_exc: Exception | None = None
        for attempt in range(2):
            conn = _get_persistent_http_conn(self._scheme, self._host, self._port, self._timeout)
            try:
                conn.request("POST", self._path, body=body, headers=headers)
                resp = conn.getresponse()
                status = resp.status
                raw_body = resp.read().decode("utf-8", errors="replace")
                return status, raw_body
            except (
                http.client.HTTPException,
                ConnectionError,
                TimeoutError,
                OSError,
            ) as exc:
                last_exc = exc
                _reset_persistent_http_conn(self._scheme, self._host, self._port)
                if attempt == 0:
                    continue
                raise sqlite3.OperationalError(f"Turso connection error: {exc}") from exc

        raise sqlite3.OperationalError(f"Turso connection error: {last_exc}")

    def _send_pipeline(self, requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
        payload = json.dumps({"requests": [*requests, {"type": "close"}]}).encode("utf-8")
        status, raw_body = self._post_json(payload)
        if status >= 400:
            raise sqlite3.OperationalError(f"Turso HTTP {status}: {raw_body}")

        data = json.loads(raw_body)
        exec_results: list[dict[str, Any]] = []
        for item in data.get("results", []):
            if item.get("type") == "error":
                err = item.get("error") or {}
                message = err.get("message", "Unknown Turso SQL error")
                code = str(err.get("code", ""))
                lowered = message.lower()
                if (
                    "constraint" in lowered
                    or "unique" in lowered
                    or "foreign key" in lowered
                    or "SQLITE_CONSTRAINT" in code
                ):
                    raise sqlite3.IntegrityError(message)
                raise sqlite3.OperationalError(message)
            response = item.get("response") or {}
            if response.get("type") == "execute":
                exec_results.append(response.get("result") or {})
        return exec_results

    def cursor(self) -> TursoCursor:
        return TursoCursor(self)

    def execute(self, sql: str, parameters: Sequence[Any] | None = None) -> TursoCursor:
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql: str, seq_of_parameters: Iterable[Sequence[Any]]) -> TursoCursor:
        return self.cursor().executemany(sql, seq_of_parameters)

    def executescript(self, sql_script: str) -> TursoCursor:
        return self.cursor().executescript(sql_script)

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None

    def __enter__(self) -> "TursoConnection":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        self.close()


def get_connection(force_local: bool = False) -> sqlite3.Connection | TursoConnection:
    """Return a configured Turso or local SQLite connection."""
    if not force_local and is_turso_enabled():
        url, token = _turso_credentials()
        return TursoConnection(url, token)

    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db(force_local: bool = False) -> None:
    """Create application tables, indexes, and safe column migrations."""
    with get_connection(force_local=force_local) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL CHECK (role IN ('anggota', 'petugas', 'pengelola')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                category TEXT NOT NULL,
                synopsis TEXT NOT NULL,
                cover_url TEXT,
                stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
                total_stock INTEGER NOT NULL DEFAULT 0 CHECK (total_stock >= 0),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS borrowings (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                book_id INTEGER NOT NULL,
                borrowed_at TEXT NOT NULL,
                due_date TEXT,
                returned_at TEXT,
                status TEXT NOT NULL CHECK (status IN ('menunggu', 'dipinjam', 'dikembalikan', 'ditolak')),
                fine INTEGER NOT NULL DEFAULT 0 CHECK (fine >= 0),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_borrowings_user ON borrowings(user_id);
            CREATE INDEX IF NOT EXISTS idx_borrowings_book ON borrowings(book_id);
            CREATE INDEX IF NOT EXISTS idx_borrowings_status ON borrowings(status);
            """
        )

        # Safe migration for existing databases missing cover_url on books
        book_cols = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(books)").fetchall()
        }
        if "cover_url" not in book_cols:
            connection.execute("ALTER TABLE books ADD COLUMN cover_url TEXT")
            connection.commit()


def iter_rows(query: str, parameters: tuple = ()) -> Iterator[Any]:
    """Yield rows for small read-only helper queries."""
    with get_connection() as connection:
        yield from connection.execute(query, parameters).fetchall()
