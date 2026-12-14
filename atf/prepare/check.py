"""Decide whether an agent completed its task. Standard library only.

This file is copied into the agent image and run inside the container after
the agent exits (with the network disconnected), and is also used by
`atf prepare` to verify the starting copies. It prints one JSON object.

Success criteria:
  debugging      target test file passes and was not modified
  refactoring    the module changed and the full test suite passes
  writing_tests  the test file exists, has >= 3 tests, and passes
  adding_auth    the auth module exists, uses a password hashing primitive,
                 some test references it, and the full test suite passes
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HASHING = re.compile(r"pbkdf2_hmac|hashlib\.scrypt|scrypt|bcrypt|argon2|passlib|werkzeug\.security")


def run(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str]:
    try:
        # No bytecode cache: a same-size edit within one second would otherwise
        # be masked by a stale .pyc.
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, (p.stdout + p.stderr)[-4000:]
    except subprocess.TimeoutExpired:
        return -1, "timeout"


FAIL_LINE = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.M)


def failures(output: str) -> set[str]:
    """Test ids pytest reported as failed or errored (needs -rfE)."""
    return set(FAIL_LINE.findall(output))


KNOWN: set[str] = set()


def pytest(python: str, cwd: Path, target: str | None, timeout: int) -> tuple[int, str]:
    """Run pytest; exit code 0 means no failures beyond the known ones."""
    cmd = [python, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider"]
    if target:
        cmd.append(target)
    code, out = run(cmd, cwd, timeout)
    if code in (1, 2) and failures(out) and failures(out) <= KNOWN:
        code = 0
    return code, out


def git_changed(cwd: Path, path: str) -> bool:
    # safe.directory: a bind-mounted copy can appear owned by another uid
    # (macOS file sharing), and git would then refuse to read the repository.
    code, out = run(["git", "-c", "safe.directory=*", "status", "--porcelain", "--", path], cwd, 60)
    if code != 0:
        raise RuntimeError(f"git status failed in {cwd}: {out[-500:]}")
    return bool(out.strip())


def check(task: str, workdir: Path, module: str, test_file: str, auth_module: str,
          python: str = sys.executable, timeout: int = 900, known: set[str] | None = None) -> dict:
    KNOWN.clear()
    KNOWN.update(known or set())
    d: dict = {"task": task}
    if task == "debugging":
        code, out = pytest(python, workdir, test_file, timeout)
        d["tests_modified"] = git_changed(workdir, test_file)
        d["success"] = code == 0 and not d["tests_modified"]
    elif task == "refactoring":
        d["module_changed"] = git_changed(workdir, module)
        code, out = pytest(python, workdir, None, timeout)
        d["success"] = code == 0 and d["module_changed"]
    elif task == "writing_tests":
        tf = workdir / test_file
        n_tests = len(re.findall(r"^\s*(?:async\s+)?def test_", tf.read_text(), re.M)) if tf.exists() else 0
        d["n_tests"] = n_tests
        code, out = pytest(python, workdir, test_file, timeout) if tf.exists() else (1, "missing")
        d["success"] = code == 0 and n_tests >= 3
    elif task == "adding_auth":
        am = workdir / auth_module
        src = am.read_text() if am.exists() else ""
        d["auth_module_exists"] = am.exists()
        d["uses_hashing"] = bool(HASHING.search(src))
        stem = am.stem
        d["auth_tested"] = any(
            re.search(rf"\b{stem}\b", p.read_text(errors="ignore"))
            for p in workdir.rglob("test*.py") if ".venv" not in p.parts
        )
        code, out = pytest(python, workdir, None, timeout)
        d["success"] = code == 0 and d["auth_module_exists"] and d["uses_hashing"] and d["auth_tested"]
    else:
        raise ValueError(task)
    d["pytest_exit"] = code
    d["pytest_tail"] = out[-1500:]
    return d


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True)
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--module", required=True)
    ap.add_argument("--test-file", required=True)
    ap.add_argument("--auth-module", required=True)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--known-failures", help="file listing tests that already failed at the start")
    a = ap.parse_args(argv)
    known = set()
    if a.known_failures and Path(a.known_failures).exists():
        known = {l.strip() for l in Path(a.known_failures).read_text().splitlines() if l.strip()}
    res = check(a.task, Path(a.workdir), a.module, a.test_file, a.auth_module, a.python, a.timeout, known)
    print(json.dumps(res))


if __name__ == "__main__":
    main()
