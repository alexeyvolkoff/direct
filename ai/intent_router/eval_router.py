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


def query_ollama(url: str, model: str, messages: list[dict]) -> tuple[str, float]:
    payload = json.dumps({
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.0, "num_predict": 48, "num_gpu": 0},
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
    latencies: list[float] = []
    by_intent = defaultdict(lambda: [0, 0])
    by_lang = defaultdict(lambda: [0, 0])
    mistakes: list[tuple[str, str, str, str]] = []

    for r in rows:
        gold = r["intent"]
        lang = r.get("lang", "en")
        raw, ms = query_ollama(args.ollama_url, args.model, r["messages"][:-1])
        latencies.append(ms)
        first_line = (raw.splitlines()[0].strip().lower() if raw else "chat")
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

    lat_sorted = sorted(latencies)
    p50 = statistics.median(lat_sorted)
    p95 = lat_sorted[int(len(lat_sorted) * 0.95)] if lat_sorted else 0.0

    print(f"\n=== Eval: {args.model} ({len(rows)} samples, CPU num_gpu=0) ===")
    print(f"Overall accuracy : {correct}/{len(rows)} ({100.0 * correct / max(1, len(rows)):.1f}%)")
    print(f"Latency          : p50={p50:.1f} ms | p95={p95:.1f} ms | avg={sum(latencies)/len(latencies):.1f} ms")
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
