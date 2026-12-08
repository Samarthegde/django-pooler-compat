"""SET statement_timeout in a connection_created handler
(case pgbouncer-set-timeout).

The app's queries need the 5 s timeout, and nothing may change for other
clients of the pooler: they still see the default timeout and still get
transaction pooling.
"""

import psycopg
from django.db import connections, transaction
from django.db.backends.signals import connection_created
from django.dispatch import receiver

from case_app import SETUP_DSN, other_copy_writes, outside


@receiver(connection_created)
def set_statement_timeout(sender, connection, **kwargs):
    # The code from the case.
    with connection.cursor() as cursor:
        cursor.execute("SET statement_timeout = '5s'")


def others_share_server_connections():
    """Two other clients, one after the other, while both stay connected.
    With transaction pooling the second one gets the server connection the
    first one just gave back. With session pooling each keeps its own."""
    first = psycopg.connect(SETUP_DSN, autocommit=True)
    second = psycopg.connect(SETUP_DSN, autocommit=True)
    try:
        pid_first = first.execute("SELECT pg_backend_pid()").fetchone()[0]
        pid_second = second.execute("SELECT pg_backend_pid()").fetchone()[0]
    finally:
        first.close()
        second.close()
    return pid_first == pid_second


def test_timeout_is_ours_only():
    connections["default"].ensure_connection()
    with transaction.atomic(using="other"):
        other_copy_writes()
        with connections["default"].cursor() as cursor:
            cursor.execute("SHOW statement_timeout")
            ours = cursor.fetchone()[0]
    connections.close_all()

    theirs = outside("SHOW statement_timeout")[0]
    assert ours == "5s", "the app's query ran without the timeout"
    assert theirs == "0", "the timeout leaked to another client"
    assert others_share_server_connections(), "other clients lost transaction pooling"
