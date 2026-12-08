"""Count open cursors on each server connection behind a pooler.

    POOLER_PORT=6433 python scripts/count_cursors.py

pg_cursors only shows the cursors of the current session. So 8 clients each
open a transaction at the same time: in transaction mode that gives each one
its own server connection. Each client then counts the cursors on its server.
Run it after the failing WITH HOLD test with KEEP_CURSORS=1, which skips the
RECONNECT at the end of the tests, to see the cursors that test leaves behind.
"""

import os
import threading

import psycopg

PORT = int(os.environ.get("POOLER_PORT", "6432"))
DSN = f"host=127.0.0.1 port={PORT} dbname=pgdog user=pgdog password=pgdog"
CLIENTS = 8

counts = {}
everyone_counted = threading.Barrier(CLIENTS)


def client():
    with psycopg.connect(DSN) as conn:
        pid, count = conn.execute(
            "SELECT pg_backend_pid(), count(*) FROM pg_cursors"
        ).fetchone()
        counts[pid] = count
        # Hold the transaction open until every client has counted.
        everyone_counted.wait(timeout=10)


threads = [threading.Thread(target=client) for _ in range(CLIENTS)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()

for pid, count in sorted(counts.items()):
    print(f"server pid {pid}: {count} cursors")
print(f"total: {sum(counts.values())} cursors on {len(counts)} server connections")
