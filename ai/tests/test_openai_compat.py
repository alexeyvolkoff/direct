"""Unit and mock-HTTP integration tests for Direct's Strata / OpenAI-compatible LLM adapter."""

from __future__ import annotations

import asyncio
import http.server
import json
import threading
from typing import Any

import pytest

import openai_compat


class _MockStrataHandler(http.server.BaseHTTPRequestHandler):
    """Configurable mock Strata / OpenAI-compatible HTTP server."""

    server: "_MockStrataServer"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:
        self.server.recorded_requests.append({
            "method": "GET",
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
        })
        if self.path == "/health":
            body = json.dumps({
                "status": "ok",
                "service": "strata",
                "loaded": self.server.health_loaded,
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/v1/models":
            body = json.dumps({
                "object": "list",
                "data": [{"id": m, "object": "model"} for m in self.server.models],
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        self.server.recorded_requests.append({
            "method": "POST",
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "payload": payload,
        })

        if self.path.startswith("/unload"):
            body = json.dumps({"status": self.server.unload_status}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.server.reject_reasoning_effort and "reasoning_effort" in payload:
            err = json.dumps({
                "error": {"message": "Unknown field: reasoning_effort", "type": "invalid_request_error"}
            }).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err)))
            self.end_headers()
            self.wfile.write(err)
            return

        if payload.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for chunk in self.server.stream_chunks:
                line = f"data: {json.dumps(chunk)}\n\n".encode("utf-8")
                self.wfile.write(line)
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        resp_body = json.dumps(self.server.blocking_response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)


class _MockStrataServer(http.server.ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _MockStrataHandler)
        self.models: list[str] = ["Qwen4-35B-A3B-Strata-Compact"]
        self.reject_reasoning_effort: bool = False
        self.health_loaded: bool = True
        self.unload_status: str = "unloaded"
        self.recorded_requests: list[dict[str, Any]] = []
        self.stream_chunks: list[dict[str, Any]] = [
            {"choices": [{"delta": {"reasoning_content": "Let me check..."}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": "Hello "}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": "from Strata!"}, "finish_reason": None}]},
            {
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "id": "call_abc1",
                            "type": "function",
                            "function": {"name": "search_", "arguments": '{"query": '},
                        }]
                    },
                    "finish_reason": None,
                }]
            },
            {
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "function": {"name": "memory", "arguments": '"strata"}'},
                        }]
                    },
                    "finish_reason": "tool_calls",
                }],
                "usage": {"completion_tokens": 17},
            },
        ]
        self.blocking_response: dict[str, Any] = {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "reasoning_content": "step 1",
                    "content": "Blocking Strata reply",
                    "tool_calls": [{
                        "id": "call_b1",
                        "type": "function",
                        "function": {"name": "list_files", "arguments": '{"path": "/docs"}'},
                    }],
                },
                "finish_reason": "stop",
            }],
            "usage": {"completion_tokens": 9},
        }


@pytest.fixture()
def mock_strata():
    openai_compat._MODELS_CACHE.clear()
    srv = _MockStrataServer()
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    host, port = srv.server_address
    srv.base_url = f"http://{host}:{port}"  # type: ignore[attr-defined]
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        openai_compat._MODELS_CACHE.clear()


def test_parse_model_backend_prefix():
    assert openai_compat.parse_model_backend_prefix("strata") == ("strata", "strata")
    assert openai_compat.parse_model_backend_prefix("strata:qwen4") == ("strata", "qwen4")
    assert openai_compat.parse_model_backend_prefix("openai:gpt-4o-mini") == ("openai", "gpt-4o-mini")
    assert openai_compat.parse_model_backend_prefix("ollama:gemma4:latest") == ("ollama", "gemma4:latest")
    assert openai_compat.parse_model_backend_prefix("gemma4:latest") == (None, "gemma4:latest")


