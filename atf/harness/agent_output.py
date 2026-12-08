"""Parse an agent's stream-JSON output and recognize usage-limit errors."""
from __future__ import annotations

import json
import re
import time

# Messages Claude Code has used when a subscription usage limit is hit. The
# pilot records what the current version actually prints; add to this list if
# it differs.
USAGE_LIMIT = re.compile(
    r"usage limit|limit reached|hit your (?:usage )?limit|out of (?:extra )?usage|"
    r"rate[_ -]?limit|too many requests|\b429\b|overloaded|\b529\b",
    re.I,
)
OVERLOADED_ONLY = re.compile(r"overloaded|\b529\b", re.I)
EPOCH = re.compile(r"\|(\d{10})\b")
RESETS_IN = re.compile(r"resets? in (\d+)\s*(h|hour|m|min)", re.I)


def parse_stream(text: str) -> dict:
    """Summarize stream-JSON output (one JSON object per line)."""
    out = {"n_tool_calls": 0, "tool_names": {}, "num_turns": None, "is_error": None,
           "result_text": "", "model": None, "agent_version": None,
           "input_tokens": None, "output_tokens": None, "cache_read_tokens": None,
           "cache_creation_tokens": None, "cost_usd": None, "n_events": 0}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        out["n_events"] += 1
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            out["model"] = ev.get("model")
            out["agent_version"] = ev.get("claude_code_version") or ev.get("version")
        elif t == "assistant":
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    out["n_tool_calls"] += 1
                    name = block.get("name", "?")
                    out["tool_names"][name] = out["tool_names"].get(name, 0) + 1
        elif t == "result":
            out["num_turns"] = ev.get("num_turns")
            out["is_error"] = bool(ev.get("is_error")) or ev.get("subtype") not in (None, "success")
            out["result_text"] = str(ev.get("result") or ev.get("error") or "")[:2000]
            out["cost_usd"] = ev.get("total_cost_usd")
            usage = ev.get("usage") or {}
            out["input_tokens"] = usage.get("input_tokens")
            out["output_tokens"] = usage.get("output_tokens")
            out["cache_read_tokens"] = usage.get("cache_read_input_tokens")
            out["cache_creation_tokens"] = usage.get("cache_creation_input_tokens")
    return out


def usage_limited(summary: dict, stderr: str) -> bool:
    if summary.get("is_error") is False:
        return False
    return bool(USAGE_LIMIT.search(summary.get("result_text", "") + "\n" + stderr[-4000:]))


def reset_wait_seconds(summary: dict, stderr: str, default: int, now: float | None = None) -> int:
    """How long to sleep before retrying after a usage-limit error."""
    now = now or time.time()
    text = summary.get("result_text", "") + "\n" + stderr[-4000:]
    m = EPOCH.search(text)
    if m:
        return max(60, int(m.group(1)) - int(now) + 60)
    m = RESETS_IN.search(text)
    if m:
        n = int(m.group(1))
        return n * (3600 if m.group(2).lower().startswith("h") else 60) + 60
    if OVERLOADED_ONLY.search(text) and not re.search(r"usage limit|hit your", text, re.I):
        return 300  # server busy, not a subscription limit
    return default
