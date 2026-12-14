# Runbook: collecting real data

This is the step-by-step procedure for the real experiment. Each step says what to check before moving on.

## 0. Machine

- Linux (bare metal or a VM you control) with root, Docker, `tcpdump`, `git`, Python 3.10+, and ~20 GB free disk.
- A wired or stable connection. Do not run anything else bandwidth-heavy while collecting.
- The machine must not route traffic through an HTTPS proxy, which would hide TLS server names.
- Use a dedicated machine or VM: it will run for days.

```bash
git clone https://github.com/ateefmah/agent-traffic-fingerprinting && cd agent-traffic-fingerprinting
make install
make test
```

## 1. Subscription token (no API credits)

On any machine where Claude Code is logged in to your subscription:

```bash
claude setup-token          # prints a long-lived token for the subscription
```

Save it on the collection machine as `secrets/claude_oauth_token` (one line, `chmod 600`). The `secrets/` folder is git-ignored. **Do not set `ANTHROPIC_API_KEY`**: if it is set, Claude Code bills the API instead of the subscription, and the harness refuses to start. Run `claude setup-token --help` first to confirm the command on your version.

## 2. Build and verify the tasks

```bash
make prepare
```

Expect `40 starting copies ready; 0 failed`. `data/tasks/manifest.json` records the planted bug for each repo (hidden from the agent), the renamed locals, and tests that already fail at the pinned commit (ignored when judging success). If a repo fails, fix its entry in `config/repos.yaml` (usually a missing test dependency in `install`) and rerun `atf prepare --only <name>`.

## 3. Freeze the protocol

```bash
make freeze
git add config/FROZEN.json && git commit -m "Freeze protocol" && git push
```

After this, `config/experiment.yaml`, `config/repos.yaml` and `prompts/*.txt` must not change. `atf plan` checks the hashes.

## 4. Build the image and run the pilot

```bash
sudo -E env PATH=$PATH make image            # optionally: python -m atf build-image --version <x.y.z>
sudo -E env PATH=$PATH make pilot
```

The pilot runs 8 sessions (2 repos x 4 tasks) into `data/pilot_captures/`. Check:

1. **Server names.** The pilot prints the servers each run contacted. `api.anthropic.com` should carry nearly all bytes. If model traffic goes to a different name, add it to `agents.claude_code.server_names` (before freezing, or re-freeze and note it).
2. **Isolation.** Nothing except the agent's own traffic appears.
3. **Agent works.** `data/pilot_runs.csv` shows `status=ok`; open a few `data/pilot_captures/*/diff.patch` and `check.json`.
4. **Usage per session.** Run `claude` interactively and check `/usage` before and after the pilot. From the share of the 5-hour and weekly limits that 8 sessions used, estimate how long 400 sessions take. If it is more than about 3 weeks, set `collection.runs_per_pair` to 6 (240 sessions) and re-freeze.
5. **Usage-limit message.** If the pilot hit a limit, check `agent_stderr.txt` and the run record: `status` should be `usage_limited`. If the message was not recognized, add its wording to `USAGE_LIMIT` in `atf/harness/agent_output.py`.

## 5. Collect

```bash
make plan
sudo -E env PATH=$PATH tmux new -s atf 'make collect'
```

Detach with `Ctrl-b d`. Check progress with `make status` (or `cat data/status.txt`).

- **Usage limits:** the driver sleeps until the reset time and continues. Using Claude elsewhere during collection draws from the same allowance and slows it down.
- **Failures:** each run is retried twice. If more than 10% of the last 30 attempts fail, the driver writes `data/PAUSED` and stops. Read the reason, look at the failing runs' `agent_stderr.txt`, fix the cause, delete `data/PAUSED`, and run `make collect` again; finished runs are skipped.
- **Restarts:** safe at any time. Every attempt is in `data/runs.csv`.
- **Stopping early:** the plan is ordered in rounds; after any complete round the data is balanced. The driver stops on its own after `collection.max_wallclock_days`.

## 6. Analyze and write

```bash
make all            # extract -> analyze -> defend -> report -> paper
```

- `atf extract` keeps only model-server flows and truncates stored pcaps to headers.
- `atf analyze` takes roughly 1-3 hours on a laptop CPU for 400 sessions (a GPU helps the CNNs).
- `atf defend` retrains three attackers for every defense setting and takes several hours; `--only front` runs one family.
- `results/real/` is small; commit it with the paper so every number is traceable.

Then read `paper/paper.pdf` from start to finish. Numbers update automatically, but some prose interprets results (for example, the "What leaks" paragraph and the Discussion); check that every sentence is still true for the real data.

## Alternative: macOS through an organizational gateway

This is how the data in `results/real/` was actually collected: on a macOS laptop (Apple Silicon) with Docker in a Rancher Desktop VM, with Claude Code authenticating to an organizational LLM gateway (an approved organizational account) instead of a Claude subscription. Every difference is in one override file. `config/gateway.example.yaml` is the public template; the copy actually used, with the gateway's hostname and model aliases, is `config/gateway.local.yaml`, which is git-ignored but still hashed by `atf freeze` along with the rest of the protocol. Pass it to every command (`make CONFIG=config/gateway.local.yaml <target>`).

What the override changes:

- **Auth** (`auth: api_key`): the key comes from the host's `ANTHROPIC_API_KEY` and is handed to each container through the Docker CLI environment. It is never written to disk. `ANTHROPIC_BASE_URL` points Claude Code at the gateway, and the gateway's private CA chain (public certificates only) is mounted from `data/gateway_ca.pem`. Fetch it with `scripts/fetch_gateway_ca.sh <gateway-host> data/gateway_ca.pem`.
- **Model**: the gateway's alias for Claude Opus 5.5 (served on AWS behind the gateway) at `--effort medium`. The paper prints `model_label` (`claude-opus-5-5`).
- **Capture** (`capture: sidecar`): the host cannot see Docker's bridges inside the VM, so tcpdump runs in a container that shares the agent container's network namespace. It records the same packets the agent sends and receives. Offloads (TSO/GSO/GRO) are turned off on that interface and on the VM's uplink, so the capture has wire-sized packets (≤1448 B) and not kernel super-packets. No root is needed on the host.
- **Server name**: the model flow is TLS to the gateway's hostname, not `api.anthropic.com`. The public copies of the run log and SNI report in `results/real/` show it as `gateway.internal`.
- **Concurrency 4**: no subscription limits apply, so four sessions run at once, each with its own container, network namespace, and capture. The shuffled plan keeps concurrency independent of task.

Steps:

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest -q
.venv/bin/python -m atf prepare
cp config/gateway.example.yaml config/gateway.local.yaml   # then fill in the gateway host and model aliases
scripts/fetch_gateway_ca.sh <gateway-host> data/gateway_ca.pem
.venv/bin/python -m atf --config config/gateway.local.yaml build-image --version 2.1.346
.venv/bin/python -m atf --config config/gateway.local.yaml pilot
.venv/bin/python -m atf freeze
.venv/bin/python -m atf --config config/gateway.local.yaml plan
tmux new -d -s atf '.venv/bin/python -u -m atf --config config/gateway.local.yaml collect 2>&1 | tee -a logs/collect.log'
touch data/STOP     # finish the sessions in flight, then exit cleanly
make PY=.venv/bin/python CONFIG=config/gateway.local.yaml all
```

The network path matters for the threat model. The laptop was on the organization's VPN, so the observed TLS flow runs from the agent to the gateway inside the corporate network. An on-path observer there (for example on the VPN, or the gateway operator) sees exactly what we captured. An observer on the open internet would see the VPN tunnel instead. See the paper's Methodology and Limitations.
