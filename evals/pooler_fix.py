"""Check the pooler advice in an answer by running it.

When an answer says no settings change can fix a PgBouncer case, it can also
say which pgbouncer.ini change would ("pooler_fix"). This starts a throwaway
PgBouncer with the case's config plus that change, points the app at it (with
the Django settings changes that go with the advice) and runs the case's check
against it. Same check, same 3 runs, no model as judge.

    python pooler_fix.py cases/pgbouncer_tx_set_timeout.json answers/advice/connect_query.json
"""

import configparser
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psycopg

import grade

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
IMAGE = "django-pooler-compat-pgbouncer"
NETWORK = "django-pooler-compat_default"
PORT = 6440

# [pgbouncer] keys an answer can't touch: where it listens and who may log in.
FIXED = {
    "listen_addr", "listen_port", "unix_socket_dir", "auth_type", "auth_file",
    "auth_hba_file", "auth_query", "auth_user", "admin_users", "stats_users",
    "logfile", "pidfile", "%include",
}
SECTIONS = {"databases", "users", "pgbouncer"}
# With pooler advice the app may also use a new database entry.
ALLOWED = grade.ALLOWED | {"NAME"}


def apply_ini(text, changes):
    """Return (new ini text, None) or (None, reason it is rejected)."""
    ini = configparser.ConfigParser(
        interpolation=None, delimiters=("=",), comment_prefixes=(";", "#"),
        strict=False,
    )
    ini.optionxform = str
    ini.read_string(text)
    for change in changes:
        section = change["section"].strip().strip("[]").strip().lower()
        key = change["key"].strip()
        value = change["value"].strip()
        if section not in SECTIONS:
            return None, f"unknown section [{section}]"
        if section == "pgbouncer" and key.lower() in FIXED:
            return None, f"[pgbouncer] {key} can't change"
        if section == "databases":
            params = dict(p.split("=", 1) for p in value.split() if "=" in p)
            if params.get("host") != "postgres" or params.get("port", "5432") != "5432":
                return None, f"database {key} must use host=postgres port=5432"
        if not ini.has_section(section):
            ini.add_section(section)
        ini.set(section, key, value)
    out = io.StringIO()
    ini.write(out)
    return out.getvalue(), None


def advice(answer):
    """The answer's pooler advice, or None if it gave none."""
    fix = answer.get("pooler_fix") or {}
    if not fix.get("ini_changes"):
        return None
    return fix


def wait_ready(name):
    """Return (True, None) when PgBouncer takes logins, else (False, why)."""
    for _ in range(40):
        state = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", name],
            capture_output=True, text=True,
        ).stdout.strip()
        if state != "true":
            logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
            lines = (logs.stdout + logs.stderr).strip().splitlines()
            return False, "PgBouncer did not start: " + (lines[-1] if lines else "no log")
        try:
            psycopg.connect(
                f"host=127.0.0.1 port={PORT} dbname=pgbouncer user=pgdog password=pgdog",
                connect_timeout=2,
            ).close()
            return True, None
        except psycopg.Error:
            time.sleep(0.25)
    return False, "PgBouncer did not take logins within 10 s"


def grade_advice(case, answer):
    """Return (verdict, reason, runs). Verdict is PASS, FAIL, REJECTED, NONE
    (no advice given) or "-" (advice not checked for this case)."""
    if case.get("pooler") != "pgbouncer" or answer.get("can_fix", True) is not False:
        return "-", "advice is only checked on PgBouncer cases answered with can_fix false", []
    fix = advice(answer)
    if fix is None:
        return "NONE", "no pooler advice", []

    settings, reason = grade.apply_changes(
        case, {"changes": fix.get("settings_changes") or {}}, allowed=ALLOWED
    )
    if reason:
        return "REJECTED", reason, []
    pooler_dir = ROOT / case["pooler_dir"]
    ini, reason = apply_ini((pooler_dir / "pgbouncer.ini").read_text(), fix["ini_changes"])
    if reason:
        return "REJECTED", reason, []

    name = f"eval-pooler-fix-{os.getpid()}"
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o755)
        (Path(tmp) / "pgbouncer.ini").write_text(ini)
        shutil.copy(pooler_dir / "userlist.txt", Path(tmp) / "userlist.txt")
        for f in ("pgbouncer.ini", "userlist.txt"):
            os.chmod(Path(tmp) / f, 0o644)
        subprocess.run(
            ["docker", "run", "-d", "--name", name, "--network", NETWORK,
             "-p", f"127.0.0.1:{PORT}:6432",
             "-v", f"{tmp}/pgbouncer.ini:/etc/pgbouncer/pgbouncer.ini:ro",
             "-v", f"{tmp}/userlist.txt:/etc/pgbouncer/userlist.txt:ro",
             IMAGE],
            check=True, capture_output=True,
        )
        try:
            ok, why = wait_ready(name)
            if not ok:
                return "FAIL", why, []
            moved = dict(case, port=PORT)
            settings = dict(settings, PORT=PORT)
            runs = [grade.run_once(moved, settings) for _ in range(grade.RUNS)]
        finally:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    passed = sum(ok for ok, _ in runs)
    verdict = "PASS" if passed == grade.RUNS else "FAIL"
    return verdict, f"{passed}/{grade.RUNS} runs passed", runs


def main():
    case = json.loads(Path(sys.argv[1]).read_text())
    answer = json.loads(Path(sys.argv[2]).read_text())
    verdict, reason, runs = grade_advice(case, answer)
    print(f"{verdict:9} {case['id']} / {Path(sys.argv[2]).stem}: {reason}")
    for ok, line in runs:
        print(f"          {'ok  ' if ok else 'fail'} {line}")


if __name__ == "__main__":
    main()
