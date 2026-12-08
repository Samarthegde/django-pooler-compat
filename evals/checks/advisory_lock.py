"""A session advisory lock taken and released in autocommit
(case pgbouncer-advisory-lock).

"default" takes the lock, "other" runs a short write transaction while the job
runs, then "default" releases the lock. The release has to work and the lock
must not stay behind on a server connection.
"""

from django.db import connections, transaction

from case_app import other_copy_writes, outside

JOB_LOCK = 4242


def test_lock_is_released():
    with connections["default"].cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [JOB_LOCK])
        assert cursor.fetchone()[0]
    with transaction.atomic(using="other"):
        other_copy_writes()
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [JOB_LOCK])
            unlocked = cursor.fetchone()[0]
    connections.close_all()

    held = outside(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = %s",
        [JOB_LOCK],
    )[0]
    assert unlocked, "pg_advisory_unlock ran on a connection without the lock"
    assert held == 0, "the lock is still held by a server connection"
