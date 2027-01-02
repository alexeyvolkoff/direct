#!/usr/bin/env python3
"""
Direct Sovereign Node — Pay-As-You-Go Idle Auto-Sleep Watchdog for Vast.ai.

Monitors real workload signals every 30 seconds:
  1. Active GPU compute (`nvidia-smi` utilization >= 5%)
  2. ComfyUI queue (`http://127.0.0.1:8188/queue` running or pending jobs)
  3. Active model downloads (`download_models.py` or `ollama pull`)
  4. Active Ollama models loaded in VRAM (`http://127.0.0.1:11434/api/ps`)
  5. Recent HTTP/WebSocket traffic in Direct AI (`:4000`) or Personal Gun Hub (`:8765`) logs

When all signals remain idle continuously for `IDLE_SLEEP_MINUTES` (default: 20),
flushes `/workspace` and stops the Vast.ai instance (`{"state": "stopped"}`) via
the Vast.ai REST API so GPU billing drops to zero (storage-only) until woken up.

Environment variables:
  IDLE_SLEEP_MINUTES : Minutes of inactivity before auto-stop (0 = disabled, default 20)
  VAST_API_KEY       : User's Vast.ai API key (required for self-stop)
  CONTAINER_ID       : Vast.ai instance ID (auto-injected by Vast.ai)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WORKSPACE = os.environ.get("WORKSPACE", "/workspace")
IDLE_MINUTES = float(os.environ.get("IDLE_SLEEP_MINUTES", "20") or "0")
CHECK_INTERVAL_S = 30
COMFY_PORT = int(os.environ.get("COMFY_PORT", "18188"))
OLLAMA_PORT = int(os.environ.get("OLLAMA_PORT", "11434"))
DIRECT_AI_LOG = os.environ.get("DIRECT_AI_LOG", "/var/log/direct-ai.log")
GUN_HUB_LOG = os.environ.get("GUN_HUB_LOG", "/var/log/direct-gun-hub.log")
ACTIVITY_STAMP = os.environ.get("DIRECT_ACTIVITY_FILE", "/tmp/direct_last_activity.ts")


def _detect_container_id() -> str:
    for key in ("CONTAINER_ID", "VAST_CONTAINERID", "VAST_INSTANCE_ID"):
        val = (os.environ.get(key) or "").strip()
        if val.isdigit():
            return val
    for path in ("/etc/vast_container_id", "/var/run/vast_container_id"):
        try:
            txt = Path(path).read_text().strip()
            if txt.isdigit():
                return txt
        except OSError:
            pass
    # Fallback: CONTAINER_ID sometimes appears as hostname prefix on Vast.ai
    host = (os.environ.get("HOSTNAME") or "").strip()
    if host.isdigit():
        return host
    return ""


def _gpu_busy() -> bool:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL,
            timeout=5,
        ).decode()
        for line in out.splitlines():
            line = line.strip()
            if line and float(line) >= 5.0:
                return True
    except Exception:
        pass
    return False


def _comfy_busy() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{COMFY_PORT}/queue", timeout=3) as r:
            data = json.loads(r.read().decode())
        return bool(data.get("queue_running") or data.get("queue_pending"))
    except Exception:
        return False


def _ollama_busy() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{OLLAMA_PORT}/api/ps", timeout=3) as r:
            data = json.loads(r.read().decode())
        return bool(data.get("models"))
    except Exception:
        return False


def _downloads_active() -> bool:
    try:
        out = subprocess.check_output(
            ["pgrep", "-f", "download_models\\.py|ollama pull|huggingface-cli"],
            stderr=subprocess.DEVNULL,
            timeout=3,
        ).decode().strip()
        return bool(out)
    except Exception:
        return False


def _recent_file_activity(now: float, window_s: float) -> bool:
    for path in (DIRECT_AI_LOG, GUN_HUB_LOG, ACTIVITY_STAMP):
        try:
            st = os.stat(path)
            if (now - st.st_mtime) < window_s:
                return True
        except OSError:
            pass
    return False


def _stop_vast_instance(api_key: str, instance_id: str) -> bool:
    url = f"https://console.vast.ai/api/v0/instances/{instance_id}/"
    payload = json.dumps({"state": "stopped"}).encode()
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="PUT",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode()[:300]
            print(f"[IdleWatchdog] Vast.ai stop requested (HTTP {resp.status}): {body}", flush=True)
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as exc:
        print(f"[IdleWatchdog] Vast.ai stop HTTP {exc.code}: {exc.read().decode()[:300]}", flush=True)
        return False
    except Exception as exc:
        print(f"[IdleWatchdog] Vast.ai stop failed: {exc}", flush=True)
        return False


def main() -> int:
    if IDLE_MINUTES <= 0:
        print("[IdleWatchdog] Auto-sleep disabled (IDLE_SLEEP_MINUTES=0).", flush=True)
        return 0

    api_key = (os.environ.get("VAST_API_KEY") or "").strip()
    instance_id = _detect_container_id()
    if not api_key or not instance_id:
        print(
            f"[IdleWatchdog] Standby: auto-sleep requires VAST_API_KEY and Vast CONTAINER_ID "
            f"(api_key={'set' if api_key else 'unset'}, instance_id='{instance_id or 'unknown'}').",
            flush=True,
        )
        return 0

    idle_limit_s = IDLE_MINUTES * 60.0
    last_active = time.time()
    print(
        f"[IdleWatchdog] Armed for Vast instance {instance_id}: auto-sleep after {IDLE_MINUTES:.0f} min idle.",
        flush=True,
    )

    while True:
        time.sleep(CHECK_INTERVAL_S)
        now = time.time()
        reason = None
        if _downloads_active():
            reason = "model_download"
        elif _comfy_busy():
            reason = "comfyui_queue"
        elif _gpu_busy():
            reason = "gpu_compute"
        elif _ollama_busy():
            reason = "ollama_active"
        elif _recent_file_activity(now, window_s=CHECK_INTERVAL_S + 5):
            reason = "api_or_hub_traffic"

        if reason:
            last_active = now
            continue

        idle_s = now - last_active
        if idle_s >= idle_limit_s:
            print(
                f"[IdleWatchdog] Node idle for {idle_s / 60.0:.1f} min (>= {IDLE_MINUTES:.0f} min). "
                "Flushing workspace and putting Vast.ai instance to sleep...",
                flush=True,
            )
            try:
                subprocess.run(["sync"], check=False, timeout=15)
            except Exception:
                pass
            if _stop_vast_instance(api_key, instance_id):
                # Give Vast.ai host time to stop the container cleanly
                time.sleep(60)
                last_active = time.time()
            else:
                # Retry after 2 minutes if transient network issue
                last_active = now - idle_limit_s + 120.0


if __name__ == "__main__":
    sys.exit(main())
