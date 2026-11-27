"""
Local on-demand static TTS engines for KVIK multilingual audio tours over Direct 3.0 P2P:
1. `ChatterboxMultilingualService` (`ResembleAI/chatterbox` multilingual 500M, 24kHz, MIT):
   - Handles German (`de`), Italian (`it`), Russian (`ru`), plus any of the 23 supported languages.
   - Supports optional zero-shot voice cloning via `custom:<file>.wav` from `VOICES_DIR`.
   - Lazy-loads onto CUDA (freeing idle Ollama/ComfyUI VRAM if needed) and auto-unloads after idle timeout.
2. `SileroUkrainianService` (`v4_ua.pt`, 48kHz, CPU — 0 MB VRAM):
   - Clean Ukrainian (`uk`) neural TTS with crisp diction & stress handling.
   - Downloads & caches `v4_ua.pt` locally and auto-unloads after idle timeout.
"""

from __future__ import annotations

import gc
import io
import logging
import os
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional, Tuple

import numpy as np
import soundfile as sf

from maya_sl_tts import _split_sentences, _wav_bytes_to_mp3, get_maya_sl_tts

logger = logging.getLogger("onmychat.multilingual_tts")

IDLE_UNLOAD_SECONDS = 180.0
CHATTERBOX_ML_DEFAULT_LANGS = {"de", "it", "ru"}
SILERO_UA_URL = "https://models.silero.ai/models/tts/ua/v4_ua.pt"
SILERO_CACHE_DIR = Path.home() / ".cache" / "silero_tts"


class ChatterboxMultilingualService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model = None
        self._device = "cpu"
        self._last_used = 0.0
        self._unload_timer: Optional[threading.Timer] = None

    def _schedule_idle_unload(self) -> None:
        if self._unload_timer is not None:
            self._unload_timer.cancel()
        t = threading.Timer(IDLE_UNLOAD_SECONDS, self._check_idle_unload)
        t.daemon = True
        t.start()
        self._unload_timer = t

    def _check_idle_unload(self) -> None:
        with self._lock:
            if self._model is not None and (time.monotonic() - self._last_used) >= IDLE_UNLOAD_SECONDS - 1:
                self._unload_locked()

    def _unload_locked(self) -> None:
        if self._model is None:
            return
        logger.info("[ChatterboxML] Unloading Chatterbox Multilingual TTS from VRAM after idle timeout")
        self._model = None
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        import torch
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS

        if torch.cuda.is_available():
            try:
                free_b, _ = torch.cuda.mem_get_info()
                if free_b < 3.5 * (1024 ** 3):
                    get_maya_sl_tts()._free_vram_if_needed()
                free_b, _ = torch.cuda.mem_get_info()
                free_mb = free_b // (1024 * 1024)
            except Exception:
                free_mb = 0
            self._device = "cuda" if free_mb >= 3200 else "cpu"
        else:
            self._device = "cpu"

        t0 = time.perf_counter()
        logger.info(f"[ChatterboxML] Loading ChatterboxMultilingualTTS on {self._device}...")
        self._model = ChatterboxMultilingualTTS.from_pretrained(device=self._device)
        logger.info(f"[ChatterboxML] Ready on {self._device} in {time.perf_counter() - t0:.1f}s (sr={self._model.sr})")

    def _resolve_audio_prompt(self, voice: str) -> Optional[str]:
        if voice and voice.startswith("custom:"):
            fname = os.path.basename(voice[len("custom:"):])
            cand = Path(__file__).resolve().parent / "data" / "voices" / fname
            if cand.is_file():
                return str(cand)
        return None

    def synthesize(
        self,
        text: str,
        lang: str,
        voice: str = "",
        out_format: str = "mp3",
    ) -> Tuple[bytes, float]:
        clean = (text or "").strip()
        if not clean:
            raise ValueError("Empty text for Chatterbox Multilingual TTS")
        lang_id = (lang or "de").strip().lower()[:2]

        with self._lock:
            self._ensure_loaded()
            import torch

            sr = int(getattr(self._model, "sr", 24000))
            ref_path = self._resolve_audio_prompt(voice)
            chunks = _split_sentences(clean, max_chars=240)
            waves: list[np.ndarray] = []
            pause = np.zeros(int(sr * 0.25), dtype=np.float32)

            for ch in chunks:
                with torch.inference_mode():
                    wav = self._model.generate(
                        ch,
                        language_id=lang_id,
                        audio_prompt_path=ref_path,
                        exaggeration=0.45,
                        cfg_weight=0.5,
                    )
                if hasattr(wav, "detach"):
                    wav = wav.detach().cpu().float().numpy()
                arr = np.asarray(wav, dtype=np.float32).reshape(-1)
                if arr.size > 0:
                    waves.extend([arr, pause])

            if not waves:
                raise RuntimeError(f"ChatterboxML produced empty audio for lang={lang_id}")

            full_wav = np.concatenate(waves[:-1]) if len(waves) > 1 else waves[0]
            duration_s = float(len(full_wav) / float(sr))
            self._last_used = time.monotonic()
            self._schedule_idle_unload()

        buf = io.BytesIO()
        sf.write(buf, full_wav, sr, format="WAV")
        wav_bytes = buf.getvalue()
        if out_format.lower() == "wav":
            return wav_bytes, duration_s
        return _wav_bytes_to_mp3(wav_bytes, bitrate="192k"), duration_s


