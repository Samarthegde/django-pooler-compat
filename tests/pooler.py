"""The few things that differ per pooler. Chosen with environment variables.

POOLER       pgdog (default) or pgbouncer
POOLER_PORT  port the pooler listens on (default 6432)
"""

import os

import psycopg

POOLER = os.environ.get("POOLER", "pgdog")
PORT = int(os.environ.get("POOLER_PORT", "6432"))

ADMIN_LOGIN = {
    "pgdog": "dbname=admin user=admin password=pgdog",
    "pgbouncer": "dbname=pgbouncer user=pgdog password=pgdog",
}


def admin():
    """Connection to the pooler's admin console."""
    return psycopg.connect(
        f"{ADMIN_LOGIN[POOLER]} host=127.0.0.1 port={PORT}", autocommit=True
    )


def reconnect():
    """Ask the pooler to replace its server connections."""
    conn = admin()
    conn.execute("RECONNECT")
    conn.close()


def check_healthy():
    """PgDog counts broken server connections in SHOW POOLS (out_of_sync).

    PgBouncer has no such column, so there is nothing to check there.
    """
    if POOLER != "pgdog":
        return
    conn = admin()
    cur = conn.execute("SHOW POOLS")
    column = [desc[0] for desc in cur.description].index("out_of_sync")
    for pool in cur.fetchall():
        assert pool[column] == 0
    conn.close()
