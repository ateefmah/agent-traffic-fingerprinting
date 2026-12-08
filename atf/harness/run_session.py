"""Run one agent session in a fresh container and capture its traffic.

Order of operations for one run:
  1. copy the task's starting copy to data/work/<run_id>/repo
  2. create a dedicated Docker network and start the container on it
  3. install the repo into the container's venv (not captured)
  4. start tcpdump on the network's bridge interface (host side), so only this
     container's traffic is recorded and the orchestrator's own traffic never is
  5. run the agent with a timeout
  6. stop tcpdump, disconnect the network, run the checker inside the container
  7. save the diff, agent output and a JSON record; remove container and network

Requires root (for tcpdump) and a running Docker daemon.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from ..config import Config
from . import agent_output


class HarnessError(RuntimeError):
    pass


def _sh(cmd, timeout=600, check=True, **kw) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
    if check and p.returncode != 0:
        raise HarnessError(f"{' '.join(map(str, cmd))} -> {p.returncode}: {p.stderr[-1500:]}")
    return p


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def preflight(cfg: Config, agent: str) -> list[str]:
    """Problems that would make a run invalid or bill the wrong account."""
    problems = []
    if os.environ.get("ANTHROPIC_API_KEY"):
        problems.append("ANTHROPIC_API_KEY is set; unset it so runs use the subscription, not paid API credits")
    if os.geteuid() != 0:
        problems.append("must run as root (tcpdump needs it)")
    for tool in ("docker", "tcpdump", "git"):
        if not shutil.which(tool):
            problems.append(f"{tool} not found")
    if shutil.which("docker") and _sh(["docker", "info"], check=False, timeout=30).returncode != 0:
        problems.append("Docker daemon not reachable")
    a = cfg["agents"][agent]
    token = cfg.root / a["token_file"]
    if not token.exists() or not token.read_text().strip():
        problems.append(f"missing token file {a['token_file']} (create with `claude setup-token`)")
    if shutil.which("docker") and _sh(["docker", "image", "inspect", a["image"]], check=False, timeout=30).returncode:
        problems.append(f"image {a['image']} not built (run `atf build-image`)")
    return problems


def run_session(cfg: Config, run: dict, out_root: Path, log=print) -> dict:
    """Run one session. `run` has run_id, agent, repo, task. Returns the run record."""
    agent_cfg = cfg["agents"][run["agent"]]
    repo = cfg.repo(run["repo"])
    rid = run["run_id"]
    task_dir = cfg.path("tasks") / run["repo"] / run["task"]
    out = out_root / rid
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    work = cfg.path("work") / rid
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(task_dir / "repo", work / "repo", symlinks=True)
    (work / "run").mkdir()
    shutil.copy(task_dir / "PROMPT.txt", work / "run" / "PROMPT.txt")
    _sh(["chown", "-R", "1000:1000", str(work)])

    env_file = work / "agent.env"
    token = (cfg.root / agent_cfg["token_file"]).read_text().strip()
    lines = [f"{agent_cfg['token_env']}={token}"] + [f"{k}={v}" for k, v in agent_cfg.get("env", {}).items()]
    env_file.write_text("\n".join(lines) + "\n")
    os.chmod(env_file, 0o600)

    net = f"atf_{rid}"[:60]
    name = f"atfc_{rid}"[:60]
    pip_cache = cfg.path("data") / "pipcache"
    pip_cache.mkdir(parents=True, exist_ok=True)
    _sh(["chown", "1000:1000", str(pip_cache)])
    record = {**run, "started_at": now_iso(), "image": agent_cfg["image"], "model": agent_cfg["model"],
              "status": "harness_error", "success": None}
    tcpdump = None
    try:
        net_id = _sh(["docker", "network", "create", "--driver", "bridge", net]).stdout.strip()
        bridge = "br-" + net_id[:12]
        _sh(["docker", "run", "-d", "--name", name, "--network", net,
             "--env-file", str(env_file),
             "-v", f"{work / 'repo'}:/work", "-v", f"{work / 'run'}:/opt/atf-run:ro",
             "-v", f"{pip_cache}:/home/agent/.cache/pip",
             agent_cfg["image"], "sleep", "infinity"])
        env_file.unlink()  # the container has it now; do not keep the token on disk

        # 3. install the project (not captured)
        install = " ".join(shlex.quote(a) for a in repo["install"])
        setup = _sh(["docker", "exec", name, "bash", "-lc", f"cd /work && pip install -q {install}"],
                    check=False, timeout=900)
        if setup.returncode != 0:
            raise HarnessError("pip install failed in container: " + setup.stderr[-1500:])
        version = _sh(["docker", "exec", name, "bash", "-lc", agent_cfg["version_command"]],
                      check=False, timeout=60)
        record["agent_version"] = (version.stdout or version.stderr).strip()[:100]

        # 4. capture
        pcap = out / "capture.pcap"
        snap = str(cfg["collection"]["snaplen"])
        tcpdump = subprocess.Popen(["tcpdump", "-i", bridge, "-U", "-s", snap, "-w", str(pcap)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        _wait_listening(tcpdump)

        # 5. agent
        cmd = agent_cfg["command"].format(prompt_file="/opt/atf-run/PROMPT.txt", model=agent_cfg["model"])
        timeout_s = int(cfg["collection"]["run_timeout_s"])
        t0 = time.time()
        record["capture_started_at"] = now_iso()
        with open(out / "agent_output.jsonl", "w") as fo, open(out / "agent_stderr.txt", "w") as fe:
            p = subprocess.run(["docker", "exec", name, "bash", "-lc",
                                f"timeout -s INT {timeout_s} {cmd}"],
                               stdout=fo, stderr=fe, timeout=timeout_s + 120)
        record["duration_s"] = round(time.time() - t0, 2)
        record["agent_exit"] = p.returncode
        time.sleep(2)  # let trailing packets (FIN/ACK) arrive
    except Exception as e:  # recorded; cleanup below still runs
        record["error"] = f"{type(e).__name__}: {e}"[:800]
    finally:
        if tcpdump is not None:
            tcpdump.send_signal(signal.SIGINT)
            try:
                tcpdump.wait(timeout=30)
            except subprocess.TimeoutExpired:
                tcpdump.kill()

    try:
        if "agent_exit" in record:
            summary = agent_output.parse_stream((out / "agent_output.jsonl").read_text(errors="ignore"))
            stderr = (out / "agent_stderr.txt").read_text(errors="ignore")
            record.update({k: summary[k] for k in (
                "n_tool_calls", "num_turns", "is_error", "input_tokens", "output_tokens",
                "cache_read_tokens", "cache_creation_tokens", "cost_usd")})
            record["model_reported"] = summary["model"]
            record["tool_names"] = summary["tool_names"]
            if agent_output.usage_limited(summary, stderr):
                record["status"] = "usage_limited"
                record["retry_after_s"] = agent_output.reset_wait_seconds(
                    summary, stderr, int(cfg["collection"]["usage_limit_default_sleep_s"]))
                record["result_text"] = summary["result_text"][:500]
            elif record["agent_exit"] == 124 or record["agent_exit"] == 130:
                record["status"] = "timeout"
            elif record["agent_exit"] != 0 or summary["is_error"] or summary["n_events"] == 0:
                record["status"] = "agent_error"
                record["result_text"] = (summary["result_text"] or stderr[-500:])[:500]
            else:
                record["status"] = "ok"

            # 6. judge the result offline
            _sh(["docker", "network", "disconnect", "-f", net, name], check=False)
            kf = task_dir / "known_failures.txt"
            if kf.exists():
                _sh(["docker", "cp", str(kf), f"{name}:/tmp/known_failures.txt"], check=False)
            chk = _sh(["docker", "exec", name, "python", "/opt/atf/check.py", "--task", run["task"],
                       "--workdir", "/work", "--module", repo["module"], "--test-file", repo["test_file"],
                       "--auth-module", repo["auth_module"], "--known-failures", "/tmp/known_failures.txt"],
                      check=False, timeout=1200)
            try:
                verdict = json.loads(chk.stdout.strip().splitlines()[-1])
            except Exception:
                verdict = {"success": None, "error": chk.stderr[-500:]}
            (out / "check.json").write_text(json.dumps(verdict, indent=2))
            record["success"] = verdict.get("success")
            diff = _sh(["git", "-C", str(work / "repo"), "-c", "safe.directory=*", "diff", "HEAD"],
                       check=False)
            (out / "diff.patch").write_text(diff.stdout)
            record["pcap_bytes"] = (out / "capture.pcap").stat().st_size if (out / "capture.pcap").exists() else 0
    except Exception as e:  # keep the run record even if judging fails
        record["status"] = "harness_error"
        record["error"] = str(e)[:500]
    finally:
        _sh(["docker", "rm", "-f", name], check=False)
        _sh(["docker", "network", "rm", net], check=False)
        if env_file.exists():
            env_file.unlink()
        shutil.rmtree(work, ignore_errors=True)
        record["ended_at"] = now_iso()
        (out / "run.json").write_text(json.dumps(record, indent=2))
    return record


def _wait_listening(proc: subprocess.Popen, timeout: float = 10.0) -> None:
    """Block until tcpdump reports it is capturing."""
    import selectors
    sel = selectors.DefaultSelector()
    sel.register(proc.stderr, selectors.EVENT_READ)
    deadline = time.time() + timeout
    buf = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            raise HarnessError("tcpdump exited: " + buf + proc.stderr.read())
        for _ in sel.select(timeout=0.5):
            buf += proc.stderr.readline()
            if "listening on" in buf:
                return
    raise HarnessError("tcpdump did not start: " + buf)
