"""Walk the run plan, unattended, for as long as it takes.

  * Resumable: every attempt is appended to data/runs.csv; finished runs are
    skipped on restart.
  * Usage limits: a run that hits a subscription usage limit is not a failure.
    The driver sleeps until the reported reset (or a default) and retries it.
  * Real failures (agent error, timeout, harness error) are retried up to
    collection.max_retries times, then marked failed_final.
  * Safety stop: if more than error_pause_threshold of the last error_window
    attempts failed for real, the driver writes data/PAUSED with the reason and
    exits, so someone can look before more usage is spent.
  * Concurrency: collection.concurrency sessions run at once (default 1).
  * Clean stop: `touch data/STOP` finishes the sessions in flight, then exits.
  * data/status.txt always holds a one-screen summary.
"""
from __future__ import annotations

import csv
import json
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..config import Config
from . import plan as plan_mod
from .run_session import HarnessError, preflight, run_session

RUN_FIELDS = ["run_id", "attempt", "round", "agent", "repo", "task", "status", "success",
              "started_at", "ended_at", "duration_s", "agent_exit", "n_tool_calls", "num_turns",
              "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens",
              "agent_version", "model", "model_reported", "pcap_bytes", "retry_after_s", "error"]
FINAL = {"ok", "agent_error_final", "failed_final"}
REAL_FAILURES = {"agent_error", "timeout", "harness_error"}


class Paths:
    def __init__(self, cfg: Config, pilot: bool = False):
        d = cfg.path("data")
        self.plan = d / ("pilot_plan.csv" if pilot else "run_plan.csv")
        self.runs = d / ("pilot_runs.csv" if pilot else "runs.csv")
        self.captures = cfg.path("captures") if not pilot else d / "pilot_captures"
        self.status = d / ("pilot_status.txt" if pilot else "status.txt")
        self.paused = d / "PAUSED"
        self.stop = d / "STOP"
        self.state = d / ("pilot_state.json" if pilot else "collection_state.json")