def test_get_backend_config_normalization():
    cfg = openai_compat.get_backend_config({
        "LLM_BACKEND": "STRATA",
        "STRATA_URL": "http://127.0.0.1:8080/v1/chat/completions",
        "STRATA_API_KEY": "sk-test-123",
        "OLLAMA_URL": "http://127.0.0.1:11434/",
    })
    assert cfg["backend"] == "strata"
    assert cfg["base_url"] == "http://127.0.0.1:8080"
    assert cfg["api_key"] == "sk-test-123"
    assert cfg["ollama_url"] == "http://127.0.0.1:11434"


def test_ollama_to_openai_payload_conversion():
    ollama_payload = {
        "model": "gemma4:latest",
        "stream": True,
        "think": False,
        "options": {"temperature": 0.4, "top_p": 0.9, "num_predict": 512, "stop": ["</s>"]},
        "messages": [
            {"role": "system", "content": "<|nothink|>\nYou are June."},
            {"role": "user", "content": "Describe this image", "images": ["iVBORw0KGgoAAAANSUhEUg=="]},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "search_memory", "arguments": {"query": "invoice"}}}
                ],
            },
            {"role": "tool", "name": "search_memory", "content": {"hits": 2}},
        ],
        "tools": [{"type": "function", "function": {"name": "search_memory", "parameters": {}}}],
    }

    oai = openai_compat.ollama_to_openai_payload(ollama_payload, resolved_model="Qwen4-35B-A3B")
    assert oai["model"] == "Qwen4-35B-A3B"
    assert oai["stream"] is True
    assert oai["reasoning_effort"] == "none"
    assert oai["temperature"] == 0.4
    assert oai["top_p"] == 0.9
    assert oai["max_tokens"] == 512
    assert oai["stop"] == ["</s>"]
    assert len(oai["tools"]) == 1

    # System prompt stripped of Gemma4 control token
    assert oai["messages"][0] == {"role": "system", "content": "You are June."}

    # User vision message converted to OpenAI multimodal array with PNG MIME guess
    user_parts = oai["messages"][1]["content"]
    assert isinstance(user_parts, list)
    assert user_parts[0] == {"type": "text", "text": "Describe this image"}
    assert user_parts[1]["type"] == "image_url"
    assert user_parts[1]["image_url"]["url"].startswith("data:image/png;base64,iVBORw0KGgo")

    # Assistant tool_calls arguments serialized to JSON string
    asst_tc = oai["messages"][2]["tool_calls"][0]
    assert asst_tc["type"] == "function"
    assert asst_tc["function"]["name"] == "search_memory"
    assert json.loads(asst_tc["function"]["arguments"]) == {"query": "invoice"}

    # Tool result content serialized to JSON string with tool_call_id
    tool_msg = oai["messages"][3]
    assert tool_msg["role"] == "tool"
    assert tool_msg["tool_call_id"]
    assert json.loads(tool_msg["content"]) == {"hits": 2}


def test_resolve_backend_modes_and_prefixes(mock_strata):
    base_url = mock_strata.base_url
    settings_strata = {"LLM_BACKEND": "strata", "STRATA_URL": base_url, "OLLAMA_URL": "http://127.0.0.1:11434"}
    settings_auto = {"LLM_BACKEND": "auto", "STRATA_URL": base_url, "OLLAMA_URL": "http://127.0.0.1:11434"}
    settings_ollama = {"LLM_BACKEND": "ollama", "STRATA_URL": base_url, "OLLAMA_URL": "http://127.0.0.1:11434"}

    # Pure Strata mode resolves fuzzy or generic names to active Strata model
    b, u, _, m = asyncio.run(openai_compat.resolve_effective_backend_async("qwen4", settings_strata))
    assert (b, u, m) == ("openai", base_url, "Qwen4-35B-A3B-Strata-Compact")

    # Explicit ollama: prefix overrides LLM_BACKEND=strata
    b, u, _, m = asyncio.run(openai_compat.resolve_effective_backend_async("ollama:gemma4:latest", settings_strata))
    assert (b, u, m) == ("ollama", "http://127.0.0.1:11434", "gemma4:latest")

    # Explicit strata: prefix overrides LLM_BACKEND=ollama
    b, u, _, m = asyncio.run(openai_compat.resolve_effective_backend_async("strata", settings_ollama))
    assert (b, u, m) == ("openai", base_url, "Qwen4-35B-A3B-Strata-Compact")

    # Auto mode selects Strata when reachable
    b, u, _, m = openai_compat.resolve_effective_backend_sync("default", settings_auto)
    assert (b, u, m) == ("openai", base_url, "Qwen4-35B-A3B-Strata-Compact")

    # Auto mode falls back to Ollama when Strata URL is unreachable
    settings_dead = {"LLM_BACKEND": "auto", "STRATA_URL": "http://127.0.0.1:1", "OLLAMA_URL": "http://127.0.0.1:11434"}
    b, u, _, m = asyncio.run(openai_compat.resolve_effective_backend_async("gemma4:latest", settings_dead))
    assert (b, u, m) == ("ollama", "http://127.0.0.1:11434", "gemma4:latest")


