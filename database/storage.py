import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

DATABASE_PATH = Path(__file__).resolve().parent / "conversations.db"


def get_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(
        DATABASE_PATH,
        timeout=30,
    )
    connection.execute("PRAGMA busy_timeout = 30000;")
    connection.execute("PRAGMA journal_mode = WAL;")
    return connection


def initialize_users_table() -> None:
    with closing(get_connection()) as connection:
        with connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    is_blocked INTEGER NOT NULL DEFAULT 0,
                    message_count INTEGER NOT NULL DEFAULT 0,
                    last_seen TEXT NOT NULL
                )
                """
            )


def initialize_database() -> None:
    with closing(get_connection()) as connection:
        with connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_messages_user_id
                ON messages(user_id, id)
                """
            )

    initialize_users_table()
    print("Database initialized successfully.")


def upsert_user(
    user_id: int,
    username: str | None,
    first_name: str | None,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    clean_username = username.lstrip("@") if username else None

    with closing(get_connection()) as connection:
        with connection:
            connection.execute(
                """
                INSERT INTO users (
                    user_id,
                    username,
                    first_name,
                    is_blocked,
                    message_count,
                    last_seen
                )
                VALUES (?, ?, ?, 0, 1, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = COALESCE(excluded.username, users.username),
                    first_name = COALESCE(excluded.first_name, users.first_name),
                    message_count = users.message_count + 1,
                    last_seen = excluded.last_seen
                """,
                (user_id, clean_username, first_name, now),
            )


def set_user_blocked(user_id: int, blocked: bool) -> bool:
    flag = 1 if blocked else 0

    with closing(get_connection()) as connection:
        with connection:
            cursor = connection.execute(
                """
                UPDATE users
                SET is_blocked = ?
                WHERE user_id = ?
                """,
                (flag, user_id),
            )
            if cursor.rowcount > 0:
                return True

            now = datetime.now(timezone.utc).isoformat()
            connection.execute(
                """
                INSERT INTO users (
                    user_id,
                    username,
                    first_name,
                    is_blocked,
                    message_count,
                    last_seen
                )
                VALUES (?, NULL, NULL, ?, 0, ?)
                """,
                (user_id, flag, now),
            )
            return True


def is_user_blocked(user_id: int) -> bool:
    with closing(get_connection()) as connection:
        cursor = connection.execute(
            "SELECT is_blocked FROM users WHERE user_id = ?",
            (user_id,),
        )
        row = cursor.fetchone()

    return bool(row and row[0] == 1)


def list_users(limit: int = 5, offset: int = 0) -> tuple[int, int, list[tuple]]:
    safe_limit = max(1, int(limit))
    safe_offset = max(0, int(offset))

    with closing(get_connection()) as connection:
        total_users = connection.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0]
        blocked_users = connection.execute(
            "SELECT COUNT(*) FROM users WHERE is_blocked = 1"
        ).fetchone()[0]
        rows = connection.execute(
            """
            SELECT user_id, username, first_name, is_blocked, message_count
            FROM users
            ORDER BY last_seen DESC
            LIMIT ? OFFSET ?
            """,
            (safe_limit, safe_offset),
        ).fetchall()

    return total_users, blocked_users, rows


def get_user_details(user_id: int) -> tuple | None:
    with closing(get_connection()) as connection:
        row = connection.execute(
            """
            SELECT user_id, username, first_name, is_blocked, message_count, last_seen
            FROM users
            WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()
        if not row:
            return None

        msg_rows = connection.execute(
            "SELECT COUNT(*) FROM messages WHERE user_id = ?",
            (user_id,),
        ).fetchone()[0]

    return (*row, msg_rows)


def save_message(user_id: int, role: str, content: str) -> None:
    created_at = datetime.now(timezone.utc).isoformat()

    with closing(get_connection()) as connection:
        with connection:
            connection.execute(
                """
                INSERT INTO messages (
                    user_id,
                    role,
                    content,
                    created_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (user_id, role, content, created_at),
            )


def get_history(user_id: int, limit: int = 20) -> list[dict[str, str]]:
    with closing(get_connection()) as connection:
        cursor = connection.execute(
            """
            SELECT role, content
            FROM messages
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, limit),
        )
        rows = cursor.fetchall()

    rows.reverse()

    return [
        {
            "role": role,
            "content": content,
        }
        for role, content in rows
    ]


def clear_history(user_id: int) -> None:
    with closing(get_connection()) as connection:
        with connection:
            connection.execute(
                "DELETE FROM messages WHERE user_id = ?",
                (user_id,),
            )


def clear_all_history() -> None:
    with closing(get_connection()) as connection:
        with connection:
            connection.execute("DELETE FROM messages")
