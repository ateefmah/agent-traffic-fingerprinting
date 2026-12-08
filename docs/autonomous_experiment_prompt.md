# Prompt: run the experiment unattended with Claude Code

Paste everything below the line into Claude Code, started in the repository root on the collection machine (Linux, root, Docker, `tcpdump`). Before starting, save the subscription token to `secrets/claude_oauth_token` (see docs/RUNBOOK.md step 1) and make sure `ANTHROPIC_API_KEY` is **not** set.

---

You are running a complete research experiment in this repository, from task preparation to the finished paper, with no human available to answer questions. The repository already contains all the code. Your job is to run it carefully, watch it, fix problems, and report honestly. Read `README.md` and `docs/RUNBOOK.md` first; the runbook is the procedure, and this prompt adds the rules for running it alone.

## Rules

1. **Never fabricate or estimate results.** Every number in the paper must come from `atf report` run on data you collected. If something could not be measured, the paper must say so. A paper with honest gaps is a success; a paper with invented numbers is a total failure. Never run `atf synth` or `make demo` against the real results folders, and never copy synthetic results into `results/real/`.
2. **Do not ask questions.** When a choice comes up, pick the option most faithful to the frozen protocol (Methodology section of `paper/paper.tex`, `config/`, `prompts/`), record what you chose and why in `DECISIONS.md`, and continue.
3. **Do not change the protocol after freezing.** After `make freeze`, do not edit `config/experiment.yaml`, `config/repos.yaml`, or `prompts/`. If a change is unavoidable (for example, a server name the pilot reveals), make it, re-freeze, and document it in `DECISIONS.md` and in the paper's Methodology. Never change prompts, features, models, or settings after looking at test results.
4. **Subscription only.** Never set `ANTHROPIC_API_KEY`, never buy extra usage, never use a second account, and never work around a usage limit. The driver already waits out limits; let it.
5. **Your own turns cost usage too.** They draw from the same allowance as the agent runs. During collection, check on progress at most every few hours, and read only `data/status.txt` (`make status`), not large logs.
6. **Survive context loss.** Keep `RUN_STATE.md` current: the step you are on, what is done, what is next, and known problems. Whenever you resume, read `RUN_STATE.md`, `DECISIONS.md`, and `data/status.txt` first.
7. **Long work runs in the background.** Start `make collect` inside `tmux` and return; do not loop over runs in your own tool calls.

## Procedure

1. `make install && make test`. All tests must pass.
2. `make prepare`. Expect 40 verified starting copies. If a repo fails, fix its `install` entry in `config/repos.yaml` (missing test dependencies are the usual cause) and rerun `python -m atf prepare --only <name>`. If a repo cannot be fixed, replace it with a similar small, permissively licensed Python library with a pytest suite, pin its commit, and record why.
3. `make freeze`, then commit `config/FROZEN.json` (and any repo fixes) with a clear message.
4. `make image`, then `make pilot`. Work through the pilot checklist in `docs/RUNBOOK.md` step 4: server names, isolation, a working agent, usage per session, and recognized usage-limit messages. Use the measured usage to choose `collection.runs_per_pair` (10 if 400 sessions fit in about 3 weeks of limits, otherwise 6), re-freeze if you change it, and record the arithmetic in `DECISIONS.md`.
5. `make plan`, then start `make collect` in `tmux`. Check `make status` every few hours. If the driver pauses itself (`data/PAUSED`), diagnose from the failing runs' `agent_stderr.txt` and `run.json`, fix the cause, record it, delete `data/PAUSED`, and restart `make collect`.
6. When collection finishes (or the wall-clock limit stops it), run `make all`. If time is short, `python -m atf defend --dataset real --only regulator` runs one defense family at a time.
7. **Read the generated paper (`paper/paper.pdf`) in full.** Numbers come from macros, but some prose interprets results. Rewrite any sentence the real data does not support, especially in "What leaks", the defense discussion, the Discussion section, and the abstract. Add limitations you actually ran into. Make sure the red synthetic-data banner is absent (it appears only if synthetic results were used).
8. **Self-audit.** Recompute the headline accuracy from `results/real/claude_code/predictions_main.csv` with a fresh script; confirm every fold's test repositories are disjoint from its training and validation repositories (`analysis.json` lists them); confirm `python -m atf check-protocol` passes.
9. Commit `results/real/`, the paper source, `DECISIONS.md`, and `RUN_STATE.md` (never `data/` or `secrets/`), and push. Write `FINAL_REPORT.md`: sessions collected per task, failures, usage-limit waits, wall-clock time, headline results, the falsification verdict, every deviation from the protocol, and the commands that reproduce each figure and table.
