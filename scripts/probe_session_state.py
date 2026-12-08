"""Which session features survive transaction pooling?

Each probe uses the same hand-off as the tests: client A runs a first
statement, client B starts a transaction (and so takes the server connection
A just used), then A runs a second statement on whatever connection it gets.
The WITH HOLD cursor is the control: it is known to fail in transaction mode,
so if it passes, the hand-off did not happen.

    POOLER=pgbouncer POOLER_PORT=6433 python scripts/probe_session_state.py
"""

import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import pooler  # noqa: E402


def connect(user, **kwargs):
    return psycopg.connect(
        f"host=127.0.0.1 port={pooler.PORT} dbname=pgdog user={user} password=pgdog",
        autocommit=True, **kwargs,
    )


def handoff(first, second, user):
    a, b = connect(user), connect(user)
    try:
        first(a)
        with b.transaction():
            b.execute("UPDATE probe_dummy SET x = x + 1")
            try:
                return "ok: " + repr(second(a))
            except psycopg.Error as error:
                return f"ERROR {type(error).__name__}: {str(error).splitlines()[0]}"
    finally:
        a.close()
        b.close()


def show_timeout(conn):
    return conn.execute("SHOW statement_timeout").fetchone()[0]


PROBES = {
    "with_hold_cursor": (
        lambda a: a.execute("DECLARE c CURSOR WITH HOLD FOR SELECT 1"),
        lambda a: a.execute("FETCH 1 FROM c").fetchone(),
    ),
    "temp_table": (
        lambda a: a.execute("CREATE TEMP TABLE t (x int)"),
        lambda a: a.execute("INSERT INTO t VALUES (1)").rowcount,
    ),
    "advisory_lock": (
        lambda a: a.execute("SELECT pg_advisory_lock(42)"),
        lambda a: a.execute("SELECT pg_advisory_unlock(42)").fetchone()[0],
    ),
    "set": (
        lambda a: a.execute("SET statement_timeout = '1234ms'"),
        show_timeout,
    ),
    "prepared": (
        lambda a: a.execute("SELECT %s::int + 1", [1], prepare=True),
        lambda a: a.execute("SELECT %s::int + 1", [1], prepare=True).fetchone()[0],
    ),
}


def main():
    with connect("pgdog_session") as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS probe_dummy (x int)")
        if not conn.execute("SELECT 1 FROM probe_dummy").fetchone():
            conn.execute("INSERT INTO probe_dummy VALUES (0)")

    for user in ("pgdog", "pgdog_session"):
        for name, (first, second) in PROBES.items():
            pooler.reconnect()
            result = handoff(first, second, user)
            if name == "advisory_lock":
                with connect("pgdog_session") as conn:
                    held = conn.execute(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'"
                    ).fetchone()[0]
                result += f" | advisory locks still held: {held}"
            if name == "set":
                with connect(user) as conn:
                    result += f" | next client sees: {show_timeout(conn)}"
            print(f"{pooler.POOLER:9} {user:13} {name:16} {result}")

        pooler.reconnect()
        try:
            with connect(user, options="-c statement_timeout=4321") as conn:
                result = "ok: " + show_timeout(conn)
        except psycopg.Error as error:
            result = f"ERROR {type(error).__name__}: {str(error).splitlines()[0]}"
        print(f"{pooler.POOLER:9} {user:13} {'startup_option':16} {result}")
    pooler.reconnect()


if __name__ == "__main__":
    main()
