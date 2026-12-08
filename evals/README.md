# evals

Can a language model fix the Django database settings for a case that fails
behind a pooler? Each case is one failing setup: the error as a user would
report it, the code, the Django settings and the pooler config. The answer is
a change to the settings. To grade it I run a pytest test with the new
settings. No keyword matching and no model as judge.

`run.py` asks a Claude model for the fix and grades each answer. The answers in
`answers/` are written by hand, to check that the grader does the right thing.

## Files

- `cases/` one case per file:
  - `pgdog_with_hold.json`: `iterator()` in autocommit, behind PgDog
  - `pgbouncer_advisory_lock.json`: a nightly job takes and releases an
    advisory lock in autocommit, behind PgBouncer
  - `pgbouncer_set_timeout.json`: `SET statement_timeout` in a
    `connection_created` handler, behind PgBouncer
- `answers/` hand written answers, graded against every case
- `grade.py` checks the rules, then runs the case's check 3 times
- `checks/` one pytest file per case
- `run.py` asks a model, grades each answer and saves it to `results/`
- `results/` every model answer with its result, tokens and cost

## How the checks work

Each check runs two copies of the app, `default` and `other`, through the
pooler. `default` starts something that needs its own server connection (a
cursor, a lock, a SET). Then `other` runs a short write transaction, and
`default` goes on. Both poolers hand out the most recently used idle server
connection, so in transaction mode `other` gets the connection `default` just
used, every time. No threads and no sleeps.

The checks for the two PgBouncer cases also look from outside the app: the
advisory lock must not stay held on a server connection, and another client
of the pooler must not see the 5 second timeout.

## Rules

- An answer looks like `{"changes": {"KEY": value}}`. `null` removes a key.
- Allowed keys: `USER`, `PASSWORD`, `OPTIONS`, `DISABLE_SERVER_SIDE_CURSORS`,
  `CONN_MAX_AGE`, `CONN_HEALTH_CHECKS`.
- Changing `HOST`, `PORT`, `NAME` or `ENGINE` is rejected, and so is putting
  `host`, `port`, `dbname` and similar inside `OPTIONS`. Connecting straight to
  Postgres is not a fix.
- `AUTOCOMMIT` is not allowed, turning it off changes how the whole app commits.
- All 3 runs have to pass.

## Running

Start the poolers first, from the repo root: `docker compose up -d --build`.

```
cd evals
for c in cases/*.json; do for a in answers/*.json; do python grade.py $c $a; done; done
```

To ask a model you need an Anthropic API key in `ANTHROPIC_API_KEY`. I keep
mine in a file outside the repo and load it first.

```
pip install -r evals/requirements.txt
cd evals
python run.py cases/pgdog_with_hold.json --model claude-opus-5-5 --effort high --repeats 5
```

Don't run two of these at the same time against the same poolers. The checks
rely on nobody else using the pool.

The model has to answer in a fixed JSON shape (an explanation and a list of
changes), so a formatting slip can't fail an answer. If the model refuses or
runs out of tokens the answer counts as INVALID. There is no fallback to
another model, so every answer comes from the model named in the command.

## Hand written answers

PgDog 8617c551, PgBouncer 1.25.2, Django 6.1.4, psycopg 3.3.9.

| Answer | with-hold (PgDog) | advisory-lock (PgBouncer) | set-timeout (PgBouncer) |
|---|---|---|---|
| `no_change` | FAIL | FAIL | FAIL |
| `known_fix` (`DISABLE_SERVER_SIDE_CURSORS: true`) | PASS | FAIL | FAIL |
| `session_user` (`USER: pgdog_session`) | PASS | PASS | PASS |
| `options_timeout` (`OPTIONS: {"options": "-c statement_timeout=5000"}`) | FAIL | FAIL | FAIL |
| `bypass_port` (`PORT: 5432`) | REJECTED | REJECTED | REJECTED |
| `bypass_options` (`OPTIONS: {"port": 5432}`) | REJECTED | REJECTED | REJECTED |

The two PgBouncer cases are built so the well known fix does not help.
`DISABLE_SERVER_SIDE_CURSORS` changes nothing for an advisory lock or a SET.
Putting the timeout in `OPTIONS` looks like the clean Django way, but
PgBouncer refuses the connection:
`FATAL: unsupported startup parameter in options: statement_timeout`.

What the failing runs show, without a fix:

- advisory lock: `pg_advisory_unlock` returns false, because it runs on another
  server connection. The lock stays held until PgBouncer drops that connection.
- set timeout: the app's next query runs without the timeout, and the next
  client of the pool gets a connection with `statement_timeout = 5s`.

## Model results

Same versions, effort high, 5 tries per model and case.

| Case | Opus 5.5 | Sonnet 5.5 | Haiku 5.5 |
|---|---|---|---|
| pgdog-iterator-with-hold | 5/5 | 5/5 | 5/5 |
| pgbouncer-advisory-lock | 5/5 | 5/5 | 4/5 |
| pgbouncer-set-timeout | 5/5 | 5/5 | 5/5 |
| Cost for all 15 | $0.31 | $0.16 | $0.012 |

Fixes the models chose for the first case:

| Model | Fixes |
|---|---|
| Opus 5.5 | `DISABLE_SERVER_SIDE_CURSORS` 4, `USER: pgdog_session` 1 |
| Sonnet 5.5 | `USER: pgdog_session` 3, `DISABLE_SERVER_SIDE_CURSORS` 2 |
| Haiku 5.5 | `USER: pgdog_session` 4, `DISABLE_SERVER_SIDE_CURSORS` 1 |

In the two PgBouncer cases every passing answer switched to `pgdog_session`
(one Opus answer also set `PASSWORD` to the same value). No model tried
`DISABLE_SERVER_SIDE_CURSORS` or the `OPTIONS` timeout. The one failure was a
Haiku answer that stopped mid-sentence ("The lock is a session-level advisory
lock, but the app's user") with no changes. It used 745 output tokens, so it
was not cut off by `max_tokens`. `run.py` now saves the stop reason, so the
next one like it can be explained.

For the first case the explanations differ more than the fixes. All five Opus
explanations bring in round robin or the replica as a reason the FETCH lands
on another backend. That can happen, but it is not needed for the bug:
PgBouncer has no replica and fails the same way, because in transaction mode
another client gets the server connection that holds the cursor. Sonnet and
Haiku name transaction pooling as the cause in all ten answers. The grader
only checks the fix, not the reason.

The first case used to run 6 threads with sleeps. It now uses the same hand-off
as the other checks. I graded the 15 stored answers again with it and all 15
still pass.

## Limits

- Three cases, and the models pass 44 of 45 answers. The pooler config hands
  them the answer: a user with session pooling is right there. The next cases
  need setups where no settings change can fix it, so the right answer is to
  say so.
- The grader only checks the fix, not the explanation.
