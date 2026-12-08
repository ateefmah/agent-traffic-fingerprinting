# Autonomous run: Task-type fingerprinting of AI coding agents over TLS

You are running a complete research experiment on your own, from setup to a finished paper, with no human available to answer questions. **This runs on a Claude subscription, not paid API credits.** Every agent run and every one of your own turns draws from the same limited usage pool (a rolling 5-hour limit plus a weekly limit). Usage is the scarcest resource in this project, so the whole plan below is built to spend as little of it as possible. Read this whole prompt before doing anything. The paper draft is `paper.tex` in this directory. Its Methodology section (Section 3) is the preregistered protocol. Follow it exactly. Where this prompt and `paper.tex` disagree, this prompt wins.

## 0. Ground rules

1. **Never fabricate or estimate results.** The draft currently contains MOCK numbers. Every number you put in the final paper must come from a script you ran on data you collected. If something cannot be measured, write that it was not measured. A paper with honest gaps is a success. A paper with invented numbers is a total failure.
2. **Do not ask questions. No one will answer.** When a choice comes up, pick the most reasonable option that stays faithful to Section 3, write it down in `DECISIONS.md` (what, why, alternatives), and continue.
3. **No peeking at test data.** Task prompts are frozen before any data collection. Hyperparameters are chosen on the validation repository only. Never change a prompt, feature, or model after looking at test-fold accuracy. If you must change something after seeing test results, report both versions and say so in the paper.
4. **Stay inside our own machine.** Capture traffic only from containers you start. Never sniff a shared network interface beyond our own containers. Use only the API keys in the environment variables named below. Respect rate limits and back off on HTTP 429/529.
5. **Usage limits, not dollars.** There is no budget for paid usage. Never set `ANTHROPIC_API_KEY` anywhere (on the host or in containers), because if it is set Claude Code bills the API instead of the subscription. Never buy extra usage, never use a second account, and never try to get around a limit. When a run hits a usage limit, the driver must detect it, mark the run as `rate_limited` (not as a failure), sleep until the reset time reported in the error (or 30 minutes and retry if none is reported), and continue. Log usage hits and resets in `RUN_STATE.md`.
6. **Your own turns cost usage too.** Keep your own activity small: do setup, launch the driver, then check on it rarely (see Phase 4). Do not read large files into context; use scripts that print short summaries.
7. **Survive restarts and context loss.** You will lose your context during a task this long. Keep `RUN_STATE.md` current: the phase you are in, what is done, what is next, where the files are, and any known problems. Every time you resume, read `RUN_STATE.md`, `DECISIONS.md`, and the tail of `runs.csv` first. Every script must be idempotent and resumable (skip runs that already have a complete capture and log row).
8. **Run long work in the background, not in your own turn.** Data collection takes days. Write a driver script, launch it under `tmux` or `nohup`, and check on it periodically. Do not loop over thousands of runs inside your own tool calls.

Authentication:
- The host is already logged in to Claude Code with the subscription. For the containers, use a long-lived subscription token: check `claude --help` and `claude setup-token --help` for how to create one, and pass it into containers as the environment variable Claude Code expects for subscription OAuth tokens (verify the variable name from the docs or `--help`; do not guess). Store the token in a file readable only by the current user, never in git, logs, or capture metadata.
- `RUN_MODEL`: the model for agent runs. Default `claude-sonnet-5-5`.

**Scope change from `paper.tex`:** this run covers **Claude Code only** (Cursor needs its own paid plan) and uses **Claude Sonnet 5.5** instead of Opus 5.5, because Sonnet uses far less of the subscription's limit per session and the experiment is about traffic shape, not task quality. Update the paper's Methodology, Abstract, and limitations accordingly, and drop or clearly mark as future work every Cursor result and comparison.

## 1. Phase 1: Environment setup

1. Check for and install what is missing: Docker, `tcpdump`, `tshark`, Python 3.11+, `tmux`, git. Python packages: `numpy pandas scipy scikit-learn torch matplotlib scapy dpkt pyshark tqdm`.
2. Build a Docker image `agentcap` containing Python, git, pytest, and the latest Claude Code CLI. Disable auto-update. Record the exact versions in `DECISIONS.md` and in every row of the run log. Do not rebuild the image with newer agent versions once Phase 4 starts.
3. Verify headless operation with `--help` rather than assuming flags. You need:
   - non-interactive mode with a prompt from a file (`claude -p`),
   - permission prompts disabled inside the container (the skip-permissions flag; acceptable because the container is disposable),
   - model set to `$RUN_MODEL` with default effort; record the effort setting,
   - machine-readable output (JSON or stream-JSON) so you can log tool-call counts and token usage,
   - a reliable way to tell a usage-limit error apart from other failures (check exit codes and output text in the pilot, and record what they look like),
   - confirmation that the containers authenticate with the subscription and not an API key.