def read_attempts(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def append_attempt(path: Path, rec: dict) -> None:
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=RUN_FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerow(rec)


def final_status(attempts: list[dict], max_retries: int) -> dict[str, str]:
    """run_id -> final status, for runs that need no more attempts."""
    by_run: dict[str, list] = {}
    for a in attempts:
        by_run.setdefault(a["run_id"], []).append(a)
    done = {}
    for rid, rows in by_run.items():
        if any(r["status"] == "ok" for r in rows):
            done[rid] = "ok"
        elif sum(r["status"] in REAL_FAILURES for r in rows) > max_retries:
            done[rid] = "failed_final"
    return done


def write_status(paths: Paths, plan: list[dict], attempts: list[dict], max_retries: int,
                 note: str = "") -> None:
    done = final_status(attempts, max_retries)
    ok = Counter(r["task"] for r in plan if done.get(r["run_id"]) == "ok")
    failed = sum(v == "failed_final" for v in done.values())
    limited = sum(a["status"] == "usage_limited" for a in attempts)
    succ = [a for a in attempts if a["status"] == "ok"]
    rounds_done = 0
    for k in sorted({r["round"] for r in plan}):
        if all(r["run_id"] in done for r in plan if r["round"] == k):
            rounds_done = k + 1
        else:
            break
    lines = [
        f"updated: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"runs finished: {len(done)}/{len(plan)}  (ok {sum(v == 'ok' for v in done.values())}, failed {failed})",
        f"complete rounds: {rounds_done}/{max(r['round'] for r in plan) + 1 if plan else 0}",
        "ok per task: " + ", ".join(f"{t}={ok.get(t, 0)}" for t in sorted({r['task'] for r in plan})),
        f"usage-limit waits so far: {limited}",
        f"task success rate (ok runs): "
        f"{sum(a['success'] == 'True' for a in succ)}/{len(succ)}",
    ]
    if note:
        lines.append(note)
    paths.status.write_text("\n".join(lines) + "\n")


def collect(cfg: Config, pilot: bool = False, log=print, sleep=time.sleep) -> int:
    """Run (or resume) the plan. Returns a shell exit code."""
    paths = Paths(cfg, pilot)
    c = cfg["collection"]
    max_retries = int(c["max_retries"])
    if paths.paused.exists() and not pilot:
        log(f"PAUSED: {paths.paused.read_text().strip()}\nRemove {paths.paused} to resume.")
        return 3
    plan = plan_mod.read(paths.plan)
    for agent in sorted({r["agent"] for r in plan}):
        problems = preflight(cfg, agent)
        if problems:
            log("Preflight failed:\n  " + "\n  ".join(problems))
            return 2
    state = json.loads(paths.state.read_text()) if paths.state.exists() else {}
    state.setdefault("started_at", datetime.now(timezone.utc).isoformat())
    paths.state.write_text(json.dumps(state, indent=2))
    deadline = datetime.fromisoformat(state["started_at"]) + timedelta(days=float(c["max_wallclock_days"]))

    # Up to `concurrency` sessions run at once, each in its own container and
    # network. Only this thread touches runs.csv. Creating data/STOP lets the
    # sessions in flight finish and then exits cleanly.
    workers = max(1, int(c.get("concurrency", 1)))
    pool = ThreadPoolExecutor(max_workers=workers)
    running: dict = {}   # future -> (run, attempt number)
    hold = None          # (exit code, note) once no new runs may start

    def submit(run, attempts):
        n_prev = sum(a["run_id"] == run["run_id"] for a in attempts)
        log(f"[{run['order']}] {run['run_id']} (attempt {n_prev + 1})")
        running[pool.submit(run_session, cfg, run, paths.captures, log)] = (run, n_prev + 1)

    try:
        while True:
            attempts = read_attempts(paths.runs)
            done = final_status(attempts, max_retries)
            busy = {r["run_id"] for r, _ in running.values()}
            todo = [r for r in plan if r["run_id"] not in done and r["run_id"] not in busy]
            write_status(paths, plan, attempts, max_retries,
                         note=f"in flight: {len(running)}" + (f"; {hold[1]}" if hold else ""))
            if hold is None:
                if paths.stop.exists():
                    hold = (0, f"STOPPED by {paths.stop}")
                elif datetime.now(timezone.utc) > deadline:
                    hold = (0, "STOPPED: wall-clock limit reached; analyze complete rounds only")
            if hold is None:
                for run in todo[:workers - len(running)]:
                    submit(run, attempts)
            if not running:
                if hold is not None:
                    write_status(paths, plan, read_attempts(paths.runs), max_retries, note=hold[1])
                    log(hold[1])
                    return hold[0]
                if not todo:
                    log("Plan complete.")
                    return 0
            finished, _ = wait(list(running), return_when=FIRST_COMPLETED)
            limited = []
            for fut in finished:
                run, attempt = running.pop(fut)
                try:
                    rec = fut.result()
                except HarnessError as e:
                    rec = {**run, "status": "harness_error", "error": str(e)[:500]}
                rec["attempt"] = attempt
                append_attempt(paths.runs, rec)
                log(f"    {run['run_id']} -> {rec['status']} success={rec.get('success')} "
                    f"{rec.get('duration_s', '?')}s tools={rec.get('n_tool_calls', '?')}")
                if rec["status"] == "usage_limited":
                    limited.append(rec)

            if limited:
                # let the other sessions finish, then wait out the limit once
                for fut in list(running):
                    run, attempt = running.pop(fut)
                    try:
                        rec = fut.result()
                    except HarnessError as e:
                        rec = {**run, "status": "harness_error", "error": str(e)[:500]}
                    rec["attempt"] = attempt
                    append_attempt(paths.runs, rec)
                wait_s = max(int(r.get("retry_after_s") or c["usage_limit_default_sleep_s"]) for r in limited)
                until = datetime.now(timezone.utc) + timedelta(seconds=wait_s)
                write_status(paths, plan, read_attempts(paths.runs), max_retries,
                             note=f"WAITING for usage limit reset until {until.isoformat(timespec='minutes')}")
                log(f"    usage limit; sleeping {wait_s // 60} min")
                sleep(wait_s)
                continue

            recent = [a for a in read_attempts(paths.runs) if a["status"] != "usage_limited"]
            recent = recent[-int(c["error_window"]):]
            if hold is None and not pilot and len(recent) >= int(c["error_window"]):
                rate = sum(a["status"] in REAL_FAILURES for a in recent) / len(recent)
                if rate > float(c["error_pause_threshold"]):
                    reason = (f"{rate:.0%} of the last {len(recent)} attempts failed "
                              f"(threshold {float(c['error_pause_threshold']):.0%}); see {paths.runs}")
                    paths.paused.write_text(reason + "\n")
                    log("PAUSED: " + reason)
                    hold = (3, "PAUSED: " + reason)
    finally:
        pool.shutdown(wait=True)
