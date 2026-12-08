"""Django QuerySet.iterator() behind a Postgres pooler.

iterator() reads with a server side cursor. In autocommit Django declares it
WITH HOLD, so every FETCH has to reach the server connection that ran DECLARE.

The tests don't need many threads or luck. They read one chunk, then a second
client opens a transaction while the first client is between two FETCHes. Both
PgDog and PgBouncer (default config) hand out the most recently used idle
server connection, so the second client gets the connection with the cursor if
the first client gave it back. Then the next FETCH of the first client goes to
another connection.

See https://github.com/pgdogdev/pgdog/issues/1889 for PgDog.
"""

import os

import django
import psycopg
import pytest
from django.conf import settings
from django.db import connections, models, transaction
from pooler import PORT, check_healthy, reconnect

ROWS = 1000
CHUNK = 100

BASE = {
    "ENGINE": "django.db.backends.postgresql",
    "HOST": "127.0.0.1",
    "PORT": PORT,
    "NAME": "pgdog",
    "USER": "pgdog",
    "PASSWORD": "pgdog",
}

if not settings.configured:
    settings.configure(
        DATABASES={
            "default": BASE,
            "second": BASE,
            "session": {**BASE, "USER": "pgdog_session"},
            "session_second": {**BASE, "USER": "pgdog_session"},
            "client_side": {**BASE, "DISABLE_SERVER_SIDE_CURSORS": True},
        },
        INSTALLED_APPS=[],
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
    )
    django.setup()


class Item(models.Model):
    value = models.TextField()

    class Meta:
        app_label = "pooler_compat"
        db_table = "iterator_items"
        managed = False


@pytest.fixture(scope="module", autouse=True)
def items():
    with connections["default"].cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS iterator_items")
        cur.execute(
            "CREATE TABLE iterator_items (id BIGSERIAL PRIMARY KEY, value TEXT NOT NULL)"
        )
        cur.execute(
            "INSERT INTO iterator_items (value) "
            "SELECT 'row ' || g FROM generate_series(1, %s) AS g",
            [ROWS],
        )
    yield
    with connections["default"].cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS iterator_items")
    connections.close_all()

    # The failing test leaves its WITH HOLD cursor open on a server connection.
    # RECONNECT replaces the server connections so nothing is left behind.
    # KEEP_CURSORS=1 skips it, to look at the leftover cursors.
    if not os.environ.get("KEEP_CURSORS"):
        reconnect()


def read_all(alias, second_alias):
    """Read every row with iterator(). After the first chunk, a second client
    runs a write in a transaction, so it holds a server connection while the
    first client asks for the next chunk. A write makes sure PgDog sends it to
    the primary, where the cursor is."""
    rows = Item.objects.using(alias).iterator(chunk_size=CHUNK)
    count = 0
    for _ in rows:
        count += 1
        if count == CHUNK:
            break
    with transaction.atomic(using=second_alias):
        Item.objects.using(second_alias).filter(id=-1).update(value="x")
        for _ in rows:
            count += 1
    return count


def test_iterator_inside_transaction():
    with transaction.atomic():
        assert read_all("default", "second") == ROWS
    check_healthy()


def test_iterator_session_mode_user():
    assert read_all("session", "session_second") == ROWS
    check_healthy()


def test_iterator_client_side_cursors():
    assert read_all("client_side", "second") == ROWS
    check_healthy()


@pytest.mark.xfail(
    reason="the pooler can send FETCH for a WITH HOLD cursor to another server connection",
    raises=psycopg.errors.InvalidCursorName,
    strict=True,
)
def test_iterator_autocommit_with_hold():
    assert read_all("default", "second") == ROWS
