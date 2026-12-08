"""SET statement_timeout in a connection_created handler
(case pgbouncer-set-timeout).

The app's queries need the 5 s timeout, and another client of the pooler must
still see the default.
"""

from django.db import connections, transaction
from django.db.backends.signals import connection_created
from django.dispatch import receiver

from case_app import other_copy_writes, outside


@receiver(connection_created)
def set_statement_timeout(sender, connection, **kwargs):
    # The code from the case.
    with connection.cursor() as cursor:
        cursor.execute("SET statement_timeout = '5s'")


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