def test_openai_chat_stream_thinking_content_and_tool_calls(mock_strata):
    async def _collect():
        chunks = []
        async for ch in openai_compat.openai_chat_stream(
            mock_strata.base_url,
            {"messages": [{"role": "user", "content": "hi"}], "think": True},
            resolved_model="Qwen4-35B-A3B-Strata-Compact",
            api_key="sk-strata-secret",
        ):
            chunks.append(ch)
        return chunks

    chunks = asyncio.run(_collect())
    thinking = "".join(c.get("message", {}).get("thinking", "") for c in chunks)
    content = "".join(c.get("message", {}).get("content", "") for c in chunks)
    tcs = [tc for c in chunks for tc in (c.get("message", {}).get("tool_calls") or [])]

    assert thinking == "Let me check..."
    assert content == "Hello from Strata!"
    assert len(tcs) == 1
    assert tcs[0]["id"] == "call_abc1"
    assert tcs[0]["function"]["name"] == "search_memory"
    assert tcs[0]["function"]["arguments"] == {"query": "strata"}
    assert chunks[-1]["done"] is True
    assert chunks[-1]["eval_count"] == 17

    post_req = [r for r in mock_strata.recorded_requests if r["method"] == "POST"][0]
    assert post_req["authorization"] == "Bearer sk-strata-secret"
    assert post_req["payload"]["reasoning_effort"] == "medium"


def test_reasoning_effort_400_fallback_stream_and_blocking(mock_strata):
    mock_strata.reject_reasoning_effort = True

    async def _run_stream():
        return [
            ch async for ch in openai_compat.openai_chat_stream(
                mock_strata.base_url,
                {"messages": [{"role": "user", "content": "hi"}], "think": False},
                resolved_model="Qwen4-35B-A3B-Strata-Compact",
            )
        ]

    stream_chunks = asyncio.run(_run_stream())
    assert "".join(c.get("message", {}).get("content", "") for c in stream_chunks) == "Hello from Strata!"

    blocking = asyncio.run(
        openai_compat.openai_chat_request(
            mock_strata.base_url,
            {"messages": [{"role": "user", "content": "hi"}], "think": False},
            resolved_model="Qwen4-35B-A3B-Strata-Compact",
        )
    )
    assert blocking is not None
    assert blocking["message"]["content"] == "Blocking Strata reply"
    assert blocking["message"]["thinking"] == "step 1"
    assert blocking["message"]["tool_calls"][0]["function"]["name"] == "list_files"
    assert blocking["message"]["tool_calls"][0]["function"]["arguments"] == {"path": "/docs"}
    assert blocking["eval_count"] == 9


def test_openai_chat_stream_sync_for_voice_calls(mock_strata):
    mock_strata.reject_reasoning_effort = True
    tokens = list(
        openai_compat.openai_chat_stream_sync(
            mock_strata.base_url,
            model="Qwen4-35B-A3B-Strata-Compact",
            messages=[{"role": "system", "content": "<|nothink|> Be brief."}, {"role": "user", "content": "Hey"}],
            think=False,
        )
    )
    assert "".join(tokens) == "Hello from Strata!"
    posts = [r for r in mock_strata.recorded_requests if r["method"] == "POST"]
    assert len(posts) == 2
    assert "reasoning_effort" in posts[0]["payload"]
    assert "reasoning_effort" not in posts[1]["payload"]
    assert posts[1]["payload"]["messages"][0]["content"] == "Be brief."


