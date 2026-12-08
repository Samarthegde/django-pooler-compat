# evals

Can a language model fix the Django database settings for a case that fails
behind a pooler? Each case is one failing row from the main table: the error as
a user would report it, the Django settings and the pooler config. The answer
is a change to the settings. To grade it I run a pytest test with the new
settings. No keyword matching and no model as judge.

There is no model call yet. The answers in `answers/` are written by hand, to
check that the grader does the right thing.

## Files

- `cases/` one case per file. First one is `pgdog_with_hold.json`
  (`iterator()` in autocommit behind PgDog in transaction mode)
- `answers/` hand written answers
- `grade.py` checks the rules, then runs `check_case.py` 3 times
- `check_case.py` the case as a pytest test, 6 clients at once

## Rules

- An answer looks like `{"changes": {"KEY": value}}`. `null` removes a key.
- Allowed keys: `USER`, `PASSWORD`, `OPTIONS`, `DISABLE_SERVER_SIDE_CURSORS`,
  `CONN_MAX_AGE`, `CONN_HEALTH_CHECKS`.
- Changing `HOST`, `PORT`, `NAME` or `ENGINE` is rejected, and so is putting
  `host`, `port`, `dbname` and similar inside `OPTIONS`. Connecting straight to
  Postgres is not a fix.
- `AUTOCOMMIT` is not allowed, turning it off changes how the whole app commits.
- All 3 runs have to pass, since one run can pass by luck.

## Running

Start the poolers first, from the repo root: `docker compose up -d --build`.

```
cd evals
for a in answers/*.json; do python grade.py cases/pgdog_with_hold.json $a; done
```

## Results (PgDog 8617c551, Django 6.1.4, psycopg 3.3.9)

| Answer | Result |
|---|---|
| `no_change.json` | FAIL 0/3 (`cursor "_django_curs_..." does not exist`) |
| `known_fix.json` (`DISABLE_SERVER_SIDE_CURSORS: true`) | PASS 3/3 |
| `session_user.json` (`USER: pgdog_session`) | PASS 3/3 |
| `bypass_port.json` (`PORT: 5432`) | REJECTED |
| `bypass_options.json` (`OPTIONS: {"port": 5432}`) | REJECTED |

Two different fixes pass, so it checks what actually happens and not one
expected answer.

## Limits

- Only one case, so it can't compare models yet. It grows with the main table.
- Django docs already explain this case, so good models will probably pass it.
