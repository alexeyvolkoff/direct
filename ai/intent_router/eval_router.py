#!/usr/bin/env python3
"""
Benchmarks the fine-tuned Ollama intent router (`direct-intent-router`) on `data/val.jsonl`.
Reports overall accuracy, per-intent accuracy, per-language accuracy (EN/RU/UK/DE/ES),
and p50/p95 CPU latency in milliseconds.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VAL_PATH = ROOT / "data" / "val.jsonl"


def query_ollama(url: str, model: str, messages: list[dict], num_predict: int = 64) -> tuple[str, float]:
    payload = json.dumps({
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.0, "num_predict": num_predict, "num_gpu": 0},
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{url.rstrip('/')}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt_ms = (time.perf_counter() - t0) * 1000.0
    content = ((data.get("message") or {}).get("content") or "").strip()
    return content, dt_ms


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="direct-intent-router")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    rows = [json.loads(l) for l in VAL_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.limit > 0:
        rows = rows[: args.limit]

    # Warmup request
    query_ollama(args.ollama_url, args.model, rows[0]["messages"][:-1])

    correct = 0
    intent_total = 0
    tool_total = 0
    tool_group_ok = 0
    first_tool_ok = 0
    readme_total = 0
    readme_fmt_ok = 0
    readme_sens_ok = 0
    readme_clean_ok = 0
    readme_latencies: list[float] = []
    latencies: list[float] = []
    by_intent = defaultdict(lambda: [0, 0])
    by_lang = defaultdict(lambda: [0, 0])
    mistakes: list[tuple[str, str, str, str]] = []

    for r in rows:
        gold = r["intent"]
        lang = r.get("lang", "en")
        if r.get("task") == "image_readme" or gold == "image_readme":
            raw, ms = query_ollama(args.ollama_url, args.model, r["messages"][:-1], num_predict=140)
            readme_total += 1
            readme_latencies.append(ms)
            lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            has_title = any(ln.lower().startswith("title:") for ln in lines)
            has_desc = any(ln.lower().startswith("description:") for ln in lines)
            sens_line = next((ln for ln in lines if ln.lower().startswith("sensitive:")), "")
            pred_sens = sens_line.split(":", 1)[1].strip().lower() if sens_line else ""
            if has_title and has_desc and pred_sens in ("yes", "no"):
                readme_fmt_ok += 1
            if pred_sens == r.get("sensitive", "no"):
                readme_sens_ok += 1
            if "<" not in raw and "masterpiece" not in raw.lower() and "score_9" not in raw.lower():
                readme_clean_ok += 1
            continue

        raw, ms = query_ollama(args.ollama_url, args.model, r["messages"][:-1], num_predict=64)
        intent_total += 1
        latencies.append(ms)
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        first_line = lines[0].lower() if lines else "chat"
        pred = first_line.split(":", 1)[0].strip()

        ok = pred == gold
        if ok:
            correct += 1
        else:
            mistakes.append((lang, gold, pred, r["messages"][1]["content"]))
        by_intent[gold][0] += int(ok)
        by_intent[gold][1] += 1
        by_lang[lang][0] += int(ok)
        by_lang[lang][1] += 1

        if gold == "tools" and r.get("tool_group"):
            tool_total += 1
            pred_grp, pred_ft = "", ""
            for ln in lines[1:]:
                if ln.lower().startswith("tool:"):
                    rhs = ln.split(":", 1)[1].strip()
                    if "|" in rhs:
                        pred_grp, pred_ft = [p.strip().lower() for p in rhs.split("|", 1)]
                    else:
                        pred_grp = rhs.lower()
            if pred_grp == r["tool_group"]:
                tool_group_ok += 1
            if pred_ft == r["first_tool"]:
                first_tool_ok += 1

    lat_sorted = sorted(latencies)
    p50 = statistics.median(lat_sorted) if lat_sorted else 0.0
    p95 = lat_sorted[int(len(lat_sorted) * 0.95)] if lat_sorted else 0.0

    print(f"\n=== Eval: {args.model} ({intent_total} router + {readme_total} readme samples, CPU num_gpu=0) ===")
    print(f"Overall accuracy : {correct}/{intent_total} ({100.0 * correct / max(1, intent_total):.1f}%)")
    if tool_total:
        print(f"MCP tool_group   : {tool_group_ok}/{tool_total} ({100.0 * tool_group_ok / tool_total:.1f}%)")
        print(f"MCP first_tool   : {first_tool_ok}/{tool_total} ({100.0 * first_tool_ok / tool_total:.1f}%)")
    print(f"Router Latency   : p50={p50:.1f} ms | p95={p95:.1f} ms | avg={sum(latencies)/max(1, len(latencies)):.1f} ms")
    if readme_total:
        rl_sorted = sorted(readme_latencies)
        rp50 = statistics.median(rl_sorted)
        rp95 = rl_sorted[int(len(rl_sorted) * 0.95)]
        print(f"Image Readme fmt : {readme_fmt_ok}/{readme_total} ({100.0 * readme_fmt_ok / readme_total:.1f}%)")
        print(f"Image Sensitive  : {readme_sens_ok}/{readme_total} ({100.0 * readme_sens_ok / readme_total:.1f}%)")
        print(f"Image Clean tags : {readme_clean_ok}/{readme_total} ({100.0 * readme_clean_ok / readme_total:.1f}%)")
        print(f"Readme Latency   : p50={rp50:.1f} ms | p95={rp95:.1f} ms | avg={sum(readme_latencies)/readme_total:.1f} ms")
    print("\nBy intent:")
    for k, (c, n) in sorted(by_intent.items()):
        print(f"  {k:10s}: {c:3d}/{n:3d} ({100.0 * c / n:5.1f}%)")
    print("\nBy language:")
    for k, (c, n) in sorted(by_lang.items()):
        print(f"  {k:5s}: {c:3d}/{n:3d} ({100.0 * c / n:5.1f}%)")
    if mistakes:
        print(f"\nSample mistakes ({len(mistakes)} total, showing up to 10):")
        for lang, g, p, u in mistakes[:10]:
            print(f"  [{lang}] gold={g:9s} pred={p:9s} | {u[:80]}")


if __name__ == "__main__":
    main()