def test_core_service_routes_to_mock_strata(mock_strata, monkeypatch):
    import core_service

    patched_settings = dict(core_service.SETTINGS)
    patched_settings["LLM_BACKEND"] = "strata"
    patched_settings["STRATA_URL"] = mock_strata.base_url
    patched_settings["STRATA_API_KEY"] = "sk-core-test"
    monkeypatch.setattr(core_service, "SETTINGS", patched_settings)
    monkeypatch.setattr(core_service, "LLM_BACKEND", "strata")
    monkeypatch.setattr(core_service, "STRATA_URL", mock_strata.base_url)

    status = asyncio.run(core_service.get_llm_backend_status())
    assert status["configured_backend"] == "strata"
    assert status["active_backend"] == "strata"
    assert status["strata_available"] is True
    assert status["strata_models"] == ["Qwen4-35B-A3B-Strata-Compact"]
    # Unloadable PolyStrata (/health exposes `loaded` bool) keeps Studio enabled via VRAM handoff
    assert status["media_generation_disabled"] is False

    # Auto mode also keeps media generation enabled when PolyStrata supports dynamic unload
    patched_auto = dict(patched_settings, LLM_BACKEND="auto")
    monkeypatch.setattr(core_service, "SETTINGS", patched_auto)
    disabled, _ = asyncio.run(core_service.is_strata_media_disabled_async())
    assert disabled is False

    patched_ollama = dict(patched_settings, LLM_BACKEND="ollama")
    monkeypatch.setattr(core_service, "SETTINGS", patched_ollama)
    disabled_ollama, _ = asyncio.run(core_service.is_strata_media_disabled_async())
    assert disabled_ollama is False

    monkeypatch.setattr(core_service, "SETTINGS", patched_settings)

    async def _run_stream():
        return [
            ch async for ch in core_service.llm_request_stream(
                {"model": "strata", "messages": [{"role": "user", "content": "ping"}]},
            )
        ]

    chunks = asyncio.run(_run_stream())
    assert "".join(c.get("message", {}).get("content", "") for c in chunks) == "Hello from Strata!"

    blocking = asyncio.run(
        core_service.llm_request(
            {"model": "strata:qwen4", "messages": [{"role": "user", "content": "ping"}]},
        )
    )
    assert blocking is not None
    assert blocking["message"]["content"] == "Blocking Strata reply"


def test_unload_strata_calls_unload_even_when_health_reports_loading_false(mock_strata):
    # Case 1: PolyStrata is mid-load (/health returns loaded=False), /unload?wait=30 waits & unloads
    mock_strata.health_loaded = False
    mock_strata.unload_status = "unloaded"
    assert asyncio.run(openai_compat.unload_strata_async(mock_strata.base_url, wait_s=30)) is True
    unload_reqs = [r for r in mock_strata.recorded_requests if r["method"] == "POST" and r["path"].startswith("/unload")]
    assert len(unload_reqs) == 1
    assert unload_reqs[0]["path"] == "/unload?wait=30"

    # Case 2: PolyStrata is genuinely idle & unloaded (/unload returns status="not loaded") -> False
    mock_strata.health_loaded = False
    mock_strata.unload_status = "not loaded"
    assert asyncio.run(openai_compat.unload_strata_async(mock_strata.base_url, wait_s=15)) is False
    unload_reqs = [r for r in mock_strata.recorded_requests if r["method"] == "POST" and r["path"].startswith("/unload")]
    assert len(unload_reqs) == 2
    assert unload_reqs[1]["path"] == "/unload?wait=15"


