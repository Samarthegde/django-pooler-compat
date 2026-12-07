"""Grade one answer for one eval case. No model yet: the answer is a JSON file.

    python grade.py cases/pgdog_with_hold.json answers/known_fix.json

An answer looks like {"changes": {"KEY": value}}. Each key is set in the case's
DATABASES["default"]; a value of null removes the key.

1. Rules first. Only keys in ALLOWED may change, and OPTIONS may not point the
   connection somewhere else. Going around the pooler is not a fix.
2. Then pytest. check_case.py runs the case's workload with the new settings,
   RUNS times. The answer passes only if every run passes, because one run can
   pass by luck.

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


def apply_changes(case, answer):
    """Return (new settings, None) or (None, reason it is rejected)."""
    changes = answer.get("changes")
    if not isinstance(changes, dict):
        return None, "the answer has no 'changes' object"

    not_allowed = sorted(set(changes) - ALLOWED)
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
         str(HERE / "check_case.py")],
        env=env, capture_output=True, text=True, timeout=120,
    )
    lines = result.stdout.strip().splitlines()
    return result.returncode == 0, lines[-1] if lines else result.stderr[-200:]


def main():
    case = json.loads(Path(sys.argv[1]).read_text())
    answer = json.loads(Path(sys.argv[2]).read_text())
    name = f"{case['id']} / {Path(sys.argv[2]).stem}"

    settings, reason = apply_changes(case, answer)
    if reason:
        print(f"REJECTED  {name}: {reason}")
        return 2

    runs = [run_once(case, settings) for _ in range(RUNS)]
    passed = sum(ok for ok, _ in runs)
    verdict = "PASS" if passed == RUNS else "FAIL"
    print(f"{verdict:9} {name}: {passed}/{RUNS} runs passed")
    for ok, line in runs:
        print(f"          {'ok  ' if ok else 'fail'} {line}")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
