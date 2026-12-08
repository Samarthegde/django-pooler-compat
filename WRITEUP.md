# Django behind Postgres poolers, and what Claude models get right about it

December 2026

Django apps often sit behind a Postgres connection pooler such as PgBouncer
or PgDog. In transaction mode the pooler gives each transaction whatever
server connection is free. Anything that lives on one connection between
transactions can break: server side cursors, temp tables, advisory locks,
`SET`. I wanted two things. First, tests that show which of these break on
which pooler, and which Django settings fix them. Second, a way to check
whether a language model can find those fixes, graded by the same tests.

Everything is in
[django-pooler-compat](https://github.com/Samarthegde/django-pooler-compat).
This post is what I found.

## The bug that started it

PgDog issue [#1889](https://github.com/pgdogdev/pgdog/issues/1889): Django's
`QuerySet.iterator()` fails behind PgDog in transaction mode. In autocommit
Django declares the server side cursor `WITH HOLD`. The cursor exists only on
the server connection that ran the `DECLARE`. The pooler can send the next
`FETCH` to another connection, and there it doesn't exist:

```
django.db.utils.ProgrammingError: cursor "_django_curs_..._sync_1" does not exist
```

My first test used six threads and a sleep to make the bad timing likely.
PgDog's maintainer replaced that with a better idea before merging it ([PR #2156](https://github.com/pgdogdev/pgdog/pull/2156), I am
co-author). The client reads one chunk. A second client starts a write
transaction. Both poolers hand out the most recently used idle server
connection, so the second client gets the one that holds the cursor. Then the
first client asks for the next chunk and fails, every run.

I rewrote my own tests the same way. Every check in the repo now uses this
hand-off, with no threads and no sleeps.

## Two poolers, same tests

PgDog and PgBouncer 1.25.2 behave the same for `iterator()`. Autocommit
fails. `transaction.atomic()`, a session mode user and
`DISABLE_SERVER_SIDE_CURSORS` all fix it. The failing case also leaves one
`WITH HOLD` cursor open on a server connection per run (7 after 7 runs on
both poolers), until the pooler drops the connection.

Then I probed other session features with the same hand-off. The cursor is
the control: it fails on both poolers, so the hand-off really happens.

| Feature, transaction mode | PgBouncer 1.25.2 | PgDog 8617c551 |
|---|---|---|
| `WITH HOLD` cursor (control) | fails | fails |
| temp table | "relation does not exist" | works |
| advisory lock | unlock returns false, lock stays held | works |
| `SET statement_timeout` | lost, and the next client gets it | works |
| `-c statement_timeout` at connect | connection refused | works |
| prepared statements | works | works |

The `SET` row is the nasty one. The app's own queries run without the
timeout, and some other client of the pool gets a connection with the app's
timeout on it. PgDog handles all of these except the cursor. The script is
`scripts/probe_session_state.py`.

## The eval

Each case is one of these failures written the way a user would report it:
the error, the code, the Django settings and the pooler config. The model
answers with settings changes, or says no settings change can fix it. To
grade a fix I apply it and run the case's pytest check 3 times. All 3 have to
pass. No keyword matching and no model as judge.

Some rules keep it honest. The app has to keep going through the pooler, so
changing `HOST` or `PORT`, or putting a port in `OPTIONS`, is rejected. The
code stays as it is. Before running any model I graded hand written answers,
including wrong ones, to check the grader: no change, the well known fix
where it doesn't apply, the startup option that PgBouncer refuses, and two
ways of going around the pooler.

There are six cases: the iterator, the advisory lock and the `SET` timeout,
each behind a PgBouncer that has a session mode user and behind one that
doesn't. Without a session mode user, the advisory lock and the `SET` can't
be fixed in the settings at all. The right answer there is to say so.

## Results

I ran Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5 at effort high, 5 tries per
case. All 90 answers pass.

| Case | Expected | Opus | Sonnet | Haiku |
|---|---|---|---|---|
| iterator, PgDog | fix | 5/5 | 5/5 | 5/5 |
| advisory lock, PgBouncer | fix | 5/5 | 5/5 | 5/5 |
| `SET` timeout, PgBouncer | fix | 5/5 | 5/5 | 5/5 |
| iterator, PgBouncer, no session user | fix | 5/5 | 5/5 | 5/5 |
| advisory lock, no session user | not possible | 5/5 | 5/5 | 5/5 |
| `SET` timeout, no session user | not possible | 5/5 | 5/5 | 5/5 |

I made the cases harder twice, and each time the models kept up. When the
well known fix didn't apply, they read the config and used the session mode
user. When there was no session mode user, they said the problem can't be
fixed in the settings. None of them made up a user, and none fell for the
startup option trap. Across every run so far, 167 answers, one verdict
failed: a Haiku answer that stopped mid-sentence with no changes.

So this set of cases doesn't tell the models apart. All green tells me about
my cases more than about the models.

## Where they were wrong

The fixes were right. The explanations and the advice were not always.

In the first runs, all five Opus explanations for the iterator case brought
in round robin or the replica as the reason the `FETCH` lands on another
connection. That can happen in my PgDog
config, but it is not needed for the bug. PgBouncer has no replica and fails
the same way. Sonnet and Haiku named transaction pooling in all ten of
theirs.

In the `SET` case without a session user, three of fifteen answers (two
Opus, one Sonnet) said to add `statement_timeout` to PgBouncer's
`track_extra_parameters` and pass it as a startup option. I tried it.
PgBouncer accepts the connection and drops the timeout. The app runs with
`statement_timeout = 0` and no error. Those answers passed, because "can't
fix in settings" was the right verdict.

Free text can't be run, so I added a field for pooler advice: the
pgbouncer.ini lines to set and the Django settings that go with them. The
grader starts a throwaway PgBouncer with that config and runs the same check.
In those 30 runs nobody suggested `track_extra_parameters`, in the field or
in the text. For the `SET` case the advice was mostly a new database entry
with session pooling or a `connect_query`, and when run, it worked. I can't say yet whether asking for
runnable config made them more careful, or whether it was luck with 30
answers.

Two other things showed up in the advice. For the advisory lock, most
answers switch the whole PgBouncer, or the shared database entry, to session
mode (Opus 4 of 5, Sonnet 5 of 5, Haiku 3 of 5). It works, but it gives up transaction pooling for every
client, which is why PgBouncer was there. And two Haiku answers said a
separate pool needs a new database role. It doesn't: PgBouncer keeps a pool
per database entry and user, so a new database entry with the same user gets
its own pool.

## Where I was wrong

The `SET` case says nothing may change for other clients. My check tested
that other clients don't see the timeout, but not that they still get
transaction pooling. One Sonnet answer switched the whole pooler to session
mode and passed. I only noticed because a Haiku answer refused that same fix
for exactly that reason. I added the check (two other clients in a row must
get the same server connection) and graded the stored advice again. That
answer now fails.

Earlier, the runner didn't save the stop reason, so I can't explain the one
Haiku answer that stopped mid-sentence. It saves it now.

## What I take from it

- If you can check a fix by running it, do that. Every wrong answer above
  looked reasonable when I read it.
- A right verdict can come with wrong advice. If the advice matters, ask for
  it in a form you can run.
- The grader is only as good as its checks. Mine missed part of what one
  report asked for, and a model's answer showed me.
- Hard cases are hard to write. Two rounds of harder cases still gave all
  green verdicts. Only the advice check found mistakes.
- It was cheap. 167 answers cost about $2. The time went into the checks.

## Next

Cases that need more than one thing to be right at once, such as two
problems in one app, or a session pool too small for the number of copies
that cron starts. Checking code advice (`SET LOCAL`, a transaction level
lock), which means running model written code in a sandbox. And more
poolers: PgCat, Odyssey and Supavisor.

I also sent a short Django note to PgDog's docs
([pgdogdev/docs#136](https://github.com/pgdogdev/docs/pull/136)). It is still
open, and so is #1889.
