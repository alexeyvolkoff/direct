#!/usr/bin/env python3
"""
Trains Direct's Layer 0 Jev-like Multi-Head Discriminative Reflex Model on
`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (50+ languages,
already cached locally), calibrates per-head temperatures, exports to ONNX,
quantizes to INT8 (`direct-jev-l0-int8.onnx`), and benchmarks CPU latency.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModel, AutoTokenizer, get_cosine_schedule_with_warmup

from build_jev_dataset import (
    INTENT_LABELS,
    SAFETY_LABELS,
    TOOL_GROUP_LABELS,
    VOICE_EOT_LABELS,
)

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "out"
DEFAULT_BASE = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


class MultiHeadDataset(Dataset):
    def __init__(self, jsonl_path: Path, tokenizer, max_len: int = 128):
        self.rows = [json.loads(l) for l in jsonl_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.tokenizer = tokenizer
        self.max_len = max_len

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, idx: int) -> dict:
        r = self.rows[idx]
        enc = self.tokenizer(
            r["text"],
            truncation=True,
            max_length=self.max_len,
            padding=False,
        )
        return {
            "input_ids": enc["input_ids"],
            "attention_mask": enc["attention_mask"],
            "intent": r["intent"],
            "tool_group": r["tool_group"],
            "safety": r["safety"],
            "voice_eot": r["voice_eot"],
        }


def make_collate(pad_id: int):
    def collate(batch: list[dict]) -> dict[str, torch.Tensor]:
        max_l = max(len(x["input_ids"]) for x in batch)
        input_ids, attention_mask = [], []
        for x in batch:
            pad = max_l - len(x["input_ids"])
            input_ids.append(x["input_ids"] + [pad_id] * pad)
            attention_mask.append(x["attention_mask"] + [0] * pad)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "attention_mask": torch.tensor(attention_mask, dtype=torch.long),
            "intent": torch.tensor([x["intent"] for x in batch], dtype=torch.long),
            "tool_group": torch.tensor([x["tool_group"] for x in batch], dtype=torch.long),
            "safety": torch.tensor([x["safety"] for x in batch], dtype=torch.long),
            "voice_eot": torch.tensor([x["voice_eot"] for x in batch], dtype=torch.long),
        }
    return collate


class JevMultiHeadModel(nn.Module):
    def __init__(self, base_model_name: str):
        super().__init__()
        self.encoder = AutoModel.from_pretrained(base_model_name)
        hidden = self.encoder.config.hidden_size
        self.norm = nn.LayerNorm(hidden)
        self.drop = nn.Dropout(0.1)
        self.intent_head = nn.Linear(hidden, len(INTENT_LABELS))
        self.tool_group_head = nn.Linear(hidden, len(TOOL_GROUP_LABELS))
        self.safety_head = nn.Linear(hidden, len(SAFETY_LABELS))
        self.voice_eot_head = nn.Linear(hidden, len(VOICE_EOT_LABELS))

    def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor):
        out = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
        mask = attention_mask.unsqueeze(-1).float()
        pooled = (out.last_hidden_state * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-6)
        h = self.drop(self.norm(pooled))
        return (
            self.intent_head(h),
            self.tool_group_head(h),
            self.safety_head(h),
            self.voice_eot_head(h),
        )


def calibrate_temperature(logits: np.ndarray, labels: np.ndarray) -> float:
    """Grid-search NLL temperature scaling on validation logits for well-calibrated confidence."""
    if len(labels) == 0:
        return 1.0
    best_t, best_nll = 1.0, float("inf")
    t_logits = torch.tensor(logits, dtype=torch.float32)
    t_labels = torch.tensor(labels, dtype=torch.long)
    ce = nn.CrossEntropyLoss()
    for t in np.linspace(1.0, 2.5, 31):
        loss = float(ce(t_logits / float(t), t_labels).item())
        if loss < best_nll:
            best_nll = loss
            best_t = float(t)
    return round(best_t, 3)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-model", default=DEFAULT_BASE)
    parser.add_argument("--epochs", type=int, default=6)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--max-len", type=int, default=128)
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    t0 = time.perf_counter()
    print(f"=== Loading encoder: {args.base_model} on {device} ===")
    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    train_ds = MultiHeadDataset(DATA_DIR / "train.jsonl", tokenizer, max_len=args.max_len)
    val_ds = MultiHeadDataset(DATA_DIR / "val.jsonl", tokenizer, max_len=args.max_len)
    print(f"Loaded datasets: train={len(train_ds)}, val={len(val_ds)}")

    collate = make_collate(tokenizer.pad_token_id or 0)
    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, collate_fn=collate)
    val_loader = DataLoader(val_ds, batch_size=64, shuffle=False, collate_fn=collate)

    model = JevMultiHeadModel(args.base_model).to(device)
    enc_params = list(model.encoder.parameters())
    head_params = (
        list(model.norm.parameters())
        + list(model.intent_head.parameters())
        + list(model.tool_group_head.parameters())
        + list(model.safety_head.parameters())
        + list(model.voice_eot_head.parameters())
    )
    optimizer = torch.optim.AdamW(
        [
            {"params": enc_params, "lr": 4e-5, "weight_decay": 0.01},
            {"params": head_params, "lr": 5e-4, "weight_decay": 0.01},
        ]
    )
    total_steps = len(train_loader) * args.epochs
    scheduler = get_cosine_schedule_with_warmup(optimizer, int(total_steps * 0.1), total_steps)
    ce_loss = nn.CrossEntropyLoss(ignore_index=-100)

    print(f"=== Training Jev Layer 0 ({args.epochs} epochs, {total_steps} steps) ===")
    for epoch in range(1, args.epochs + 1):
        model.train()
        running_loss = 0.0
        for batch in train_loader:
            input_ids = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)
            y_i = batch["intent"].to(device)
            y_tg = batch["tool_group"].to(device)
            y_s = batch["safety"].to(device)
            y_v = batch["voice_eot"].to(device)

            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast("cuda", dtype=torch.bfloat16, enabled=(device.type == "cuda")):
                l_i, l_tg, l_s, l_v = model(input_ids, attention_mask)
                loss = torch.tensor(0.0, device=device)
                if (y_i != -100).any():
                    loss = loss + ce_loss(l_i, y_i)
                if (y_tg != -100).any():
                    loss = loss + 1.2 * ce_loss(l_tg, y_tg)
                if (y_s != -100).any():
                    loss = loss + ce_loss(l_s, y_s)
                if (y_v != -100).any():
                    loss = loss + ce_loss(l_v, y_v)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            scheduler.step()
            running_loss += float(loss.item())

        # Quick val check
        model.eval()
        accs = {"intent": [0, 0], "tool_group": [0, 0], "safety": [0, 0], "voice_eot": [0, 0]}
        with torch.no_grad():
            for batch in val_loader:
                l_i, l_tg, l_s, l_v = model(
                    batch["input_ids"].to(device), batch["attention_mask"].to(device)
                )
                for key, logits, y in (
                    ("intent", l_i, batch["intent"]),
                    ("tool_group", l_tg, batch["tool_group"]),
                    ("safety", l_s, batch["safety"]),
                    ("voice_eot", l_v, batch["voice_eot"]),
                ):
                    m = y != -100
                    if m.any():
                        preds = logits.cpu()[m].argmax(dim=-1)
                        accs[key][0] += int((preds == y[m]).sum().item())
                        accs[key][1] += int(m.sum().item())
        summary = " | ".join(
            f"{k}={100.0 * c / max(1, n):.1f}%" for k, (c, n) in accs.items()
        )
        print(f"Epoch {epoch}/{args.epochs} | loss={running_loss/len(train_loader):.4f} | {summary}")

    # Temperature calibration on validation set
    model.eval()
    val_logits = {k: [] for k in ("intent", "tool_group", "safety", "voice_eot")}
    val_labels = {k: [] for k in ("intent", "tool_group", "safety", "voice_eot")}
    with torch.no_grad():
        for batch in val_loader:
            l_i, l_tg, l_s, l_v = model(
                batch["input_ids"].to(device), batch["attention_mask"].to(device)
            )
            for key, logits, y in (
                ("intent", l_i, batch["intent"]),
                ("tool_group", l_tg, batch["tool_group"]),
                ("safety", l_s, batch["safety"]),
                ("voice_eot", l_v, batch["voice_eot"]),
            ):
                m = y != -100
                if m.any():
                    val_logits[key].append(logits.cpu()[m].numpy())
                    val_labels[key].append(y[m].numpy())

    temps = {}
    for key in val_logits:
        if val_logits[key]:
            temps[key] = calibrate_temperature(
                np.concatenate(val_logits[key], axis=0),
                np.concatenate(val_labels[key], axis=0),
            )
        else:
            temps[key] = 1.0
    print(f"Calibrated temperatures: {temps}")

    # Export FP32 ONNX -> INT8 dynamic quantized ONNX
    model_cpu = model.to("cpu").eval()
    fp32_onnx = OUT_DIR / "direct-jev-l0.onnx"
    int8_onnx = OUT_DIR / "direct-jev-l0-int8.onnx"
    dummy_ids = torch.ones((1, 16), dtype=torch.long)
    dummy_mask = torch.ones((1, 16), dtype=torch.long)

    print(f"=== Exporting ONNX -> {fp32_onnx} ===")
    torch.onnx.export(
        model_cpu,
        (dummy_ids, dummy_mask),
        str(fp32_onnx),
        input_names=["input_ids", "attention_mask"],
        output_names=["intent_logits", "tool_group_logits", "safety_logits", "voice_eot_logits"],
        dynamic_axes={
            "input_ids": {0: "batch", 1: "seq"},
            "attention_mask": {0: "batch", 1: "seq"},
            "intent_logits": {0: "batch"},
            "tool_group_logits": {0: "batch"},
            "safety_logits": {0: "batch"},
            "voice_eot_logits": {0: "batch"},
        },
        opset_version=17,
        dynamo=False,
    )

    from onnxruntime.quantization import QuantType, quantize_dynamic

    print(f"=== Quantizing ONNX INT8 -> {int8_onnx} ===")
    quantize_dynamic(
        model_input=str(fp32_onnx),
        model_output=str(int8_onnx),
        weight_type=QuantType.QInt8,
    )
    # Remove bulky fp32 onnx once int8 is verified
    fp32_mb = fp32_onnx.stat().st_size / (1024 * 1024)
    int8_mb = int8_onnx.stat().st_size / (1024 * 1024)
    print(f"ONNX sizes: fp32={fp32_mb:.1f} MB -> int8={int8_mb:.1f} MB")

    # Save tokenizer.json + meta.json for zero-torch runtime
    tokenizer.save_pretrained(str(OUT_DIR))
    meta = {
        "base_model": args.base_model,
        "max_len": args.max_len,
        "intent_labels": INTENT_LABELS,
        "tool_group_labels": TOOL_GROUP_LABELS,
        "safety_labels": SAFETY_LABELS,
        "voice_eot_labels": VOICE_EOT_LABELS,
        "temperatures": temps,
    }
    (OUT_DIR / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    # Benchmark INT8 ONNX on CPU via runtime.py
    from runtime import JevReflexEngine

    engine = JevReflexEngine(OUT_DIR)
    # Warmup
    engine.predict("warmup test message")

    val_rows = [json.loads(l) for l in (DATA_DIR / "val.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    stats = {"intent": [0, 0], "tool_group": [0, 0], "safety": [0, 0], "voice_eot": [0, 0]}
    lats = []
    for r in val_rows:
        dec = engine.predict(r["text"])
        lats.append(dec.latency_ms)
        if r["intent"] != -100:
            stats["intent"][1] += 1
            stats["intent"][0] += int(dec.intent == INTENT_LABELS[r["intent"]])
        if r["tool_group"] != -100:
            stats["tool_group"][1] += 1
            stats["tool_group"][0] += int(dec.tool_group == TOOL_GROUP_LABELS[r["tool_group"]])
        if r["safety"] != -100:
            stats["safety"][1] += 1
            pred_s = 0 if dec.is_safe else 1
            stats["safety"][0] += int(pred_s == r["safety"])
        if r["voice_eot"] != -100:
            stats["voice_eot"][1] += 1
            stats["voice_eot"][0] += int(dec.voice_eot == VOICE_EOT_LABELS[r["voice_eot"]])

    lats.sort()
    p50 = statistics.median(lats)
    p95 = lats[int(len(lats) * 0.95)]
    print(f"\n=== INT8 ONNX CPU Benchmark ({len(val_rows)} val samples, 0 MB VRAM) ===")
    for k, (c, n) in stats.items():
        print(f"  {k:12s}: {c:3d}/{n:3d} ({100.0 * c / max(1, n):5.1f}%)")
    print(f"  Latency     : p50={p50:.1f} ms | p95={p95:.1f} ms | avg={sum(lats)/len(lats):.1f} ms")
    print(f"Total pipeline time: {time.perf_counter() - t0:.1f}s")

    # Clean up fp32 intermediate file
    if int8_onnx.is_file() and fp32_onnx.is_file():
        fp32_onnx.unlink()


if __name__ == "__main__":
    main()
