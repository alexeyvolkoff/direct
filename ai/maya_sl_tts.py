"""
Local Slovenian TTS engine powered by `texdata/Maya1-Slovenian-TTS`
(`maya-research/maya1` 3B + SNAC 24kHz + espeak-ng `sl` IPA phonemizer).

Designed for on-demand / static audio synthesis (e.g. KVIK audio tours over
Direct 3.0 P2P). Lazy-loads onto CUDA, frees idle ComfyUI/Ollama VRAM when
needed, and auto-unloads after idle timeout so it never hogs GPU memory.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.request
from typing import Optional, Tuple

import numpy as np
import soundfile as sf

logger = logging.getLogger("onmychat.maya_sl_tts")

os.environ.setdefault("PHONEMIZER_ESPEAK_LIBRARY", "/usr/lib/x86_64-linux-gnu/libespeak-ng.so.1")

CODE_END = 128258
OFFSET = 128266
SNAC_MIN, SNAC_MAX = 128266, 156937
BASE_MODEL = "maya-research/maya1"
ADAPTER_MODEL = "texdata/Maya1-Slovenian-TTS"
SNAC_MODEL = "hubertsiuzdak/snac_24khz"
DEFAULT_SPEAKER = "Artur-B-G0911"
IDLE_UNLOAD_SECONDS = 180.0


def _unpack_snac(ids: list[int]) -> list[list[int]]:
    frames = len(ids) // 7
    ids = ids[: frames * 7]
    l1, l2, l3 = [], [], []
    for i in range(frames):
        s = ids[i * 7 : (i + 1) * 7]
        l1.append((s[0] - OFFSET) % 4096)
        l2 += [(s[1] - OFFSET) % 4096, (s[4] - OFFSET) % 4096]
        l3 += [(s[2] - OFFSET) % 4096, (s[3] - OFFSET) % 4096, (s[5] - OFFSET) % 4096, (s[6] - OFFSET) % 4096]
    return [l1, l2, l3]


def _split_sentences(text: str, max_chars: int = 160) -> list[str]:
    parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    chunks: list[str] = []
    buf = ""
    for p in parts:
        if buf and len(buf) + 1 + len(p) > max_chars:
            chunks.append(buf)
            buf = p
        else:
            buf = f"{buf} {p}".strip() if buf else p
    if buf:
        chunks.append(buf)
    return chunks or [text.strip()]


def _wav_bytes_to_mp3(wav_bytes: bytes, bitrate: str = "192k") -> bytes:
    proc = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "wav", "-i", "pipe:0", "-f", "mp3", "-b:a", bitrate, "pipe:1"],
        input=wav_bytes,
        capture_output=True,
        check=True,
    )
    return proc.stdout


class MayaSlovenianTTS:
    def __init__(self):
        self._lock = threading.Lock()
        self._model = None
        self._tok = None
        self._snac = None
        self._espeak = None
        self._sep = None
        self._device = "cpu"
        self._last_used = 0.0
        self._unload_timer: Optional[threading.Timer] = None

    def _free_vram_if_needed(self) -> None:
        try:
            import torch
            if not torch.cuda.is_available():
                return
            free_b, _ = torch.cuda.mem_get_info()
            if free_b >= 7.5 * (1024 ** 3):
                return
        except Exception:
            return
        # Gently ask idle ComfyUI (8190) and Ollama GPU models to unload
        for url in ("http://127.0.0.1:8190/free", "http://127.0.0.1:8188/free"):
            try:
                req = urllib.request.Request(
                    url,
                    data=json.dumps({"unload_models": True, "free_memory": True}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=5):
                    pass
            except Exception:
                pass
        try:
            with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=4) as r:
                ps = json.loads(r.read())
            for m in ps.get("models", []):
                if m.get("size_vram", 0) > 0:
                    req = urllib.request.Request(
                        "http://127.0.0.1:11434/api/generate",
                        data=json.dumps({"model": m["name"], "keep_alive": 0}).encode(),
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=8):
                        pass
        except Exception:
            pass
        time.sleep(1.5)

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        self._free_vram_if_needed()
        import torch
        from peft import PeftModel
        from phonemizer.backend import EspeakBackend
        from phonemizer.separator import Separator
        from snac import SNAC
        from transformers import AutoModelForCausalLM, AutoTokenizer

        t0 = time.perf_counter()
        self._device = "cuda" if torch.cuda.is_available() else "cpu"
        logger.info(f"[MayaSL] Loading {BASE_MODEL} + {ADAPTER_MODEL} on {self._device}...")
        self._tok = AutoTokenizer.from_pretrained(BASE_MODEL)
        dtype = torch.bfloat16 if self._device == "cuda" else torch.float32
        base = AutoModelForCausalLM.from_pretrained(
            BASE_MODEL, dtype=dtype, attn_implementation="sdpa"
        ).to(self._device)
        self._model = PeftModel.from_pretrained(base, ADAPTER_MODEL).eval()
        self._snac = SNAC.from_pretrained(SNAC_MODEL).eval().to(self._device)
        self._espeak = EspeakBackend("sl", with_stress=True, preserve_punctuation=True)
        self._sep = Separator(phone="", word=" ")
        logger.info(f"[MayaSL] Loaded in {time.perf_counter() - t0:.1f}s on {self._device}")

    def _schedule_idle_unload(self) -> None:
        if self._unload_timer is not None:
            self._unload_timer.cancel()
        self._unload_timer = threading.Timer(IDLE_UNLOAD_SECONDS, self._check_idle_unload)
        self._unload_timer.daemon = True
        self._unload_timer.start()

    def _check_idle_unload(self) -> None:
        with self._lock:
            if self._model is not None and (time.monotonic() - self._last_used) >= IDLE_UNLOAD_SECONDS - 1:
                self._unload_locked()

    def _unload_locked(self) -> None:
        if self._model is None:
            return
        logger.info("[MayaSL] Unloading Maya1 Slovenian TTS from VRAM after idle timeout")
        self._model = None
        self._snac = None
        self._tok = None
        try:
            import gc, torch
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def synthesize(self, text: str, speaker: str = DEFAULT_SPEAKER, out_format: str = "mp3") -> Tuple[bytes, float]:
        clean = (text or "").strip()
        if not clean:
            raise ValueError("Empty text for Maya1 Slovenian TTS")
        desc = f"A warm, clear Slovenian voice, speaker {speaker or DEFAULT_SPEAKER}."
        with self._lock:
            self._ensure_loaded()
            import torch

            chunks = _split_sentences(clean)
            waves: list[np.ndarray] = []
            pause = np.zeros(int(24000 * 0.25), dtype=np.float32)
            for ch in chunks:
                phonemes = self._espeak.phonemize([ch], separator=self._sep, strip=True)[0]
                prompt = self._tok.apply_chat_template(
                    [{"role": "user", "content": f'<description="{desc}"> {phonemes}'}],
                    tokenize=False,
                    add_generation_prompt=True,
                )
                ids = self._tok(prompt, add_special_tokens=False, return_tensors="pt").input_ids.to(self._device)
                with torch.inference_mode():
                    out = self._model.generate(
                        ids,
                        max_new_tokens=1800,
                        do_sample=True,
                        temperature=0.72,
                        top_p=0.9,
                        repetition_penalty=1.1,
                        eos_token_id=CODE_END,
                        pad_token_id=CODE_END,
                    )
                gen = out[0, ids.shape[1] :].tolist()
                snac_ids = [t for t in gen if SNAC_MIN <= t <= SNAC_MAX]
                if len(snac_ids) < 7:
                    raise RuntimeError(f"MayaSL produced no audio for chunk: {ch[:60]}")
                codes = [torch.tensor(c, device=self._device).unsqueeze(0) for c in _unpack_snac(snac_ids)]
                with torch.inference_mode():
                    audio = self._snac.decoder(self._snac.quantizer.from_codes(codes))[0, 0].cpu().numpy().astype(np.float32)
                waves.extend([audio, pause])

            full_wav = np.concatenate(waves[:-1]) if len(waves) > 1 else waves[0]
            duration_s = float(len(full_wav) / 24000.0)
            self._last_used = time.monotonic()
            self._schedule_idle_unload()

        buf = io.BytesIO()
        sf.write(buf, full_wav, 24000, format="WAV")
        wav_bytes = buf.getvalue()
        if out_format.lower() == "wav":
            return wav_bytes, duration_s
        return _wav_bytes_to_mp3(wav_bytes, bitrate="192k"), duration_s


_INSTANCE: Optional[MayaSlovenianTTS] = None


def get_maya_sl_tts() -> MayaSlovenianTTS:
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = MayaSlovenianTTS()
    return _INSTANCE
