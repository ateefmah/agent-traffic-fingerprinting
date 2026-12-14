# Decisions and deviations from the draft protocol

Each entry says what was done, why, and what the paper must say about it.

## Collection setup

1. **Machine: macOS (Apple Silicon), not Linux.** Docker runs in a Rancher Desktop VM (Alpine, vzNAT). The host cannot see the VM's Docker bridges, so the harness has a `sidecar` capture mode: tcpdump runs in a container that shares the agent container's network namespace (`--network container:<agent>`). It sees exactly the agent's packets and no other traffic. No root is needed on the host.

2. **Offloads disabled for capture.** With TSO/GSO/GRO on, a capture inside the VM records up to 64 KB "super-packets" that never exist on the wire. In a test, downloads showed packets up to 11,232 B before the change and ≤1,420 B after. The sidecar turns off TSO/GSO/GRO on the agent's `eth0`, and the harness turns them off on the VM uplink (`eth0`). Every stored packet is ≤1,448 B of TCP payload.

3. **Auth: an organizational LLM gateway, not a Claude subscription.** The user approved billing the organizational gateway. The harness's guard against API keys exists to stop accidental API billing, so it now applies only to `auth: subscription`. The new `auth: api_key` mode passes the key from the host environment to the container through the Docker CLI environment and never writes it to disk. A grep of every output directory finds no copy of the key.

4. **Model: Claude Opus 5.5 (the gateway's Opus 5.5 alias) at `--effort medium`.** The user chose Opus 5.5 to match the draft paper and asked for medium effort. The gateway serves Opus 5.5 on AWS. The paper prints `claude-opus-5-5`. Every one of the 400 runs reported this model in its stream-JSON init event (shown as `claude-opus-5-5` in the public run log). Claude Code's background calls (`ANTHROPIC_DEFAULT_HAIKU_MODEL`, `ANTHROPIC_SMALL_FAST_MODEL`) point to the gateway's Claude Haiku 5.5 alias and not the laptop's default non-Anthropic model.

5. **Observed server: the gateway's hostname (`gateway.internal` in the public files), not `api.anthropic.com`.** Claude Code talks TLS to the gateway, which terminates TLS and calls the model. The captured flow therefore runs agent → gateway. Request and response bodies are what Claude Code sends; framing and streaming chunking are the gateway's. The SNI report shows the gateway carried 484 MB across all 400 runs. Other servers were pypi.org (34 runs), files.pythonhosted.org (4 runs), and docs.python.org (26 runs), all excluded from traces as designed. There was no QUIC traffic.

6. **Network path: laptop on the organization's VPN.** The user chose to proceed on VPN and document it. The gateway is an internal host, so the observer we model sits on the corporate path between the developer and the gateway. An observer on the open internet would see only the VPN tunnel.

7. **Claude Code 2.1.346, pinned** with `build-image --version 2.1.346`. All 400 runs report this version. The pilot ran 2.1.346 as well.

8. **Concurrency 4.** With no subscription limits, four sessions ran at once, each in its own container, network namespace, and capture. The plan's shuffled order makes concurrency independent of task. Shared resources (VM CPU, gateway load) could still affect timing.

## Harness fixes found by the pilot

9. **Checker bug: every refactoring run was judged a failure.** On a macOS bind mount, `/work` appears owned by root, so `git status` inside the container exited with "dubious ownership". `git_changed()` then returned False, and every refactoring run got `module_changed=False`. Fixes: `git -c safe.directory=*` in the checker, `safe.directory '*'` in the image, and the checker now raises on a git error instead of returning False. Re-judging both pilot refactoring diffs with the fixed checker gave success. The fix went in before the protocol was frozen and before any real run.

10. **Login shell bypassed the venv.** The harness ran `docker exec ... bash -lc`, and the login shell reset PATH, so `pip install` wrote to the system Python rather than `/opt/venv`. The checker and the agent's own tool calls use `/opt/venv`, as shown by a test asking the agent to run `which python`. The harness now uses `bash -c`.

## Data

11. **Sessions: 400** (10 repositories × 4 tasks × 10 runs). Collected 2026-12-13 08:34–10:56 UTC with 400 attempts, 400 `ok`, zero retries, and zero usage-limit waits. Task success was 398/400. The two failures were humanize/debugging, rounds 5 and 6. Both failed runs are kept, as the protocol says.

12. **Cursor not run.** It needs a paid plan, and the user asked to skip it.

## Analysis

13. **Defenses are simulated on the recorded traces** (`atf defend`), with no live defended runs. To save time, the three defense families ran as three parallel processes, each writing its own `defenses.json`. The results were merged afterwards. Settings, seeds, and code are unchanged.

14. **Post-hoc check, not in the frozen protocol: `scripts/ablation_first_round.py`.** The most important random-forest feature is the size of the first upload, which mostly reflects the length of the fixed task prompt: medians are 81.5–81.7 KB per task, and prompts differ by at most 127 B. We re-ran the main random-forest evaluation without that feature (80.0%) and with the first round removed from every trace (80.2%). This shows the result does not depend on prompt length. The output is in `results/real/claude_code/ablation_first_round.json` and is reported as post hoc.

## Publication

15. **Internal names removed from the public repo.** The real gateway config is `config/gateway.local.yaml`, which is git-ignored. Its hash in `config/FROZEN.json` is unchanged from before collection; only the filename changed. `config/gateway.example.yaml` is the public template. In the public `results/real/claude_code/runs.csv` and `sni_report.json`, the gateway hostname is written as `gateway.internal` and the model alias as `claude-opus-5-5`. No numbers changed.

16. **Data released: extracted traces, not raw captures.** `data/traces/real/` (packet sizes, directions, and times only, 2.3 MB) is enough to re-run `atf analyze`, `atf defend`, and `atf report`. Raw header-only pcaps, agent transcripts, and diffs stay local, following the ethics plan of releasing raw captures only after review. They contain the gateway's internal IP and local paths.
