"""Clone the pinned repositories and build one verified starting copy per task.

    data/repos/<repo>/            pinned clone
    data/venvs/<repo>/            virtualenv used for verification
    data/tasks/<repo>/<task>/     starting copy the agent sees (its own git repo)
    data/tasks/manifest.json      what was done to each copy and how it was verified

Every copy is verified before it is accepted:
  debugging      the planted bug makes 1-30 tests in the target test file fail
  refactoring    the messy module still passes the full suite
  writing_tests  with the test file removed, the rest of the suite still passes
  adding_auth    the auth module does not exist yet
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from ..config import Config
from . import messify as messify_mod
from . import mutate
from .check import failures

IGNORE = shutil.ignore_patterns(".git", ".venv", "__pycache__", "*.egg-info", ".pytest_cache",
                                ".tox", ".mypy_cache", "build", "dist")


def sh(cmd, cwd=None, timeout=1800, env=None, check=True) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, cmd))} failed ({p.returncode}):\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    return p


def clone(repo: dict, dest: Path) -> None:
    if (dest / ".git").exists():
        head = sh(["git", "rev-parse", "HEAD"], cwd=dest).stdout.strip()
        if head == repo["commit"]:
            return
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    sh(["git", "init", "-q"], cwd=dest)
    sh(["git", "remote", "add", "origin", repo["url"]], cwd=dest)
    sh(["git", "fetch", "-q", "--depth", "1", "origin", repo["commit"]], cwd=dest)
    sh(["git", "checkout", "-q", "FETCH_HEAD"], cwd=dest)
    head = sh(["git", "rev-parse", "HEAD"], cwd=dest).stdout.strip()
    if head != repo["commit"]:
        raise RuntimeError(f"{repo['name']}: expected {repo['commit']}, got {head}")


def make_venv(repo: dict, src: Path, venv: Path) -> Path:
    py = venv / "bin" / "python"
    marker = venv / ".atf-installed"
    stamp = json.dumps([repo["commit"], repo["install"]])
    if marker.exists() and marker.read_text() == stamp:
        return py
    if venv.exists():
        shutil.rmtree(venv)
    sh([sys.executable, "-m", "venv", str(venv)])
    sh([str(py), "-m", "pip", "install", "-q", "--upgrade", "pip"])
    sh([str(py), "-m", "pip", "install", "-q", "pytest", *repo["install"]], cwd=src)
    marker.write_text(stamp)
    return py


def env_for(copy: Path) -> dict:
    """Import the copy's code, not the clone the venv was installed from."""
    env = dict(os.environ)
    paths = [str(copy / "src"), str(copy)]
    env["PYTHONPATH"] = os.pathsep.join(paths + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env.pop("ANTHROPIC_API_KEY", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def pytest(py: Path, copy: Path, target: str | None = None, timeout: int = 900,
           known: set[str] = frozenset()):
    """Run pytest in a copy. Returns (exit_code, output, new_failures).

    exit_code is 0 when every failure is a known (pre-existing) one.
    """
    cmd = [str(py), "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider"]
    if target:
        cmd.append(target)
    try:
        p = subprocess.run(cmd, cwd=copy, capture_output=True, text=True, timeout=timeout, env=env_for(copy))
        code, out = p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        return -1, "timeout", set()
    new = failures(out) - set(known)
    if code in (1, 2) and failures(out) and not new:
        code = 0
    return code, out, new


def fresh_copy(src: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest, ignore=IGNORE)


def commit_baseline(copy: Path) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": "atf", "GIT_AUTHOR_EMAIL": "atf@localhost",
           "GIT_COMMITTER_NAME": "atf", "GIT_COMMITTER_EMAIL": "atf@localhost"}
    sh(["git", "init", "-q", "-b", "main"], cwd=copy)
    sh(["git", "add", "-A"], cwd=copy)
    sh(["git", "commit", "-q", "-m", "Starting state"], cwd=copy, env=env)


def build_debugging(repo, clone_dir, copy, py, seed, known, max_tries=80, max_failing=30) -> dict:
    module = clone_dir / repo["module"]
    source = module.read_text()
    tried = 0
    for m in mutate.ordered_candidates(source, seed):
        if tried >= max_tries:
            break
        tried += 1
        fresh_copy(clone_dir, copy)
        (copy / repo["module"]).write_text(mutate.apply(source, m))
        code, out, new = pytest(py, copy, repo["test_file"], timeout=180, known=known)
        # exit 1 = tests ran and some failed (2 would be a collection/import error)
        if code == 1 and 1 <= len(new) <= max_failing:
            return {"ok": True, "mutation": m.describe(), "failing_tests": sorted(new), "tried": tried}
    return {"ok": False, "reason": f"no mutation produced 1-{max_failing} failing tests after {tried} tries"}


def build_refactoring(repo, clone_dir, copy, py, known) -> dict:
    fresh_copy(clone_dir, copy)
    path = copy / repo["module"]
    messy, renamed = messify_mod.messify(path.read_text())
    path.write_text(messy)
    code, out, new = pytest(py, copy, known=known)
    if code != 0:
        return {"ok": False, "reason": "messy module fails the suite", "new_failures": sorted(new),
                "tail": out[-1500:]}
    return {"ok": True, "renamed_locals": renamed}


def build_writing_tests(repo, clone_dir, copy, py, known) -> dict:
    fresh_copy(clone_dir, copy)
    (copy / repo["test_file"]).unlink()
    code, out, new = pytest(py, copy, known=known)
    if code not in (0, 5):
        return {"ok": False, "reason": "suite fails without the test file", "tail": out[-1500:]}
    return {"ok": True}


def build_adding_auth(repo, clone_dir, copy, py, known) -> dict:
    fresh_copy(clone_dir, copy)
    if (copy / repo["auth_module"]).exists():
        return {"ok": False, "reason": "auth module already exists"}
    return {"ok": True}


def prepare(cfg: Config, only: list[str] | None = None, log=print) -> dict:
    repos_dir, tasks_dir = cfg.path("repos"), cfg.path("tasks")
    venvs = cfg.path("data") / "venvs"
    manifest_path = tasks_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    for i, repo in enumerate(cfg.repos):
        name = repo["name"]
        if only and name not in only:
            continue
        log(f"[{name}] clone {repo['commit'][:10]}")
        clone_dir = repos_dir / name
        clone(repo, clone_dir)
        py = make_venv(repo, clone_dir, venvs / name)
        code, out, _ = pytest(py, clone_dir, repo["test_file"])
        full_code, full_out, _ = pytest(py, clone_dir)
        known = failures(out) | failures(full_out)
        entry = {"commit": repo["commit"], "known_failures": sorted(known), "tasks": {}}
        # A run that errors before any test executes (bad install, missing
        # plugin) has no FAILED lines; treat that as a broken repo.
        broken = (full_code not in (0, 1)) or (full_code == 1 and not known) or code not in (0, 1)
        if known:
            log(f"[{name}] {len(known)} test(s) already fail at the pinned commit; ignored when judging runs")
        if broken:
            log(f"[{name}] ERROR baseline test run is broken (target={code}, full={full_code})")
            entry["baseline_tail"] = full_out[-1500:]
            entry["tasks"] = {t: {"ok": False, "reason": "baseline broken"} for t in cfg.tasks}
            manifest[name] = entry
            continue
        for task in cfg.tasks:
            copy = tasks_dir / name / task / "repo"
            log(f"[{name}] build {task}")
            if task == "debugging":
                res = build_debugging(repo, clone_dir, copy, py, cfg["seed"] + i, known)
            elif task == "refactoring":
                res = build_refactoring(repo, clone_dir, copy, py, known)
            elif task == "writing_tests":
                res = build_writing_tests(repo, clone_dir, copy, py, known)
            else:
                res = build_adding_auth(repo, clone_dir, copy, py, known)
            if res["ok"]:
                commit_baseline(copy)
                # Kept next to (not inside) the copy, so the agent never sees them.
                (copy.parent / "PROMPT.txt").write_text(cfg.prompt(task, repo) + "\n")
                (copy.parent / "known_failures.txt").write_text("\n".join(sorted(known)) + "\n")
            log(f"[{name}] {task}: {'ok' if res['ok'] else 'FAILED ' + res.get('reason', '')}")
            entry["tasks"][task] = res
        manifest[name] = entry
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, indent=2))
    return manifest


def ready_pairs(cfg: Config) -> list[tuple[str, str]]:
    """(repo, task) pairs whose starting copy was built and verified."""
    manifest = json.loads((cfg.path("tasks") / "manifest.json").read_text())
    return [(r, t) for r, e in manifest.items() for t, res in e["tasks"].items() if res.get("ok")]