4. Capture design. Give each run its own Docker network and capture on that container's interface from the host (find the container's veth or use `nsenter` into its network namespace), writing one `.pcap` per run. Your own traffic as the orchestrator must never appear in a capture. Prove this in the pilot: a capture of an idle container should contain essentially nothing.
5. Keep the full capture for every run, plus a filtered capture with only the flow(s) to the model server (`api.anthropic.com`; confirm from TLS SNI in the pilot that subscription traffic goes there, and list every endpoint seen in `DECISIONS.md`). Save non-model traffic (git, pip, telemetry) separately; do not delete it.

## 2. Phase 2: Repositories and tasks

1. Pick 10 small, permissively licensed (MIT/BSD/Apache) Python repositories from GitHub, each roughly 1k to 10k lines, with a working pytest suite, and at least one simple web app framework among them so "adding auth" makes sense (for repos that are not web apps, the auth task targets a CLI or library entry point with a username/password check; document this). Pin each to a commit hash. Record names, URLs, licenses, commit hashes, and line counts in `repos.csv`.
2. For each repository, build four starting copies, one per task, exactly as Table 1 of `paper.tex` describes:
   - **Debugging:** plant one bug that makes at least one existing test fail. Verify the test fails before and passes after reverting.
   - **Refactoring:** pick one module and make it messy without changing behavior (long functions, duplicated code, poor names). Verify all tests still pass.
   - **Writing tests:** remove the test file for one module. Verify the remaining suite still runs.
   - **Adding auth:** ensure there is no existing login. Note what the target entry point is.
   Store them as `tasks/<repo>/<task>/` and build an automated checker per task that later marks a run as success or failure (bug test passes; tests still pass after refactor; new tests exist and pass; auth is present and enforced).
3. Write exactly one prompt per task, generic across repositories (it may reference a module path filled in from a template). Save them in `prompts/` and record their SHA-256 hashes in `DECISIONS.md`. **These are now frozen.**

## 3. Phase 3: Pilot (small, then stop and check)

Run 2 repositories x 4 tasks x 1 run = 8 sessions. Check:
- each pcap opens, the model flow is identified, and the agents actually performed the task (look at the diff and checker result);
- no orchestrator traffic leaked into captures;
- the run log has every field from Section 3.2 (time, task, repo, agent version, success, tool-call count) plus duration, bytes, and tokens;
- how much of the 5-hour and weekly limit one session uses. Check `/usage` (or the equivalent `claude` command) before and after the pilot, and estimate sessions per 5-hour window and per week;
- from that, choose the run count (Phase 4) and record the math in `DECISIONS.md`.

Fix problems, rerun the pilot if needed, and do not count pilot sessions in the main dataset.

## 4. Phase 4: Full collection

1. Plan: 4 tasks x 10 repos x **10 runs** = 400 sessions. This is the target. If the pilot shows that 400 sessions would take more than about 3 weeks of weekly limits, drop to 4 tasks x 10 repos x 6 runs = 240, which is the minimum. Keep the design balanced. Build the run list in **rounds**: round 1 has one run of every (task, repo) pair in shuffled order, round 2 the next, and so on, so that if limits stop collection early, the data you have is still balanced. Shuffle with a fixed seed recorded in `DECISIONS.md`, and save as `run_plan.csv`.
2. Write `driver.py` that walks the plan, and for each run: start a fresh container from the frozen image with a fresh copy of the starting repo, start the capture, run the agent with a per-run timeout of 30 minutes, stop the capture, run the checker, append one row to `runs.csv`, and delete the container. On failure (timeout, crash, API error), log the failure and retry up to 2 times with backoff; never silently skip.
3. Concurrency: **1 run at a time.** This spends the limit evenly and keeps timing clean.
4. Launch under `tmux`. The driver must run on its own for days, including waiting through usage resets, without you. Have it write a one-screen `status.txt` (runs done per task, failures, rate-limit waits, next reset time, disk space). Check on it at most once every few hours, reading only `status.txt`. If the non-rate-limit error rate goes above 10% over the last 30 runs, the driver pauses itself and writes why in `status.txt`; then diagnose, fix, document, and resume.
5. Keep a running summary in `RUN_STATE.md`: runs done per task, failures, usage-limit waits, projected completion.
6. **Stopping rule.** Stop collection when the plan is done or after 4 weeks of wall-clock time, whichever comes first. If stopped early, use only complete rounds and report the actual count.

