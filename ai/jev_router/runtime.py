"""
Direct Layer 0 — Jev-like CPU-only ONNX INT8 Discriminative Reflex Runtime.

Runs a single forward pass (~10-25 ms on CPU, 0 MB VRAM, zero torch dependency at runtime)
over `direct-jev-l0-int8.onnx` and returns calibrated typed decisions:
  - intent      : (label, confidence)
  - tool_group  : (label, confidence)
  - safety      : (is_safe, p_unsafe)
  - voice_eot   : (label, confidence)  # complete | incomplete | control
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

logger = logging.getLogger("direct.jev")

ROOT = Path(__file__).resolve().parent
DEFAULT_MODEL_DIR = ROOT / "out"


@dataclass
class JevDecision:
    intent: str
    intent_conf: float
    tool_group: str
    tool_group_conf: float
    is_safe: bool
    p_unsafe: float
    voice_eot: str
    voice_eot_conf: float
    latency_ms: float


def _softmax(logits: np.ndarray) -> np.ndarray:
    x = logits - np.max(logits)
    e = np.exp(x)
    return e / np.sum(e)


class JevReflexEngine:
    """Thread-safe lazy-loaded ONNX Runtime INT8 multi-head reflex classifier."""

    def __init__(self, model_dir: Path | str = DEFAULT_MODEL_DIR):
        self.model_dir = Path(model_dir)
        self._lock = threading.Lock()
        self._session = None
        self._tokenizer = None
        self._meta: dict = {}
        self._load_failed = False

    def is_available(self) -> bool:
        if self._session is not None:
            return True
        if self._load_failed:
            return False
        onnx_path = self._resolve_onnx_path()
        return onnx_path is not None and (self.model_dir / "meta.json").is_file()

    def _resolve_onnx_path(self) -> Optional[Path]:
        for name in ("direct-jev-l0-int8.onnx", "direct-jev-l0.onnx"):
            p = self.model_dir / name
            if p.is_file():
                return p
        return None

    def _ensure_loaded(self) -> bool:
        if self._session is not None:
            return True
        if self._load_failed:
            return False
        with self._lock:
            if self._session is not None:
                return True
            if self._load_failed:
                return False
            try:
                import onnxruntime as ort
                from tokenizers import Tokenizer

                onnx_path = self._resolve_onnx_path()
                meta_path = self.model_dir / "meta.json"
                tok_path = self.model_dir / "tokenizer.json"
                if not onnx_path or not meta_path.is_file() or not tok_path.is_file():
                    self._load_failed = True
                    return False

                self._meta = json.loads(meta_path.read_text(encoding="utf-8"))
                self._tokenizer = Tokenizer.from_file(str(tok_path))
                max_len = int(self._meta.get("max_len", 128))
                self._tokenizer.enable_truncation(max_length=max_len)

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = min(4, max(1, (ort.get_device() == "CPU") and 4 or 2))
                opts.inter_op_num_threads = 1
                opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

                self._session = ort.InferenceSession(
                    str(onnx_path),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                logging.info(f"[Router L0:Jev] Loaded {onnx_path.name} on CPU (0MB VRAM)")
                return True
            except Exception as exc:
                logging.warning(f"[Router L0:Jev] Failed to load ONNX reflex engine: {exc}")
                self._load_failed = True
                return False

    def predict(self, text: str) -> Optional[JevDecision]:
        if not text or not text.strip():
            return None
        if not self._ensure_loaded():
            return None

        t0 = time.perf_counter()
        enc = self._tokenizer.encode(text.strip())
        input_ids = np.array([enc.ids], dtype=np.int64)
        attention_mask = np.array([enc.attention_mask], dtype=np.int64)

        outputs = self._session.run(
            None,
            {"input_ids": input_ids, "attention_mask": attention_mask},
        )
        intent_logits, tg_logits, safety_logits, eot_logits = [o[0] for o in outputs]

        temps = self._meta.get("temperatures") or {}
        intent_probs = _softmax(intent_logits / float(temps.get("intent", 1.0)))
        tg_probs = _softmax(tg_logits / float(temps.get("tool_group", 1.0)))
        safety_probs = _softmax(safety_logits / float(temps.get("safety", 1.0)))
        eot_probs = _softmax(eot_logits / float(temps.get("voice_eot", 1.0)))

        i_idx = int(np.argmax(intent_probs))
        tg_idx = int(np.argmax(tg_probs))
        eot_idx = int(np.argmax(eot_probs))

        p_unsafe = float(safety_probs[1])
        latency_ms = (time.perf_counter() - t0) * 1000.0

        return JevDecision(
            intent=self._meta["intent_labels"][i_idx],
            intent_conf=float(intent_probs[i_idx]),
            tool_group=self._meta["tool_group_labels"][tg_idx],
            tool_group_conf=float(tg_probs[tg_idx]),
            is_safe=(p_unsafe < 0.5),
            p_unsafe=p_unsafe,
            voice_eot=self._meta["voice_eot_labels"][eot_idx],
            voice_eot_conf=float(eot_probs[eot_idx]),
            latency_ms=latency_ms,
        )


_GLOBAL_ENGINE: Optional[JevReflexEngine] = None


def get_jev_engine() -> JevReflexEngine:
    global _GLOBAL_ENGINE
    if _GLOBAL_ENGINE is None:
        _GLOBAL_ENGINE = JevReflexEngine()
    return _GLOBAL_ENGINE
