#!/usr/bin/env python3
"""
Local LoRA fine-tuning of Qwen/Qwen3-0.6B as Direct's ultra-fast multilingual intent router.

- Trains in pure bf16 with PEFT LoRA (~3.5 GB VRAM on RTX 5070 12GB, ~2-4 minutes total).
- Applies strict assistant-only loss masking so the model learns exact 2-line routing output.
- Merges LoRA into safetensors (`out/merged_hf`) and exports directly to Ollama (`direct-intent-router`)
  quantized to Q8_0 (~640 MB) with `PARAMETER num_gpu 0` so it runs on CPU (0 MB VRAM, ~40-80ms)!
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

import torch
from torch.utils.data import Dataset
from transformers import (
    AutoModelForCausalLM,
    AutoTokenizer,
    Trainer,
    TrainingArguments,
)
from peft import LoraConfig, get_peft_model

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "out"
BASE_MODEL = "Qwen/Qwen3-0.6B"


class RouterSFTDataset(Dataset):
    def __init__(self, jsonl_path: Path, tokenizer, max_len: int = 512):
        self.samples = []
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                msgs = rec["messages"]
                # Disable Qwen3 thinking mode so router replies immediately
                prompt_text = tokenizer.apply_chat_template(
                    msgs[:-1],
                    tokenize=False,
                    add_generation_prompt=True,
                    enable_thinking=False,
                )
                full_text = tokenizer.apply_chat_template(
                    msgs,
                    tokenize=False,
                    add_generation_prompt=False,
                    enable_thinking=False,
                )
                prompt_ids = tokenizer(prompt_text, add_special_tokens=False)["input_ids"]
                full_ids = tokenizer(full_text, add_special_tokens=False)["input_ids"]
                if len(full_ids) > max_len:
                    full_ids = full_ids[:max_len]
                prompt_len = min(len(prompt_ids), len(full_ids))
                labels = [-100] * prompt_len + full_ids[prompt_len:]
                self.samples.append({
                    "input_ids": full_ids,
                    "attention_mask": [1] * len(full_ids),
                    "labels": labels,
                })

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> dict:
        return self.samples[idx]


def make_collator(pad_token_id: int):
    def collate(batch: list[dict]) -> dict[str, torch.Tensor]:
        max_l = max(len(x["input_ids"]) for x in batch)
        input_ids, attention_mask, labels = [], [], []
        for x in batch:
            pad = max_l - len(x["input_ids"])
            input_ids.append(x["input_ids"] + [pad_token_id] * pad)
            attention_mask.append(x["attention_mask"] + [0] * pad)
            labels.append(x["labels"] + [-100] * pad)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "attention_mask": torch.tensor(attention_mask, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
        }
    return collate


def export_to_ollama(merged_dir: Path, model_name: str, quant: str) -> None:
    converter_repo = Path.home() / ".cache" / "llama_cpp_convert"
    converter_py = converter_repo / "convert_hf_to_gguf.py"
    if not converter_py.is_file():
        subprocess.run(
            ["git", "clone", "--depth", "1", "--filter=blob:none", "--sparse",
             "https://github.com/ggml-org/llama.cpp.git", str(converter_repo)],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(converter_repo), "sparse-checkout", "set", "--no-cone",
             "/convert_hf_to_gguf.py", "/conversion/", "/gguf-py/"],
            check=True,
        )

    gguf_path = OUT_DIR / f"{model_name}-{quant}.gguf"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(converter_repo / "gguf-py") + os.pathsep + env.get("PYTHONPATH", "")
    import sys
    subprocess.run(
        [sys.executable, str(converter_py), str(merged_dir), "--outtype", quant, "--outfile", str(gguf_path)],
        check=True,
        env=env,
    )

    modelfile_path = OUT_DIR / "Modelfile"
    modelfile_text = (
        f"FROM {gguf_path.resolve()}\n"
        "PARAMETER temperature 0\n"
        "PARAMETER num_ctx 1024\n"
        "PARAMETER num_predict 140\n"
        "PARAMETER num_gpu 0\n"
    )
    modelfile_path.write_text(modelfile_text, encoding="utf-8")
    cmd = ["ollama", "create", model_name, "-f", str(modelfile_path)]
    print(f"\n=== Exporting to Ollama: {' '.join(cmd)} ===")
    subprocess.run(cmd, check=True)
    print(f"Ollama model '{model_name}' created successfully (quant={quant}, CPU-only num_gpu=0)!")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-model", default=BASE_MODEL)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--grad-accum", type=int, default=2)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--ollama-name", default="direct-intent-router")
    parser.add_argument("--quant", default="q8_0")
    parser.add_argument("--skip-ollama", action="store_true")
    args = parser.parse_args()

    # Ensure online HF downloads work during local training
    os.environ.pop("HF_HUB_OFFLINE", None)
    os.environ.pop("TRANSFORMERS_OFFLINE", None)

    train_path = DATA_DIR / "train.jsonl"
    val_path = DATA_DIR / "val.jsonl"
    if not train_path.is_file():
        raise FileNotFoundError(f"Missing {train_path} — run build_dataset.py first")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    print(f"=== Loading tokenizer & base model: {args.base_model} ===")
    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    train_ds = RouterSFTDataset(train_path, tokenizer)
    val_ds = RouterSFTDataset(val_path, tokenizer)
    print(f"Loaded SFT datasets: train={len(train_ds)}, val={len(val_ds)}")

    model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        dtype=torch.bfloat16,
        device_map="cuda" if torch.cuda.is_available() else "cpu",
    )
    model.config.use_cache = False

    lora_cfg = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()

    train_args = TrainingArguments(
        output_dir=str(OUT_DIR / "checkpoints"),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        warmup_ratio=0.06,
        lr_scheduler_type="cosine",
        bf16=torch.cuda.is_available(),
        logging_steps=20,
        eval_strategy="epoch",
        save_strategy="no",
        report_to="none",
        remove_unused_columns=False,
        dataloader_num_workers=0,
    )

    trainer = Trainer(
        model=model,
        args=train_args,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        data_collator=make_collator(tokenizer.pad_token_id),
    )

    print("=== Starting LoRA fine-tuning ===")
    trainer.train()

    merged_dir = OUT_DIR / "merged_hf"
    print(f"=== Merging LoRA weights -> {merged_dir} ===")
    merged_model = model.merge_and_unload()
    merged_model.save_pretrained(merged_dir, safe_serialization=True)
    tokenizer.save_pretrained(merged_dir)

    elapsed = time.perf_counter() - t0
    print(f"Training + merge finished in {elapsed:.1f}s!")

    if not args.skip_ollama:
        export_to_ollama(merged_dir, args.ollama_name, args.quant)


if __name__ == "__main__":
    main()