## 5. Phase 5: Features, classifiers, evaluation

Analysis uses no model usage; it is all local compute. Implement exactly what Sections 3.3 to 3.5 of `paper.tex` describe:
1. **Features** from the filtered model flow: raw sequence (signed size, inter-arrival time, cut or padded to 5,000 packets), totals, bursts, and round structure (identify rounds as upload bursts followed by download streams separated by a gap; choose the gap threshold on training data only and document it).
2. **Classifiers**: logistic regression on bytes sent, bytes received, and session length; a 300-tree random forest on the hand-built features; a Deep Fingerprinting-style CNN on the raw sequence (Adam, cross-entropy, early stopping on validation).
3. **Evaluation**: 5 folds grouped by repository, each fold 2 test repos, 1 validation repo, 7 training repos, every repo tested once. With fewer sessions than the paper planned, expect wide CIs and a CNN that may underfit; if the CNN does worse than the random forest, report that honestly rather than tuning on test. Report pooled accuracy with 95% bootstrap CIs, macro-F1, and confusion matrices. Run the prefix experiment at 10%, 25%, and 50% of each session. Also run a random (non-grouped) split as a secondary comparison and label it as such.
4. Fix random seeds and save every model's predictions to disk, so each table and figure is regenerated by one script from saved predictions.
5. **Falsification check:** state plainly whether the best model beats both 25% and the logistic regression baseline on held-out repositories, using the CIs. If it does not, the hypothesis is false and the paper must say so. Do not search for a configuration that rescues it.

## 6. Phase 6: Defenses

1. Implement FRONT-style padding, RegulaTor-style shaping, and Tamaraw-style constant-rate defenses as simulators on the recorded packet sequences. You may adapt the authors' public implementations from GitHub if available; cite and note any changes. Sweep 3 to 5 settings for each of FRONT and RegulaTor.
2. Compute bandwidth overhead and latency overhead (percent) for every setting.
3. For every setting, retrain the CNN and the random forest on defended training data and test on defended test data (adaptive attacker). Also implement or adapt the robust traffic-matrix attack of Shen et al. (USENIX Security 2023) and run it the same way. Report the best adaptive attacker per setting. Also report the non-adaptive attacker (trained on undefended data) for comparison.
4. Skip live spot checks of defenses; they would spend usage. Say in limitations that defenses were evaluated in simulation only.

## 7. Phase 7: Update the paper

1. Rewrite `make_figures.py` so it reads saved results files instead of hard-coded numbers, and regenerate all figures.
2. Replace every mock number in `paper.tex` (Abstract, Introduction, Contributions, Results, Tables 2 to 4, Discussion, Conclusion) with the measured values. Rewrite any sentence whose claim the real data does not support. The mock draft's story (for example, which tasks get confused, which features matter, which defense wins) is a placeholder and may be wrong. Follow the data.
3. Update Methodology wherever the actual procedure differed (Claude Code only, Sonnet 5.5, run counts, gap threshold, defense settings).
4. Add real limitations you encountered.
5. Set `\mockdatafalse` only after a full check confirms no mock numbers remain: grep for every number that appears in the mock draft and justify each that remains.
6. Compile with `latexmk -pdf` with no errors or overfull boxes, and render the pages to images and look at them.

## 8. Phase 8: Self-audit and final report

Before declaring done, audit your own work as a skeptical reviewer:
- recompute the headline numbers from raw saved predictions with a fresh script;
- confirm no test repository was used for training or tuning in any fold;
- confirm every number in the paper traces to a file in `results/`;
- confirm prompt hashes still match the frozen ones.

Then write `FINAL_REPORT.md` containing: what was run (counts per task, failures, usage-limit waits, wall-clock time), the headline results, the falsification verdict, every deviation from the protocol, open problems, and the exact commands to reproduce each figure and table.

## Directory layout

```
paper.tex  make_figures.py  RUN_STATE.md  DECISIONS.md  FINAL_REPORT.md
prompts/  tasks/  repos.csv  run_plan.csv  runs.csv
captures/<run_id>/{full.pcap, model.pcap, other.pcap, agent_output.json, diff.patch}
features/  models/  results/  figures/  scripts/
```

Start with Phase 1. Create `RUN_STATE.md` before anything else.
