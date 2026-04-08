from __future__ import annotations

import argparse
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


DEFAULT_BASE_URL = "https://jsonplaceholder.typicode.com"


@dataclass(frozen=True)
class Endpoint:
    name: str
    path: str
    page_size: int | None = None


ENDPOINTS: tuple[Endpoint, ...] = (
    Endpoint("users", "/users"),
    Endpoint("posts", "/posts"),
    Endpoint("comments", "/comments", page_size=50),
)


def _build_session(*, retries: int, backoff_s: float) -> requests.Session:
    retry = Retry(
        total=retries,
        connect=retries,
        read=retries,
        status=retries,
        backoff_factor=backoff_s,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    s = requests.Session()
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


def _get_with_manual_retries(
    *,
    session: requests.Session,
    url: str,
    params: dict[str, Any] | None,
    connect_timeout_s: float,
    read_timeout_s: float,
    retries: int,
    backoff_s: float,
) -> requests.Response:
    import time

    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = session.get(url, params=params, timeout=(connect_timeout_s, read_timeout_s))
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(backoff_s * (2**attempt))
                continue
            resp.raise_for_status()
            return resp
        except requests.exceptions.RequestException as e:
            last_exc = e
            if attempt >= retries:
                raise
            time.sleep(backoff_s * (2**attempt))
    assert last_exc is not None
    raise last_exc


def _fetch_json_array(
    *,
    session: requests.Session,
    base_url: str,
    path: str,
    connect_timeout_s: float,
    read_timeout_s: float,
    retries: int,
    backoff_s: float,
) -> list[dict[str, Any]]:
    url = base_url.rstrip("/") + path
    resp = _get_with_manual_retries(
        session=session,
        url=url,
        params=None,
        connect_timeout_s=connect_timeout_s,
        read_timeout_s=read_timeout_s,
        retries=retries,
        backoff_s=backoff_s,
    )
    payload = resp.json()
    if not isinstance(payload, list):
        raise TypeError(f"Expected list JSON from {url}, got {type(payload).__name__}")
    for i, item in enumerate(payload):
        if not isinstance(item, dict):
            raise TypeError(f"Expected list[dict] JSON from {url}, got {type(item).__name__} at index {i}")
    return payload  # type: ignore[return-value]


def _fetch_json_array_paged(
    *,
    session: requests.Session,
    base_url: str,
    path: str,
    page_size: int,
    connect_timeout_s: float,
    read_timeout_s: float,
    retries: int,
    backoff_s: float,
) -> list[dict[str, Any]]:
    url = base_url.rstrip("/") + path
    out: list[dict[str, Any]] = []
    page = 1
    while True:
        resp = _get_with_manual_retries(
            session=session,
            url=url,
            params={"_page": page, "_limit": page_size},
            connect_timeout_s=connect_timeout_s,
            read_timeout_s=read_timeout_s,
            retries=retries,
            backoff_s=backoff_s,
        )
        payload = resp.json()
        if not isinstance(payload, list):
            raise TypeError(f"Expected list JSON from {url}, got {type(payload).__name__}")
        if not payload:
            return out
        for i, item in enumerate(payload):
            if not isinstance(item, dict):
                raise TypeError(
                    f"Expected list[dict] JSON from {url}, got {type(item).__name__} at index {i} (page {page})"
                )
        out.extend(payload)  # type: ignore[arg-type]
        page += 1


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY,
          name TEXT,
          username TEXT,
          email TEXT,
          phone TEXT,
          website TEXT,
          address_json TEXT,
          company_json TEXT
        );

        CREATE TABLE IF NOT EXISTS posts (
          id INTEGER PRIMARY KEY,
          userId INTEGER NOT NULL,
          title TEXT,
          body TEXT,
          FOREIGN KEY (userId) REFERENCES users(id) ON UPDATE CASCADE ON DELETE RESTRICT
        );

        CREATE INDEX IF NOT EXISTS idx_posts_userId ON posts(userId);

        CREATE TABLE IF NOT EXISTS comments (
          id INTEGER PRIMARY KEY,
          postId INTEGER NOT NULL,
          name TEXT,
          email TEXT,
          body TEXT,
          FOREIGN KEY (postId) REFERENCES posts(id) ON UPDATE CASCADE ON DELETE RESTRICT
        );

        CREATE INDEX IF NOT EXISTS idx_comments_postId ON comments(postId);
        """
    )


def _json_dumps_min(obj: Any) -> str:
    # Avoid bringing a dependency just for JSON dumps; stdlib is fine.
    import json

    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _upsert_users(conn: sqlite3.Connection, users: Iterable[dict[str, Any]]) -> int:
    rows = []
    for u in users:
        rows.append(
            (
                int(u["id"]),
                u.get("name"),
                u.get("username"),
                u.get("email"),
                u.get("phone"),
                u.get("website"),
                _json_dumps_min(u.get("address")),
                _json_dumps_min(u.get("company")),
            )
        )
    conn.executemany(
        """
        INSERT INTO users (id, name, username, email, phone, website, address_json, company_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          name=excluded.name,
          username=excluded.username,
          email=excluded.email,
          phone=excluded.phone,
          website=excluded.website,
          address_json=excluded.address_json,
          company_json=excluded.company_json;
        """,
        rows,
    )
    return len(rows)


def _upsert_posts(conn: sqlite3.Connection, posts: Iterable[dict[str, Any]]) -> int:
    rows = []
    for p in posts:
        rows.append((int(p["id"]), int(p["userId"]), p.get("title"), p.get("body")))
    conn.executemany(
        """
        INSERT INTO posts (id, userId, title, body)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          userId=excluded.userId,
          title=excluded.title,
          body=excluded.body;
        """,
        rows,
    )
    return len(rows)


def _upsert_comments(conn: sqlite3.Connection, comments: Iterable[dict[str, Any]]) -> int:
    rows = []
    for c in comments:
        rows.append((int(c["id"]), int(c["postId"]), c.get("name"), c.get("email"), c.get("body")))
    conn.executemany(
        """
        INSERT INTO comments (id, postId, name, email, body)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          postId=excluded.postId,
          name=excluded.name,
          email=excluded.email,
          body=excluded.body;
        """,
        rows,
    )
    return len(rows)


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    out: dict[str, int] = {}
    for table in ("users", "posts", "comments"):
        out[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table};").fetchone()[0])
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync JSONPlaceholder data into SQLite (idempotent).")
    parser.add_argument("--db", default="data.sqlite", help="SQLite db path (default: %(default)s)")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="API base URL (default: %(default)s)")
    parser.add_argument("--connect-timeout", type=float, default=5.0, help="HTTP connect timeout seconds (default: %(default)s)")
    parser.add_argument("--read-timeout", type=float, default=120.0, help="HTTP read timeout seconds (default: %(default)s)")
    parser.add_argument("--retries", type=int, default=5, help="HTTP retries for transient failures (default: %(default)s)")
    parser.add_argument("--backoff", type=float, default=0.5, help="Retry backoff factor seconds (default: %(default)s)")
    args = parser.parse_args(argv)

    session = _build_session(retries=args.retries, backoff_s=args.backoff)
    fetched: dict[str, list[dict[str, Any]]] = {}
    for ep in ENDPOINTS:
        if ep.page_size is None:
            fetched[ep.name] = _fetch_json_array(
                session=session,
                base_url=args.base_url,
                path=ep.path,
                connect_timeout_s=args.connect_timeout,
                read_timeout_s=args.read_timeout,
                retries=args.retries,
                backoff_s=args.backoff,
            )
        else:
            fetched[ep.name] = _fetch_json_array_paged(
                session=session,
                base_url=args.base_url,
                path=ep.path,
                page_size=ep.page_size,
                connect_timeout_s=args.connect_timeout,
                read_timeout_s=args.read_timeout,
                retries=args.retries,
                backoff_s=args.backoff,
            )

    with _connect(args.db) as conn:
        _init_schema(conn)

        before = _counts(conn)
        with conn:
            _upsert_users(conn, fetched["users"])
            _upsert_posts(conn, fetched["posts"])
            _upsert_comments(conn, fetched["comments"])
        after = _counts(conn)

    print("Fetched:", {k: len(v) for k, v in fetched.items()})
    print("DB counts (before):", before)
    print("DB counts (after): ", after)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