def test_gemma4_sampling_clamps_penalties_instead_of_dropping():
    oai = openai_compat.ollama_to_openai_payload(
        {
            "messages": [{"role": "user", "content": "refactor this python script"}],
            "stream": True,
            "think": False,
            "options": {
                "temperature": 0.85,
                "top_p": 0.9,
                "presence_penalty": 0.5,
                "frequency_penalty": 0.6,
                "repeat_penalty": 1.15,
                "repeat_last_n": 64,
            },
        },
        resolved_model="gemma-4-26b-a4b-qat-ud-q4_k_xl",
    )
    assert oai["top_k"] == 64
    assert oai["min_p"] == 0.05
    assert oai["repetition_penalty"] == 1.15
    assert oai["penalty_last_n"] == 128
    # Clamped instead of dropped when config has 0.5 / 0.6
    assert oai["presence_penalty"] == 0.35
    assert oai["frequency_penalty"] == 0.20


def test_router_guard_downgrades_pathless_code_followups_to_chat():
    import core_service

    # Real conversational follow-ups that L1 misrouted to files/read_omd_file
    for msg in (
        "do it all in logical order",
        "ok wheres the code then",
        "output the code",
        "run it",
        "make it faster and cleaner",
    ):
        assert core_service._should_downgrade_pathless_file_tool_to_chat(msg, "files", False) is True

    # Real file/document/storage/Plane requests MUST stay in tools
    for msg, grp, has_path in (
        ("list my files", "files", False),
        ("прочитай файл отчета", "files", False),
        ("read /Private/scrub.py", "files", True),
        ("open scrub.py and fix it", "files", False),
        ("создай инвойс по шаблону", "docs", False),
        ("show open issues", "plane", False),
        ("/mcp list", "files", False),
    ):
        assert core_service._should_downgrade_pathless_file_tool_to_chat(msg, grp, has_path) is False


def test_mcp_surfaces_llm_503_gpu_busy_instead_of_completed_successfully(monkeypatch):
    import core_service

    calls = [0]

    async def _fake_busy_stream(payload):
        calls[0] += 1
        yield {"error": "⏳ GPU is currently busy with an active render — please try again in a few seconds.", "done": True}

    from types import SimpleNamespace

    monkeypatch.setattr(core_service, "llm_request_stream", _fake_busy_stream)
    ctx = SimpleNamespace(user_id="guest_test", omd_key="tok", storage="", settings={"content_mode": "work"}, mcp_keys={})

    async def _run():
        events = []
        async for ev in core_service.check_and_execute_mcp(ctx, "list my files", mode="work"):
            events.append(ev)
        return events

    events = asyncio.run(_run())
    results = [e for e in events if isinstance(e, dict) and e.get("type") == "result"]
    assert len(results) == 1
    assert "GPU is currently busy" in results[0]["content"]
    assert results[0]["content"] != "Completed successfully."
    # Must NOT make a second doomed summary LLM call after 503
    assert calls[0] == 1


