"""Shared setup for the checks.

The Django settings come from EVAL_SETTINGS (the case's settings with the
answer applied). They are used for two aliases, "default" and "other", which
stand for two copies of the app running at the same time.
"""

import json
import os
import sys
from pathlib import Path

import django
import psycopg
import pytest
from django.conf import settings
from django.db import connections, models

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from pooler import PORT, check_healthy, reconnect  # noqa: E402,F401

ROWS = 1000
CHUNK = 100

# Setup, clean-up and checks from outside the app use a fixed connection, so
# an answer can't change them.
SETUP_DSN = f"host=127.0.0.1 port={PORT} dbname=pgdog user=pgdog password=pgdog"

app_settings = json.loads(os.environ["EVAL_SETTINGS"])
settings.configure(
    DATABASES={"default": app_settings, "other": dict(app_settings)},
    INSTALLED_APPS=[],
    DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
)
django.setup()


class Item(models.Model):
    value = models.TextField()

    class Meta:
        app_label = "evals"
        db_table = "eval_items"
        managed = False


def outside(sql, params=None):
    """One statement from another client of the same pooler."""
    with psycopg.connect(SETUP_DSN, autocommit=True) as conn:
        return conn.execute(sql, params).fetchone()


def other_copy_writes():
    """Copy "other" starts a write transaction. In transaction pooling it gets
    the server connection that "default" used last (both poolers hand out the
    most recently used idle connection)."""
    Item.objects.using("other").filter(id=-1).update(value="x")


@pytest.fixture(autouse=True)
def items():
    with psycopg.connect(SETUP_DSN, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS eval_items")
        conn.execute(
            "CREATE TABLE eval_items (id BIGSERIAL PRIMARY KEY, value TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO eval_items (value) "
            "SELECT 'row ' || g FROM generate_series(1, %s) AS g",
            [ROWS],
        )
    yield
    connections.close_all()
    with psycopg.connect(SETUP_DSN, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS eval_items")
    # A failing run leaves cursors, locks or settings on server connections.
    reconnect()
