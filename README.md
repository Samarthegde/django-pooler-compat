# django-pooler-compat

Which Django ORM features work behind a Postgres connection pooler, and which
settings fix the ones that break?

Every result in the table comes from a pytest test you can run yourself with
one `docker compose up`. Each test runs several clients at the same time,
because many pooler problems only show up under concurrency.

## Results

Django 5.1.7, psycopg 3.2.6, pooler in transaction mode unless the row says
otherwise. Each cell is 6 runs of the test file.

| Feature | PgDog (8617c551) | PgBouncer 1.25.2 |
|---|---|---|
| `QuerySet.iterator()` inside `transaction.atomic()` | pass | pass |
| `QuerySet.iterator()`, user in session mode | pass | pass |
| `QuerySet.iterator()` with `DISABLE_SERVER_SIDE_CURSORS: True` | pass | pass |
| `QuerySet.iterator()` in autocommit (Django's default) | **fails** | **fails** |

### Why `iterator()` fails in autocommit

In autocommit mode Django declares a server-side cursor `WITH HOLD`. The cursor
lives on the one server connection that ran `DECLARE`. In transaction mode the
pooler may send the next `FETCH` to a different server connection, where the
cursor does not exist:

```
django.db.utils.ProgrammingError: cursor "_django_curs_..._sync_1" does not exist
```

Sometimes the error says `portal` instead of `cursor`. That happens when the
failure hits right after `DECLARE`, before the first `FETCH`.

Any of the three passing rows fixes it. Django's docs recommend
`DISABLE_SERVER_SIDE_CURSORS` for transaction pooling.

PgDog tracks this in
[pgdogdev/pgdog#1889](https://github.com/pgdogdev/pgdog/issues/1889).

### Leftover cursors

The failing case also leaves `WITH HOLD` cursors open on server connections,
because the client never gets to close them. They stay until the pooler closes
those connections.

| | PgDog | PgBouncer |
|---|---|---|
| Cursors left after 7 runs of the failing test | 31, on 6 connections | 13, on 4 connections |
| After the admin command `RECONNECT` | 0 | 0 |

PgDog's `SHOW POOLS` still reports `out_of_sync = 0` while these cursors are
open. To count them yourself, use `scripts/count_cursors.py`.

## Run it

You need Docker and Python 3.12.

```
docker compose up -d --build
python -m venv .venv
.venv/bin/pip install -r requirements.txt
cd tests
POOLER=pgdog     POOLER_PORT=6432 ../.venv/bin/pytest -v
POOLER=pgbouncer POOLER_PORT=6433 ../.venv/bin/pytest -v
```

Expected: `3 passed, 1 xfailed` for each pooler. The failing case is marked
`xfail`; run with `--runxfail` to see the error.

| Pooler | Port | Admin console |
|---|---|---|
| PgDog | 6432 | database `admin`, user `admin` |
| PgBouncer | 6433 | database `pgbouncer`, user `pgdog` |

Both use database `pgdog`, user `pgdog` (transaction mode) and user
`pgdog_session` (session mode). All passwords are `pgdog`. The PgDog config has
a primary and a replica entry with round-robin load balancing, like PgDog's own
integration tests.

## Layout

- `docker-compose.yml`: Postgres 16, PgBouncer and PgDog.
- `poolers/`: one folder of config per pooler.
- `tests/pooler.py`: the small part that differs per pooler (admin login,
  health check), chosen with `POOLER` and `POOLER_PORT`.
- `tests/test_iterator.py`: the `iterator()` tests.
- `scripts/count_cursors.py`: counts cursors on each server connection.
- `evals/`: can a language model fix the Django settings for a failing cell?
  Graded by the same kind of pytest test, not by keywords. See
  `evals/README.md`.

## Limits

- Two poolers and one feature so far. More poolers (PgCat, Odyssey,
  Supavisor) and more features (`select_for_update`, advisory locks,
  `LISTEN`/`NOTIFY`, prepared statements, session settings, temporary tables)
  are planned.
- One Postgres behind both poolers. The PgDog "replica" is the same server.
- Results are for the versions above. Poolers change fast.

## License

MIT
