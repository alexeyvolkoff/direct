#!/usr/bin/env python3
"""
Direct Personal LoRA Pull-Worker (Open-Source, Apache-2.0)
Connect ANY GPU you already own or pay for — Google Colab Pro (A100/L4/H100),
RunPod, Lambda, or a second home PC (RTX 4090/5090) — to your Direct AI Node.

Highlights:
- Pull-only HTTPS architecture: zero SSH, zero port forwarding, zero ngrok.
- Pre-caches base `krea/Krea-2-Raw` weights once in `--cache-dir` (e.g. Google Drive
  `/content/drive/MyDrive/direct-krea2-cache`) so repeat trainings have 0s download time.
- Strict Zero-Retention Privacy: customer selfies & trained weights live strictly in
  ephemeral `/tmp/direct_plora_<job_id>` (mode 0700), NEVER touch `--cache-dir` or
  Google Drive, and are wiped in `finally:`.
- Auto-tunes full BF16 on >=36 GB VRAM (A100 / H100 / L40S) and `qfloat8` + `low_vram`
  on 24 GB GPUs (Colab L4 / RTX 4090).

Usage:
  python3 direct_lora_worker.py \
      --server-url https://ai-agent.direct \
      --token dlw_YOUR_WORKER_TOKEN \
      --cache-dir /content/drive/MyDrive/direct-krea2-cache \
      --provider colab
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import time
from typing import Any, Dict, Optional, Tuple

import requests
import yaml

BASE_MODEL_REPO = "krea/Krea-2-Raw"
STEP_RE = re.compile(r"(\d+)\s*/\s*(\d+)")


def detect_gpu() -> Tuple[str, float]:
    """Detects primary NVIDIA GPU name and total VRAM in GB via nvidia-smi."""
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=10,
        ).strip()
        if out:
            first = out.splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            name = parts[0] if parts else "NVIDIA GPU"
            vram_gb = round(float(parts[1]) / 1024.0, 1) if len(parts) > 1 else 24.0
            return name, vram_gb
    except Exception:
        pass
    return "GPU", 24.0


def ensure_krea2_cached(cache_dir: str, hf_token: str = "") -> str:
    """Downloads `krea/Krea-2-Raw` once into `cache_dir/huggingface` using fast `hf_transfer`."""
    hf_home = os.path.join(os.path.abspath(cache_dir), "huggingface")
    hub_dir = os.path.join(hf_home, "hub")
    os.makedirs(hub_dir, exist_ok=True)

    os.environ["HF_HOME"] = hf_home
    os.environ["HF_HUB_CACHE"] = hub_dir
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
    os.environ["HF_HUB_DOWNLOAD_TIMEOUT"] = "180"
    if hf_token:
        os.environ["HF_TOKEN"] = hf_token
        os.environ["HUGGING_FACE_HUB_TOKEN"] = hf_token

    from huggingface_hub import snapshot_download

    marker = os.path.join(hf_home, ".krea2_raw_ready")
    if os.path.isfile(marker):
        try:
            local_dir = snapshot_download(
                repo_id=BASE_MODEL_REPO,
                local_files_only=True,
                cache_dir=hub_dir,
            )
            if os.path.isdir(local_dir):
                return local_dir
        except Exception:
            pass

    print(f"[DirectWorker] Pre-caching {BASE_MODEL_REPO} into {hub_dir} (one-time)...", flush=True)
    local_dir = snapshot_download(
        repo_id=BASE_MODEL_REPO,
        token=hf_token or None,
        cache_dir=hub_dir,
    )
    with open(marker, "w", encoding="utf-8") as fh:
        fh.write(f"ready:{int(time.time())}:{local_dir}\n")
    print(f"[DirectWorker] Cached {BASE_MODEL_REPO} -> {local_dir}", flush=True)
    return local_dir


def post_progress(base_url: str, headers: Dict[str, str], job_id: str, percent: int, detail: str) -> None:
    try:
        requests.post(
            f"{base_url}/personal-lora/worker/jobs/{job_id}/progress",
            headers=headers,
            json={"percent": int(percent), "detail": str(detail)[:140], "status": "training"},
            timeout=15,
        )
    except Exception:
        pass


def report_failure(base_url: str, headers: Dict[str, str], job_id: str, error_text: str) -> None:
    try:
        requests.post(
            f"{base_url}/personal-lora/worker/jobs/{job_id}/fail",
            headers=headers,
            json={"error": str(error_text)[:400]},
            timeout=20,
        )
    except Exception:
        pass


def run_job(
    base_url: str,
    headers: Dict[str, str],
    job: Dict[str, Any],
    ai_toolkit_dir: str,
    cache_dir: str,
    gpu_name: str,
    vram_gb: float,
    hf_token_override: str = "",
) -> None:
    job_id = str(job["job_id"])
    safe_job = re.sub(r"[^a-zA-Z0-9_-]", "", job_id)[:48] or "job"
    job_dir = f"/tmp/direct_plora_{safe_job}"
    dataset_dir = os.path.join(job_dir, "dataset")
    out_dir = os.path.join(job_dir, "out")
    cfg_yaml_path = os.path.join(job_dir, "train_config.yaml")

    try:
        shutil.rmtree(job_dir, ignore_errors=True)
        os.makedirs(dataset_dir, mode=0o700, exist_ok=True)
        os.makedirs(out_dir, mode=0o700, exist_ok=True)

        hf_token = hf_token_override or str(job.get("hf_token") or "").strip() or os.environ.get("HF_TOKEN", "")
        post_progress(base_url, headers, job_id, 18, f"Preparing Krea-2-Raw cache on {gpu_name}...")
        local_model_dir = ensure_krea2_cached(cache_dir, hf_token=hf_token)

        post_progress(base_url, headers, job_id, 24, "Downloading EXIF-stripped selfies into ephemeral /tmp...")
        bundle_url = f"{base_url}/personal-lora/worker/jobs/{job_id}/bundle"
        rb = requests.get(bundle_url, headers=headers, timeout=120)
        if rb.status_code != 200:
            raise RuntimeError(f"Failed downloading training bundle (HTTP {rb.status_code})")

        with tarfile.open(fileobj=io.BytesIO(rb.content), mode="r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                base = os.path.basename(member.name)
                if not base or base.startswith(".") or "/" in base or "\\" in base:
                    continue
                if not (base.endswith(".jpg") or base.endswith(".jpeg") or base.endswith(".png") or base.endswith(".txt")):
                    continue
                src_f = tf.extractfile(member)
                if src_f is None:
                    continue
                dst_p = os.path.join(dataset_dir, base)
                with open(dst_p, "wb") as out_f:
                    out_f.write(src_f.read())
                os.chmod(dst_p, 0o600)

        # Tune config automatically for GPU VRAM (full BF16 on >=36GB, qfloat8 low_vram on 24GB)
        low_vram = bool(vram_gb < 35.0)
        cfg = json.loads(json.dumps(job["config"]))
        proc_cfg = cfg["config"]["process"][0]
        proc_cfg["training_folder"] = out_dir
        proc_cfg["datasets"][0]["folder_path"] = dataset_dir
        proc_cfg["model"]["name_or_path"] = local_model_dir
        proc_cfg["model"]["quantize"] = low_vram
        proc_cfg["model"]["quantize_te"] = low_vram
        proc_cfg["model"]["low_vram"] = low_vram
        proc_cfg["train"]["layer_offloading"] = low_vram
        proc_cfg["train"]["layer_offloading_transformer_percent"] = 0.5 if low_vram else 0.0
        proc_cfg.pop("meta", None)

        with open(cfg_yaml_path, "w", encoding="utf-8") as fh:
            yaml.safe_dump(cfg, fh, sort_keys=False, allow_unicode=True)

        env = dict(os.environ)
        env["HF_HOME"] = os.path.join(os.path.abspath(cache_dir), "huggingface")
        env["HF_HUB_CACHE"] = os.path.join(os.path.abspath(cache_dir), "huggingface", "hub")
        env["HF_HUB_DISABLE_XET"] = "1"
        env["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
        env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        if hf_token:
            env["HF_TOKEN"] = hf_token
            env["HUGGING_FACE_HUB_TOKEN"] = hf_token

        mode_lbl = "qfloat8 24GB" if low_vram else "full BF16"
        post_progress(base_url, headers, job_id, 32, f"Starting Krea 2 LoRA training on {gpu_name} ({mode_lbl})...")
        print(f"[DirectWorker] Training job {job_id} ({job.get('name')}) on {gpu_name} ({vram_gb} GB, {mode_lbl})", flush=True)

        proc = subprocess.Popen(
            [sys.executable, "-u", os.path.join(ai_toolkit_dir, "run.py"), cfg_yaml_path],
            cwd=ai_toolkit_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            bufsize=0,
        )

        tail_lines = []
        pending = b""
        last_step = -1
        last_emit = 0.0
        assert proc.stdout is not None

        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                lines_raw = [pending] if pending else []
                pending = b""
            else:
                blk = pending + chunk
                parts = re.split(rb"[\r\n]+", blk)
                pending = parts.pop() if parts else b""
                if len(pending) > 16384:
                    pending = pending[-4096:]
                lines_raw = parts

            for raw_line in lines_raw:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                tail_lines.append(line)
                if len(tail_lines) > 40:
                    tail_lines.pop(0)
                sm = STEP_RE.search(line)
                if sm and ("it/s" in line or "s/it" in line or "loss" in line.lower()):
                    cur_s, tot_s = int(sm.group(1)), int(sm.group(2))
                    now_ts = time.time()
                    if tot_s >= 500 and cur_s <= tot_s and cur_s != last_step and (now_ts - last_emit >= 3.0 or cur_s == tot_s):
                        last_step = cur_s
                        last_emit = now_ts
                        pct = 35 + int((cur_s / float(tot_s)) * 53)
                        print(f"[DirectWorker] {job_id}: Step {cur_s}/{tot_s} ({pct}%)", flush=True)
                        post_progress(base_url, headers, job_id, min(88, pct), f"Step {cur_s}/{tot_s} ({gpu_name})")
            if not chunk:
                break

        rc = proc.wait()
        if rc != 0:
            err_tail = " | ".join(tail_lines[-6:])[-360:]
            raise RuntimeError(f"ai-toolkit exited {rc}: {err_tail}")

        candidates = []
        for root, _, files in os.walk(out_dir):
            for fn in files:
                if fn.endswith(".safetensors"):
                    fp = os.path.join(root, fn)
                    candidates.append((os.path.getmtime(fp), fp))
        if not candidates:
            raise RuntimeError("No .safetensors output produced by ai-toolkit.")
        candidates.sort(key=lambda x: x[0], reverse=True)
        final_lora = candidates[0][1]

        post_progress(base_url, headers, job_id, 90, "Uploading trained .safetensors to private DID vault...")
        h = hashlib.sha256()
        with open(final_lora, "rb") as fh:
            for blk in iter(lambda: fh.read(4 * 1024 * 1024), b""):
                h.update(blk)
        sha256_hex = h.hexdigest()

        up_url = f"{base_url}/personal-lora/worker/jobs/{job_id}/upload"
        uploaded = False
        last_err = ""
        for attempt in range(1, 4):
            try:
                with open(final_lora, "rb") as fh:
                    ru = requests.post(
                        up_url,
                        headers=headers,
                        data={"sha256": sha256_hex},
                        files={"file": (os.path.basename(final_lora), fh, "application/octet-stream")},
                        timeout=300,
                    )
                if 200 <= ru.status_code < 300:
                    uploaded = True
                    break
                last_err = f"HTTP {ru.status_code}: {ru.text[:200]}"
            except Exception as exc:
                last_err = str(exc)
            time.sleep(5)

        if not uploaded:
            raise RuntimeError(f"Upload failed after 3 attempts: {last_err}")

        print(f"[DirectWorker] Job {job_id} complete! .safetensors uploaded & verified ({sha256_hex[:12]}).", flush=True)
    except Exception as exc:
        print(f"[DirectWorker] Job {job_id} failed: {exc}", file=sys.stderr, flush=True)
        report_failure(base_url, headers, job_id, str(exc))
    finally:
        # Strict Zero-Retention: permanently wipe ephemeral selfies & output weights
        shutil.rmtree(job_dir, ignore_errors=True)
        print(f"[DirectWorker] Ephemeral workspace {job_dir} wiped.", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Direct Personal LoRA Pull-Worker (Colab / RunPod / Own GPU)")
    parser.add_argument("--server-url", default=os.environ.get("DIRECT_NODE_URL", ""), help="Direct AI Node base URL (e.g. https://ai-agent.direct)")
    parser.add_argument("--token", default=os.environ.get("DIRECT_WORKER_TOKEN", ""), help="Worker token from Personal LoRA Studio")
    parser.add_argument("--cache-dir", default=os.environ.get("DIRECT_CACHE_DIR", "/tmp/direct-krea2-cache"), help="Persistent cache dir for Krea-2-Raw (e.g. Google Drive)")
    parser.add_argument("--ai-toolkit-dir", default=os.environ.get("AI_TOOLKIT_DIR", "/content/ai-toolkit"), help="Path to ostris/ai-toolkit clone")
    parser.add_argument("--hf-token", default=os.environ.get("HF_TOKEN", ""), help="Optional HuggingFace token for gated weights")
    parser.add_argument("--provider", default=os.environ.get("DIRECT_WORKER_PROVIDER", "byo"), help="Provider label (colab / runpod / local / byo)")
    parser.add_argument("--label", default="", help="Friendly worker name")
    parser.add_argument("--precache", action="store_true", help="Pre-download Krea-2-Raw into --cache-dir on startup before polling")
    parser.add_argument("--once", action="store_true", help="Exit cleanly after finishing 1 training job")
    args = parser.parse_args()

    base_url = args.server_url.strip().rstrip("/")
    token = args.token.strip()
    if not base_url or not token:
        print("ERROR: --server-url and --token (or DIRECT_NODE_URL / DIRECT_WORKER_TOKEN) are required.", file=sys.stderr)
        sys.exit(2)

    gpu_name, vram_gb = detect_gpu()
    worker_id = f"{args.provider}_{socket.gethostname()[:16]}_{os.getpid()}"
    label = args.label.strip() or f"{args.provider.upper()} · {gpu_name}"
    headers = {"X-Worker-Token": token}

    print(f"[DirectWorker] Online: {label} ({vram_gb} GB VRAM) -> {base_url}", flush=True)
    if args.precache:
        ensure_krea2_cached(args.cache_dir, hf_token=args.hf_token)

    while True:
        try:
            r = requests.post(
                f"{base_url}/personal-lora/worker/poll",
                headers=headers,
                json={
                    "worker_id": worker_id,
                    "label": label,
                    "gpu_name": gpu_name,
                    "vram_gb": vram_gb,
                    "provider": args.provider,
                },
                timeout=20,
            )
            if r.status_code == 401:
                print("[DirectWorker] Invalid worker token (HTTP 401). Check your token in Direct Studio.", file=sys.stderr, flush=True)
                time.sleep(15)
                continue
            if r.status_code != 200:
                print(f"[DirectWorker] Poll HTTP {r.status_code}: {r.text[:160]}", flush=True)
                time.sleep(10)
                continue
            data = r.json()
            job = data.get("job")
            if isinstance(job, dict) and job.get("job_id"):
                run_job(
                    base_url=base_url,
                    headers=headers,
                    job=job,
                    ai_toolkit_dir=args.ai_toolkit_dir,
                    cache_dir=args.cache_dir,
                    gpu_name=gpu_name,
                    vram_gb=vram_gb,
                    hf_token_override=args.hf_token,
                )
                if args.once:
                    print("[DirectWorker] --once completed, exiting.", flush=True)
                    break
            else:
                time.sleep(max(3, int(data.get("poll_interval_s", 5))))
        except KeyboardInterrupt:
            print("\n[DirectWorker] Stopped by user.", flush=True)
            break
        except Exception as exc:
            print(f"[DirectWorker] Poll error: {exc}", flush=True)
            time.sleep(8)


if __name__ == "__main__":
    main()