class SileroUkrainianService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model = None
        self._last_used = 0.0
        self._unload_timer: Optional[threading.Timer] = None

    def _schedule_idle_unload(self) -> None:
        if self._unload_timer is not None:
            self._unload_timer.cancel()
        t = threading.Timer(IDLE_UNLOAD_SECONDS, self._check_idle_unload)
        t.daemon = True
        t.start()
        self._unload_timer = t

    def _check_idle_unload(self) -> None:
        with self._lock:
            if self._model is not None and (time.monotonic() - self._last_used) >= IDLE_UNLOAD_SECONDS - 1:
                self._unload_locked()

    def _unload_locked(self) -> None:
        if self._model is None:
            return
        logger.info("[SileroUA] Unloading Silero v4_ua from RAM after idle timeout")
        self._model = None
        gc.collect()

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        import torch

        SILERO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        model_path = SILERO_CACHE_DIR / "v4_ua.pt"
        if not model_path.is_file() or model_path.stat().st_size < 1_000_000:
            logger.info(f"[SileroUA] Downloading {SILERO_UA_URL} -> {model_path}")
            tmp_path = model_path.with_suffix(".pt.tmp")
            urllib.request.urlretrieve(SILERO_UA_URL, str(tmp_path))
            tmp_path.replace(model_path)

        t0 = time.perf_counter()
        model = torch.package.PackageImporter(str(model_path)).load_pickle("tts_models", "model")
        model.to(torch.device("cpu"))
        self._model = model
        logger.info(
            f"[SileroUA] Ready on CPU in {time.perf_counter() - t0:.1f}s "
            f"(speakers={getattr(model, 'speakers', [])})"
        )

    def synthesize(
        self,
        text: str,
        speaker: str = "mykyta",
        out_format: str = "mp3",
    ) -> Tuple[bytes, float]:
        clean = (text or "").strip()
        if not clean:
            raise ValueError("Empty text for Silero Ukrainian TTS")

        with self._lock:
            self._ensure_loaded()
            sr = 48000
            avail = list(getattr(self._model, "speakers", []) or ["mykyta"])
            eff_speaker = speaker if speaker in avail else (avail[0] if avail else "mykyta")

            chunks = _split_sentences(clean, max_chars=700)
            waves: list[np.ndarray] = []
            pause = np.zeros(int(sr * 0.25), dtype=np.float32)

            for ch in chunks:
                audio = self._model.apply_tts(
                    text=ch,
                    speaker=eff_speaker,
                    sample_rate=sr,
                    put_accent=True,
                    put_yo=True,
                )
                if hasattr(audio, "detach"):
                    audio = audio.detach().cpu().float().numpy()
                arr = np.asarray(audio, dtype=np.float32).reshape(-1)
                if arr.size > 0:
                    waves.extend([arr, pause])

            if not waves:
                raise RuntimeError("SileroUA produced empty audio")

            full_wav = np.concatenate(waves[:-1]) if len(waves) > 1 else waves[0]
            duration_s = float(len(full_wav) / float(sr))
            self._last_used = time.monotonic()
            self._schedule_idle_unload()

        buf = io.BytesIO()
        sf.write(buf, full_wav, sr, format="WAV")
        wav_bytes = buf.getvalue()
        if out_format.lower() == "wav":
            return wav_bytes, duration_s
        return _wav_bytes_to_mp3(wav_bytes, bitrate="192k"), duration_s


_CB_ML_INSTANCE: Optional[ChatterboxMultilingualService] = None
_SILERO_UA_INSTANCE: Optional[SileroUkrainianService] = None


def get_chatterbox_ml_tts() -> ChatterboxMultilingualService:
    global _CB_ML_INSTANCE
    if _CB_ML_INSTANCE is None:
        _CB_ML_INSTANCE = ChatterboxMultilingualService()
    return _CB_ML_INSTANCE


def get_silero_ua_tts() -> SileroUkrainianService:
    global _SILERO_UA_INSTANCE
    if _SILERO_UA_INSTANCE is None:
        _SILERO_UA_INSTANCE = SileroUkrainianService()
    return _SILERO_UA_INSTANCE
