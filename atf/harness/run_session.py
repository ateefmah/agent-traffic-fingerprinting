"""Run one agent session in a fresh container and capture its traffic.

Order of operations for one run:
  1. copy the task's starting copy to data/work/<run_id>/repo
  2. create a dedicated Docker network and start the container on it
  3. install the repo into the container's venv (not captured)
  4. start tcpdump on the network's bridge interface (host side), or, with
     collection.capture = sidecar, in a container sharing the agent's network
     namespace; either way only this container's traffic is recorded and the
     orchestrator's own traffic never is
  5. run the agent with a timeout
  6. stop tcpdump, disconnect the network, run the checker inside the container
  7. save the diff, agent output and a JSON record; remove container and network

Requires a running Docker daemon, and root for host capture.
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
    a = cfg["agents"][agent]
    auth = a.get("auth", "subscription")
    sidecar = cfg["collection"].get("capture", "host") == "sidecar"
    if auth == "subscription" and os.environ.get("ANTHROPIC_API_KEY"):
        problems.append("ANTHROPIC_API_KEY is set; unset it so runs use the subscription, not paid API credits")
    if not sidecar and os.geteuid() != 0:
        problems.append("must run as root (tcpdump needs it)")
    for tool in ("docker", "git") + (() if sidecar else ("tcpdump",)):
        if not shutil.which(tool):
            problems.append(f"{tool} not found")
    if shutil.which("docker") and _sh(["docker", "info"], check=False, timeout=30).returncode != 0:
        problems.append("Docker daemon not reachable")
    if auth == "subscription":
        token = cfg.root / a["token_file"]
        if not token.exists() or not token.read_text().strip():
            problems.append(f"missing token file {a['token_file']} (create with `claude setup-token`)")
    elif auth == "api_key":
        if not os.environ.get(a["key_env"]):
            problems.append(f"{a['key_env']} is not set in the environment")
    else:
        problems.append(f"unknown auth mode {auth!r}")
    if a.get("extra_ca_file") and not (cfg.root / a["extra_ca_file"]).exists():
        problems.append(f"missing CA file {a['extra_ca_file']} (see scripts/fetch_gateway_ca.sh)")
    images = [a["image"]] + ([cfg["collection"]["capture_image"]] if sidecar else [])
    for img in images:
        if shutil.which("docker") and _sh(["docker", "image", "inspect", img], check=False, timeout=30).returncode:
            problems.append(f"image {img} not built (run `atf build-image`)")
    return problems


def _owner_args() -> list[str]:
    """chown the scratch copy to the container user (uid 1000). Needs root;
    unnecessary when the Docker VM maps bind-mount ownership (macOS)."""
    return ["chown", "-R", "1000:1000"] if os.geteuid() == 0 else []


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
    if _owner_args():
        _sh(_owner_args() + [str(work)])

    # Credentials reach the container through an env file (subscription token)
    # or the Docker CLI's own environment (gateway key); neither is logged.
    auth = agent_cfg.get("auth", "subscription")
    env_file = work / "agent.env"
    lines = [f"{k}={v}" for k, v in agent_cfg.get("env", {}).items()]
    run_env = dict(os.environ)
    env_args = []
    if auth == "subscription":
        token = (cfg.root / agent_cfg["token_file"]).read_text().strip()
        lines.insert(0, f"{agent_cfg['token_env']}={token}")
    else:
        env_args += ["-e", agent_cfg["key_env"]]
    for k in agent_cfg.get("pass_env") or []:
        env_args += ["-e", k]
    env_file.write_text("\n".join(lines) + "\n")
    os.chmod(env_file, 0o600)
    ca_args = []
    if agent_cfg.get("extra_ca_file"):
        ca_args = ["-v", f"{cfg.root / agent_cfg['extra_ca_file']}:/opt/atf-ca/extra_ca.pem:ro",
                   "-e", "NODE_EXTRA_CA_CERTS=/opt/atf-ca/extra_ca.pem"]

    net = f"atf_{rid}"[:60]
    name = f"atfc_{rid}"[:60]
    cap_name = f"atfp_{rid}"[:60]
    sidecar = cfg["collection"].get("capture", "host") == "sidecar"
    pip_cache = cfg.path("data") / "pipcache"
    pip_cache.mkdir(parents=True, exist_ok=True)
    if _owner_args():
        _sh(_owner_args() + [str(pip_cache)])
    record = {**run, "started_at": now_iso(), "image": agent_cfg["image"],
              "model": agent_cfg.get("model_label") or agent_cfg["model"],
              "status": "harness_error", "success": None}
    tcpdump = None
    # leftovers from an interrupted earlier attempt of this run
    _sh(["docker", "rm", "-f", cap_name, name], check=False)
    _sh(["docker", "network", "rm", net], check=False)
    try:
        net_id = _sh(["docker", "network", "create", "--driver", "bridge", net]).stdout.strip()
        bridge = "br-" + net_id[:12]
        _sh(["docker", "run", "-d", "--name", name, "--network", net,
             "--env-file", str(env_file), *env_args, *ca_args,
             "-v", f"{work / 'repo'}:/work", "-v", f"{work / 'run'}:/opt/atf-run:ro",
             "-v", f"{pip_cache}:/home/agent/.cache/pip",
             agent_cfg["image"], "sleep", "infinity"], env=run_env)
        env_file.unlink()  # the container has it now; do not keep the token on disk

        # 3. install the project (not captured). `bash -c`, not a login shell:
        # a login shell resets PATH and would bypass the image's /opt/venv.
        install = " ".join(shlex.quote(a) for a in repo["install"])
        setup = _sh(["docker", "exec", name, "bash", "-c", f"cd /work && pip install -q {install}"],
                    check=False, timeout=900)
        if setup.returncode != 0:
            raise HarnessError("pip install failed in container: " + setup.stderr[-1500:])
        version = _sh(["docker", "exec", name, "bash", "-c", agent_cfg["version_command"]],
                      check=False, timeout=60)
        record["agent_version"] = (version.stdout or version.stderr).strip()[:100]

        # 4. capture
        pcap = out / "capture.pcap"
        snap = str(cfg["collection"]["snaplen"])
        if sidecar:
            tcpdump = _start_sidecar(cfg, name, cap_name, out, snap)
        else:
            tcpdump = subprocess.Popen(["tcpdump", "-i", bridge, "-U", "-s", snap, "-w", str(pcap)],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            _wait_listening(tcpdump)

        # 5. agent
        cmd = agent_cfg["command"].format(prompt_file="/opt/atf-run/PROMPT.txt", model=agent_cfg["model"],
                                          effort=agent_cfg.get("effort", "medium"))
        timeout_s = int(cfg["collection"]["run_timeout_s"])
        t0 = time.time()
        record["capture_started_at"] = now_iso()
        with open(out / "agent_output.jsonl", "w") as fo, open(out / "agent_stderr.txt", "w") as fe:
            p = subprocess.run(["docker", "exec", name, "bash", "-c",
                                f"timeout -s INT {timeout_s} {cmd}"],
                               stdout=fo, stderr=fe, timeout=timeout_s + 120)
        record["duration_s"] = round(time.time() - t0, 2)
        record["agent_exit"] = p.returncode
        time.sleep(2)  # let trailing packets (FIN/ACK) arrive
    except Exception as e:  # recorded; cleanup below still runs
        record["error"] = f"{type(e).__name__}: {e}"[:800]
    finally:
        if tcpdump is not None:
            _stop_capture(tcpdump)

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
        _sh(["docker", "rm", "-f", cap_name, name], check=False)
        _sh(["docker", "network", "rm", net], check=False)
        if env_file.exists():
            env_file.unlink()
        shutil.rmtree(work, ignore_errors=True)
        record["ended_at"] = now_iso()
        (out / "run.json").write_text(json.dumps(record, indent=2))
    return record


class _Sidecar:
    """tcpdump running in its own container; stopped by name."""

    def __init__(self, name: str):
        self.name = name


def _start_sidecar(cfg: Config, agent_container: str, cap_name: str, out: Path, snap: str) -> _Sidecar:
    """Capture inside the agent's network namespace.

    Segmentation and receive offloads are turned off on the agent's interface
    and on the VM's uplink first, so the capture holds wire-sized packets
    rather than up-to-64 KB super-packets that only exist inside the kernel.
    """
    c = cfg["collection"]
    img = c["capture_image"]
    _sh(["docker", "run", "--rm", "--network", "host", "--cap-add", "NET_ADMIN", img,
         "ethtool", "-K", c.get("vm_uplink", "eth0"), "gro", "off", "gso", "off", "tso", "off"],
        check=False, timeout=60)
    _sh(["docker", "run", "-d", "--name", cap_name, "--network", f"container:{agent_container}",
         "--cap-add", "NET_ADMIN", "--cap-add", "NET_RAW", "-v", f"{out}:/cap", img, "sh", "-c",
         f"ethtool -K eth0 tso off gso off gro off && exec tcpdump -i eth0 -U -s {snap} -Z root "
         f"-w /cap/capture.pcap"])
    deadline = time.time() + 15
    while time.time() < deadline:
        logs = _sh(["docker", "logs", cap_name], check=False, timeout=30)
        if "listening on" in logs.stdout + logs.stderr:
            return _Sidecar(cap_name)
        state = _sh(["docker", "inspect", "-f", "{{.State.Running}}", cap_name], check=False, timeout=30)
        if state.stdout.strip() == "false":
            raise HarnessError("capture container exited: " + (logs.stdout + logs.stderr)[-800:])
        time.sleep(0.3)
    raise HarnessError("tcpdump did not start in capture container")


def _stop_capture(cap) -> None:
    if isinstance(cap, _Sidecar):
        try:
            _sh(["docker", "kill", "--signal", "INT", cap.name], check=False, timeout=30)
            _sh(["docker", "wait", cap.name], check=False, timeout=40)
        except subprocess.TimeoutExpired:
            _sh(["docker", "kill", cap.name], check=False, timeout=30)
        return
    cap.send_signal(signal.SIGINT)
    try:
        cap.wait(timeout=30)
    except subprocess.TimeoutExpired:
        cap.kill()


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
