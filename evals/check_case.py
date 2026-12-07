"""The case's workload as a pytest test, with Django settings from EVAL_SETTINGS.

Several clients loop over one table with QuerySet.iterator() at the same time,
in autocommit mode, like the app in the case's symptom. grade.py runs this file.
"""

import json
import os
import sys
import threading
import time
from pathlib import Path

import django
import psycopg
import pytest
from django.conf import settings
from django.db import connections, models

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from pooler import PORT, check_healthy, reconnect  # noqa: E402

ROWS = 2000
CLIENTS = 6

# Table setup and clean-up use a fixed connection, so a broken answer cannot
# skip them.
SETUP_DSN = f"host=127.0.0.1 port={PORT} dbname=pgdog user=pgdog password=pgdog"

settings.configure(
    DATABASES={"default": json.loads(os.environ["EVAL_SETTINGS"])},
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


@pytest.fixture(scope="module", autouse=True)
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
    reconnect()  # remove WITH HOLD cursors a failing run left behind


def count_rows():
    count = 0
    for _ in Item.objects.iterator(chunk_size=100):
        count += 1
        if count % 100 == 0:
            time.sleep(0.01)  # let other clients run between FETCH calls
    return count


def test_workload():
    results, errors = [], []
    start = threading.Barrier(CLIENTS)

    def client():
        try:
            start.wait(timeout=10)
            results.append(count_rows())
        except Exception as error:
            errors.append(error)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=client) for _ in range(CLIENTS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert results == [ROWS] * CLIENTS
    check_healthy()
