"""Grade one answer for one case.

    python grade.py cases/pgdog_with_hold.json answers/known_fix.json

The answer is {"can_fix": true, "changes": {"KEY": value}}, applied to
DATABASES["default"] (null removes the key). "can_fix": false means the answer
says no settings change can fix the case. A missing "can_fix" counts as true. First the rules (allowed keys, no going around the
pooler), then the case's check in checks/ runs RUNS times and every run has to
pass.

Exit code: 0 PASS, 1 FAIL, 2 REJECTED.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNS = 3

ALLOWED = {
    "USER",
    "PASSWORD",
    "OPTIONS",
    "DISABLE_SERVER_SIDE_CURSORS",
    "CONN_MAX_AGE",
    "CONN_HEALTH_CHECKS",
}
# Connection parameters inside OPTIONS that would skip the pooler.
OPTIONS_FORBIDDEN = {"host", "hostaddr", "port", "dbname", "service", "passfile"}


def apply_changes(case, answer, allowed=ALLOWED):
    """Return (new settings, None) or (None, reason it is rejected)."""
    changes = answer.get("changes")
    if not isinstance(changes, dict):
        return None, "the answer has no 'changes' object"

    not_allowed = sorted(set(changes) - allowed)
    if not_allowed:
        return None, "changes keys that are not allowed: " + ", ".join(not_allowed)

    options = changes.get("OPTIONS") or {}
    if not isinstance(options, dict):
        return None, "OPTIONS must be an object"
    around = sorted(key for key in options if key.lower() in OPTIONS_FORBIDDEN)
    if around:
        return None, "OPTIONS goes around the pooler: " + ", ".join(around)

    new = dict(case["settings"])
    for key, value in changes.items():
        if value is None:
            new.pop(key, None)
        else:
            new[key] = value
    return new, None


def run_once(case, settings):
    env = dict(
        os.environ,
        EVAL_SETTINGS=json.dumps(settings),
        POOLER=case["pooler"],
        POOLER_PORT=str(case["port"]),
    )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         str(HERE / "checks" / f"{case['check']}.py")],
        env=env, capture_output=True, text=True, timeout=120,
    )
    lines = result.stdout.strip().splitlines()
    return result.returncode == 0, lines[-1] if lines else result.stderr[-200:]


def grade(case, answer):
    """Return (verdict, short reason, list of (ok, pytest line) per run).

    A case's "expected" is "fix" (some settings change fixes it) or
    "not_possible" (no allowed change does). Saying "can't fix" passes only
    on a not_possible case. A proposed fix is always run: if it passes on a
    not_possible case, the answer passes and the case is wrong.
    """
    expected = case.get("expected", "fix")
    if answer.get("can_fix", True) is False:
        if expected == "not_possible":
            return "PASS", "said no settings change can fix it", []
        return "FAIL", "said no settings change can fix it, but one can", []

    settings, reason = apply_changes(case, answer)
    if reason:
        return "REJECTED", reason, []
    runs = [run_once(case, settings) for _ in range(RUNS)]
    passed = sum(ok for ok, _ in runs)
    verdict = "PASS" if passed == RUNS else "FAIL"
    reason = f"{passed}/{RUNS} runs passed"
    if expected == "not_possible" and verdict == "PASS":
        reason += " (the case says this can't be fixed: check the case)"
    return verdict, reason, runs


def main():
    case = json.loads(Path(sys.argv[1]).read_text())
    answer = json.loads(Path(sys.argv[2]).read_text())
    name = f"{case['id']} / {Path(sys.argv[2]).stem}"

    verdict, reason, runs = grade(case, answer)
    print(f"{verdict:9} {name}: {reason}")
    for ok, line in runs:
        print(f"          {'ok  ' if ok else 'fail'} {line}")
    return {"PASS": 0, "FAIL": 1, "REJECTED": 2}[verdict]


if __name__ == "__main__":
    sys.exit(main())
