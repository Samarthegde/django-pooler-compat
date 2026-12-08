# django-pooler-compat

I wanted to know which Django ORM features work behind a Postgres connection
pooler, and which settings fix the ones that break. So I wrote pytest tests for
them and run the same tests against each pooler with docker compose.

Most pooler problems need a second client at the right moment. The tests
make that moment happen on purpose instead of hoping for it with many threads,
so every run gives the same result.

The `iterator()` tests are also part of PgDog's own test suite now
([pgdogdev/pgdog#2156](https://github.com/pgdogdev/pgdog/pull/2156)).

[WRITEUP.md](WRITEUP.md) is the short version of what I found, including how
three Claude models did on the eval.

## Results

Django 6.1.4, psycopg 3.3.9. Pooler in transaction mode unless the row says
session mode. 10 runs of the test file on each pooler. Django 5.1.7 with
psycopg 3.2.6 (what PgDog's own tests pin) gives the same results.

| Test | PgDog (8617c551) | PgBouncer 1.25.2 |
|---|---|---|
| `iterator()` inside `transaction.atomic()` | pass | pass |
| `iterator()` with a session mode user | pass | pass |
| `iterator()` with `DISABLE_SERVER_SIDE_CURSORS: True` | pass | pass |
| `iterator()` in autocommit (Django default) | fails | fails |

### iterator() in autocommit

In autocommit Django declares the server side cursor `WITH HOLD`. The cursor is
only on the server connection that ran the `DECLARE`. In transaction mode the
pooler can send the next `FETCH` to another server connection, and there the
cursor doesn't exist. The test reads one chunk, lets a second client take the
connection with the cursor, then asks for the next chunk:

```
django.db.utils.ProgrammingError: cursor "_django_curs_..._sync_1" does not exist
```

Sometimes it says `portal` instead of `cursor`. That one comes right after the
`DECLARE`, before any `FETCH`.

The three passing setups above all fix it. Django docs suggest
`DISABLE_SERVER_SIDE_CURSORS` for transaction pooling. For PgDog this is
issue [pgdogdev/pgdog#1889](https://github.com/pgdogdev/pgdog/issues/1889).

### Leftover cursors

The failing case also leaves `WITH HOLD` cursors open on the server
connections, because the client never closes them. They stay there until the
pooler closes that connection.

| | PgDog | PgBouncer |
|---|---|---|
| cursors left after 7 runs of the failing test | 7 | 7 |
| after admin `RECONNECT` | 0 | 0 |

On PgDog, `SHOW POOLS` still shows `out_of_sync = 0` with these cursors open.
One run leaves one cursor. To see them, run the failing test with
`KEEP_CURSORS=1` (skips the `RECONNECT` at the end) and then
`POOLER_PORT=6432 python scripts/count_cursors.py`.

## Running it

Needs Docker and Python 3.12.

```
docker compose up -d --build
python -m venv .venv
.venv/bin/pip install -r requirements.txt
cd tests
POOLER=pgdog     POOLER_PORT=6432 ../.venv/bin/pytest -v
POOLER=pgbouncer POOLER_PORT=6433 ../.venv/bin/pytest -v
```

You should get `3 passed, 1 xfailed` on both. The autocommit test is marked
xfail with `strict=True`, so if a pooler fixes it the run turns red and the
table needs an update. Use `--runxfail` to see the error.

PgDog is on port 6432 (admin: database `admin`, user `admin`) and PgBouncer on
6433 (admin: database `pgbouncer`, user `pgdog`). Both have database `pgdog`,
user `pgdog` in transaction mode and user `pgdog_session` in session mode.
Every password is `pgdog`. The PgDog config has a primary and a replica entry
with round robin, same as PgDog's own integration tests.

A second PgBouncer on 6434 has transaction mode only, with just the user
`pgdog`. The evals use it for cases where no session mode user exists.

## Files

- `docker-compose.yml` starts Postgres 16, two PgBouncers and PgDog
- `poolers/` has the config for each pooler
- `tests/pooler.py` is the part that changes per pooler (admin login, health
  check), picked with `POOLER` and `POOLER_PORT`
- `tests/test_iterator.py` has the iterator tests
- `scripts/count_cursors.py` counts open cursors on each server connection
- `scripts/probe_session_state.py` checks temp tables, advisory locks, `SET`,
  startup options and prepared statements with the same hand-off as the tests
- `evals/` checks if a language model can fix the Django settings for a
  failing case, graded by running a test. See `evals/README.md`

## Not covered yet

- Only two poolers and one feature with Django tests. Temp tables, advisory
  locks, `SET`, startup options and prepared statements are only probed with
  psycopg so far (`scripts/probe_session_state.py`, results in the write-up).
  I plan to add PgCat, Odyssey and Supavisor, and Django tests for these plus
  `select_for_update` and `LISTEN`/`NOTIFY`.
- Both poolers use the same single Postgres. The PgDog replica is the same
  server.
- Results are only for the versions above.

## License

MIT
