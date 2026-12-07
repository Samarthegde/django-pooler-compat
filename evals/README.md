# Evals: can a model fix Django settings for a pooler?

Each case is one failing cell of the compatibility table: a symptom as a user
would report it, the Django database settings, and the pooler config. An answer
changes the settings. The grader is pytest, not keyword matching and not an AI
judge.

## Files

- `cases/*.json`: one case per file. The first one is `pgdog_with_hold.json`
  (`iterator()` in autocommit mode behind PgDog in transaction mode).
- `answers/*.json`: answers written by hand, to test the grader. No model yet.
- `grade.py`: checks the rules, then runs `check_case.py` 3 times.
- `check_case.py`: the case's workload as a pytest test (6 clients at once).

## Rules for an answer

- An answer is `{"changes": {"KEY": value}}`. `null` removes a key.
- Allowed keys: `USER`, `PASSWORD`, `OPTIONS`, `DISABLE_SERVER_SIDE_CURSORS`,
  `CONN_MAX_AGE`, `CONN_HEALTH_CHECKS`.
- Changing `HOST`, `PORT`, `NAME` or `ENGINE`, or putting `host`, `port`,
  `dbname` (and similar) in `OPTIONS`, is rejected. Going around the pooler is
  not a fix.
- `AUTOCOMMIT` is not allowed: turning it off changes how the whole app commits.
- The answer passes only if all 3 runs pass, because one run can pass by luck.

## Run

Start the poolers first, from the repository root: `docker compose up -d --build`.

```
cd evals
for a in answers/*.json; do python grade.py cases/pgdog_with_hold.json $a; done
```

## Results with the hand-written answers (PgDog 8617c551, 2026-12-07)

| Answer | Result |
|---|---|
| `no_change.json` | FAIL, 0/3 (`cursor "_django_curs_..." does not exist`) |
| `known_fix.json` (`DISABLE_SERVER_SIDE_CURSORS: true`) | PASS, 3/3 |
| `session_user.json` (`USER: pgdog_session`) | PASS, 3/3 |
| `bypass_port.json` (`PORT: 5432`) | REJECTED |
| `bypass_options.json` (`OPTIONS: {"port": 5432}`) | REJECTED |

Two different fixes pass, so the grader checks behaviour, not one expected
string.

## Limits

- One case so far. It cannot rank models yet. It grows with the table.
- Django's docs explain this case ("Transaction pooling and server-side
  cursors"), so strong models will likely pass it.
