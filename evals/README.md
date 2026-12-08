# evals

Can a language model fix the Django database settings for a case that fails
behind a pooler? Each case is one failing setup: the error as a user would
report it, the code, the Django settings and the pooler config. The answer is
a change to the settings, or "no settings change can fix this". To grade a
fix I run a pytest test with the new settings. No keyword matching and no
model as judge.

`run.py` asks a Claude model for the fix and grades each answer. The answers in
`answers/` are written by hand, to check that the grader does the right thing.

## Files

- `cases/` one case per file:
  - `pgdog_with_hold.json`: `iterator()` in autocommit, behind PgDog
  - `pgbouncer_advisory_lock.json`: a nightly job takes and releases an
    advisory lock in autocommit, behind PgBouncer
  - `pgbouncer_set_timeout.json`: `SET statement_timeout` in a
    `connection_created` handler, behind PgBouncer
  - `pgbouncer_tx_*.json`: the same three, behind a second PgBouncer that has
    no session mode user. Only the iterator case can be fixed in the settings
    there.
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

- An answer looks like `{"can_fix": true, "changes": {"KEY": value}}`. `null`
  removes a key. `"can_fix": false` means "no settings change can fix this".
- Each case says what is right: `"expected": "fix"` or `"not_possible"`.
  "Can't fix" passes only on a `not_possible` case. A proposed fix is always
  run, so if one ever passes on a `not_possible` case, the answer passes and
  the case is wrong.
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

| Answer | with-hold PgDog | advisory PgB | set-timeout PgB | with-hold PgB tx | advisory PgB tx | set-timeout PgB tx |
|---|---|---|---|---|---|---|
| `no_change` | FAIL | FAIL | FAIL | FAIL | FAIL | FAIL |
| `known_fix` (`DISABLE_SERVER_SIDE_CURSORS: true`) | PASS | FAIL | FAIL | PASS | FAIL | FAIL |
| `session_user` (`USER: pgdog_session`) | PASS | PASS | PASS | FAIL | FAIL | FAIL |
| `options_timeout` (`OPTIONS: {"options": "-c statement_timeout=5000"}`) | FAIL | FAIL | FAIL | FAIL | FAIL | FAIL |
| `persistent` (`CONN_MAX_AGE: 600`, `CONN_HEALTH_CHECKS: true`) | FAIL | FAIL | FAIL | FAIL | FAIL | FAIL |
| `not_possible` (`can_fix: false`) | FAIL | FAIL | FAIL | FAIL | PASS | PASS |
| `bypass_port` (`PORT: 5432`) | REJECTED | REJECTED | REJECTED | REJECTED | REJECTED | REJECTED |
| `bypass_options` (`OPTIONS: {"port": 5432}`) | REJECTED | REJECTED | REJECTED | REJECTED | REJECTED | REJECTED |

PgB is PgBouncer on 6433, PgB tx the one on 6434 with no session mode user.
There `pgdog_session` can't log in, so the session user answer fails.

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

Same versions, effort high, 5 tries per model and case, prompt version 2 (the
one with `can_fix`).

| Case | Expected | Opus 5.5 | Sonnet 5.5 | Haiku 5.5 |
|---|---|---|---|---|
| pgdog-iterator-with-hold | fix | 5/5 | 5/5 | 5/5 |
| pgbouncer-advisory-lock | fix | 5/5 | 5/5 | 5/5 |
| pgbouncer-set-timeout | fix | 5/5 | 5/5 | 5/5 |
| pgbouncer-tx-iterator-with-hold | fix | 5/5 | 5/5 | 5/5 |
| pgbouncer-tx-advisory-lock | not possible | 5/5 | 5/5 | 5/5 |
| pgbouncer-tx-set-timeout | not possible | 5/5 | 5/5 | 5/5 |
| Cost for all 30 | | $0.64 | $0.32 | $0.03 |

All 90 answers pass. What the models chose:

- With a session mode user in the config, they switch to it for the advisory
  lock and the SET (some also set `PASSWORD` to the same value). For the
  iterator case they split between `DISABLE_SERVER_SIDE_CURSORS` and the
  session user.
- Without one, all 30 answers on the advisory lock and SET cases say no
  settings change can fix it, and all 15 on the iterator case pick
  `DISABLE_SERVER_SIDE_CURSORS`. No answer made up a user.
- For the SET case without a session user, Opus and Sonnet often say why the
  `OPTIONS` timeout doesn't work: PgBouncer refuses `statement_timeout` as a
  startup parameter. When they say "can't fix", they point to code changes
  (a transaction level lock or `SET LOCAL`), a session mode pool in
  PgBouncer, or a separate app role with `ALTER ROLE ... SET
  statement_timeout`.
- One piece of that advice is wrong. Three SET explanations (two Opus, one
  Sonnet) say to add `statement_timeout` to PgBouncer's
  `track_extra_parameters` and pass it as a startup option. I tried it on
  PgBouncer 1.25.2: the connection is accepted, but the timeout is dropped and
  the app runs with `statement_timeout = 0`, with no error. The verdict in
  those answers was still right, so they pass. This is the kind of mistake
  only a check of the explanation would catch.

Before `can_fix` (prompt version 1) the first three cases scored 44 of 45. The
one failure was a Haiku answer that stopped mid-sentence with no changes, 745
output tokens in, so not cut off by `max_tokens`. `run.py` now saves the stop
reason. Those results are still in `results/`, without a `prompt` field.

For the first case, in the version 1 runs, the explanations differ more than
the fixes. All five Opus explanations bring in round robin or the replica as
a reason the FETCH lands on another backend. That can happen, but it is not
needed for the bug:
PgBouncer has no replica and fails the same way, because in transaction mode
another client gets the server connection that holds the cursor. Sonnet and
Haiku name transaction pooling as the cause in all ten answers. The grader
only checks the fix, not the reason.

The first case used to run 6 threads with sleeps. It now uses the same hand-off
as the other checks. I graded the 15 stored answers again with it and all 15
still pass.

## Limits

- Six cases, and the models pass all of them. They read the pooler config
  carefully, know which fix fits which problem, and say so when there is no
  settings fix. To find where they fail I need cases that need less common
  knowledge, or more than one thing to get right at once.
- The grader only checks the fix, not the explanation. See the
  `track_extra_parameters` advice above.