def test_director_repetition_loop_detector_and_auto_retry(monkeypatch):
    import core_service
    from types import SimpleNamespace

    gibberish = (
        "Maddie is the very first of all the things that are made from all the materials "
        "used for the purpose of being something that's been made by everything "
        "that's been made by everything that's been made by everything that's been made by everything"
    )
    normal_prompt = (
        "Pixar Disney 3D style semirealistic. Cinematic medium shot in a dimly lit bedroom "
        "with warm golden bokeh fairy lights and soft bedside lamp glow. A blond man in a navy "
        "t-shirt sits on the edge of the bed while Maddie rests her head calmly on his shoulder, "
        "smiling warmly as the camera pushes in smoothly."
    )
    assert core_service._detect_director_repetition_loop(gibberish) is True
    assert core_service._detect_director_repetition_loop(normal_prompt) is False

    seen_payloads = []

    async def _fake_llm(ctx, payload):
        seen_payloads.append(payload)
        if len(seen_payloads) == 1:
            return {"message": {"content": json.dumps({"reply": "OK", "prompt": gibberish})}}
        return {"message": {"content": json.dumps({"reply": "Готово!", "prompt": normal_prompt})}}

    monkeypatch.setattr(core_service, "llm_or_horde_request", _fake_llm)
    ctx = SimpleNamespace(user_id="owner", omd_key="tok", storage="", settings={"content_mode": "fun", "language": "ru"})

    res = asyncio.run(
        core_service.krea_director_rewrite_prompt(
            ctx,
            instruction="сделай плавный крупный план",
            current_prompt="Pixar bedroom scene",
            base_model="video",
        )
    )
    assert len(seen_payloads) == 2
    # First attempt must pass frequency_penalty + repeat_penalty + 6144 ctx
    assert seen_payloads[0]["options"]["num_ctx"] == 6144
    assert seen_payloads[0]["options"]["frequency_penalty"] > 0
    assert seen_payloads[0]["options"]["repeat_penalty"] > 1.0
    # Retry drops temperature & tightens penalties and recovers clean prompt
    assert seen_payloads[1]["options"]["temperature"] < seen_payloads[0]["options"]["temperature"]
    assert "images" not in seen_payloads[1]["messages"][-1]
    assert res["prompt"] == normal_prompt


def test_director_prompt_raises_gpu_busy_error_on_503(monkeypatch):
    import pytest
    import core_service
    from types import SimpleNamespace

    async def _no_spec():
        return ""

    async def _busy_llm(ctx, payload):
        return {
            "error": 'GPU busy (HTTP 503): {"error": {"message": "472 MiB of VRAM free, the model needs 8500 (min_free_vram_mib)"}}',
            "status_code": 503,
            "gpu_busy": True,
            "done": True,
        }

    monkeypatch.setattr(core_service, "_resolve_specialized_director_model", _no_spec)
    monkeypatch.setattr(core_service, "llm_or_horde_request", _busy_llm)
    ctx_ru = SimpleNamespace(user_id="owner", omd_key="tok", storage="", settings={"content_mode": "fun", "language": "ru"})
    ctx_en = SimpleNamespace(user_id="owner", omd_key="tok", storage="", settings={"content_mode": "fun", "language": "en"})

    with pytest.raises(core_service.GpuBusyError) as exc_ru:
        asyncio.run(
            core_service.krea_director_rewrite_prompt(
                ctx_ru,
                instruction="сделай сцену на крыше",
                current_prompt="",
                base_model="realism",
            )
        )
    assert "GPU" in str(exc_ru.value)
    assert "min_free_vram_mib" not in str(exc_ru.value)

    with pytest.raises(core_service.GpuBusyError) as exc_en:
        asyncio.run(
            core_service.krea_director_rewrite_prompt(
                ctx_en,
                instruction="rooftop sunset portrait",
                current_prompt="",
                base_model="realism",
            )
        )
    assert "GPU is currently busy" in str(exc_en.value)


def test_specialized_director_skips_ollama_when_vram_still_low_after_eviction(monkeypatch):
    import core_service

    async def _noop(*args, **kwargs):
        return False

    monkeypatch.setattr(core_service, "OLLAMA_URL", "http://127.0.0.1:11434")
    monkeypatch.setattr(core_service, "_get_free_vram_mb_sync", lambda: 472)
    monkeypatch.setattr(core_service, "unload_strata_models", _noop)
    monkeypatch.setattr(core_service, "_ensure_vram_for_ollama", _noop)

    post_called = [False]

    class _FakeResp:
        status = 200
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def json(self): return {"models": []}

    class _FakeSession:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        def get(self, url, **kw): return _FakeResp()
        def post(self, url, **kw):
            post_called[0] = True
            return _FakeResp()

    monkeypatch.setattr(core_service.aiohttp, "ClientSession", _FakeSession)

    res = asyncio.run(
        core_service._call_specialized_director_ollama(
            model_name="direct-director:latest",
            engine="krea2",
            art_mode="realistic",
            reply_lang="ru",
            context_summary="none",
            current_prompt="",
            instruction="test",
        )
    )
    assert res is None
    assert post_called[0] is False



