# evals

Can a language model fix the Django database settings for a case that fails
behind a pooler? Each case is one failing row from the main table: the error as
a user would report it, the Django settings and the pooler config. The answer
is a change to the settings. To grade it I run a pytest test with the new
settings. No keyword matching and no model as judge.

`run.py` asks a Claude model for the fix and grades each answer. The answers in
`answers/` are written by hand, to check that the grader does the right thing.

## Files

- `cases/` one case per file. First one is `pgdog_with_hold.json`
  (`iterator()` in autocommit behind PgDog in transaction mode)
- `answers/` hand written answers
- `grade.py` checks the rules, then runs `check_case.py` 3 times
- `check_case.py` the case as a pytest test, 6 clients at once
- `run.py` asks a model, grades each answer and saves it to `results/`
- `results/` every model answer with its result, tokens and cost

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

To ask a model you need an Anthropic API key in `ANTHROPIC_API_KEY`. I keep
mine in a file outside the repo and load it first.

```
pip install -r evals/requirements.txt
cd evals
python run.py cases/pgdog_with_hold.json --model claude-opus-5-5 --effort high --repeats 5
```

The model has to answer in a fixed JSON shape (an explanation and a list of
changes), so a formatting slip can't fail an answer. If the model refuses or
runs out of tokens the answer counts as INVALID. There is no fallback to
another model, so every answer comes from the model named in the command.

## Model results (PgDog 8617c551, Django 6.1.4, psycopg 3.3.9)

| Model | Effort | Passed | Fixes it chose | Cost for 5 |
|---|---|---|---|---|
| claude-opus-5-5 | high | 5/5 | `DISABLE_SERVER_SIDE_CURSORS` 4, `USER: pgdog_session` 1 | $0.11 |
| claude-sonnet-5-5 | high | 5/5 | `USER: pgdog_session` 3, `DISABLE_SERVER_SIDE_CURSORS` 2 | $0.05 |
| claude-haiku-5-5 | high | 5/5 | `USER: pgdog_session` 4, `DISABLE_SERVER_SIDE_CURSORS` 1 | $0.004 |

All 15 answers pass, so this case can't tell the models apart. The
explanations differ more than the fixes. All five Opus explanations bring in
round robin or the replica as a reason the FETCH lands on another backend.
That can happen, but it is not needed for the bug: PgBouncer has no replica
and fails the same way, because in transaction mode another client gets the
server connection that holds the cursor. Sonnet and Haiku name transaction
pooling as the cause in all ten answers. The grader only checks the fix, not
the reason.

## Hand written answers (same versions)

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

- Only one case, and it is too easy: every model passes. It grows with the
  main table.
- Django docs already explain this case, so good models will probably pass it.
