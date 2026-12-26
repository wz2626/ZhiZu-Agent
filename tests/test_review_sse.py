"""Offline SSE review streaming, protocol and resource-lifecycle checks."""

import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk
from langchain_openai import ChatOpenAI

from backend.app.api.review import _accepts_sse, get_review_service
from backend.app.core.config import get_settings
from backend.app.main import app
from backend.app.services.model_gateway import CloudTransport, cloud_response_budget
from backend.app.services.review import ContractReviewService
from backend.app.services.review_stream import REVIEW_STREAM_MAX_BYTES, ReviewChatOpenAI
from backend.app.services.vector_store import LawVectorStoreService, load_authoritative_laws

CONTRACT = "租客按时支付租金。租客未经房东同意擅自转租房屋。"
CLAUSE = "租客未经房东同意擅自转租房屋。"
FINDING = json.dumps([{
    "clause_id": "C-01", "original_clause": CLAUSE, "risk_level": "HIGH",
    "explanation": "未经同意转租存在解除风险。", "evidence_ids": ["LAW-716"],
    "negotiation_tip": "请取得明确的转租授权。",
}], ensure_ascii=False)


@pytest.fixture(autouse=True)
def offline_environment(monkeypatch, tmp_path):
    for name, value in {
        "CHAT_API_KEY": "sk-synthetic-sse", "CHAT_MODEL": "offline-chat",
        "CHAT_BASE_URL": "https://chat.example.invalid/v1", "CHAT_TIMEOUT_SECONDS": "20",
        "EMBEDDING_API_KEY": "", "EMBEDDING_MODEL": "offline-embedding",
        "EMBEDDING_BASE_URL": "https://embedding.example.invalid/v1",
        "CHROMA_PATH": str(tmp_path / "missing"),
    }.items():
        monkeypatch.setenv(name, value)


class FakeStore:
    def __init__(self):
        law = next(law for law in load_authoritative_laws() if law.law_id == "LAW-716")
        self.evidence = [LawVectorStoreService._evidence(law, 0.6)]

    def get_status(self):
        return SimpleNamespace(is_ready=True)

    def search_evidence(self, query, top_k=4):
        return self.evidence


class FakeLLM:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.stream_calls = 0
        self.invoke_calls = 0
        self.closed = 0

    def invoke(self, messages):
        self.invoke_calls += 1
        response = self.responses.pop(0)
        return SimpleNamespace(content="".join(response["parts"]))

    def stream(self, messages):
        self.stream_calls += 1
        response = self.responses.pop(0)
        try:
            if isinstance(response, Exception):
                raise response
            for part in response["parts"]:
                if response.get("reasoning"):
                    callback = getattr(self, "_review_reasoning_started", None)
                    if callback:
                        callback()
                yield AIMessageChunk(content=part)
            finishes = response.get("finish_sequence", [response.get("finish", "stop")])
            for finish in finishes:
                if finish is not None:
                    yield AIMessageChunk(content="", response_metadata={"finish_reason": finish})
            for chunk in response.get("after_stop", []):
                yield chunk
        finally:
            self.closed += 1


def model_response(content=FINDING, *, reasoning=False, finish="stop"):
    midpoint = max(1, len(content) // 2)
    return {"parts": [content[:midpoint], content[midpoint:]],
            "reasoning": reasoning, "finish": finish}


def service_for(*responses):
    return ContractReviewService(llm=FakeLLM(*responses), vector_store=FakeStore())


def use_service(service):
    previous = app.dependency_overrides.get(get_review_service)
    app.dependency_overrides[get_review_service] = lambda: service
    return previous


def restore_service(previous):
    if previous is None:
        app.dependency_overrides.pop(get_review_service, None)
    else:
        app.dependency_overrides[get_review_service] = previous


def events(response):
    result = []
    for frame in response.text.split("\n\n"):
        if not frame.strip() or frame.startswith(":"):
            continue
        fields = dict(line.split(":", 1) for line in frame.splitlines() if ":" in line)
        result.append((fields["event"].strip(), json.loads(fields["data"])))
    return result


def post_sse(client):
    return client.post(
        "/api/review/analyze-detailed",
        headers={"X-Interaction-Version": "4", "Accept": "text/event-stream"},
        json={"contract_text": CONTRACT, "top_k": 4},
    )


def test_reasoning_adapter_never_copies_hidden_text_into_message():
    llm = ReviewChatOpenAI(model="deepseek-flash", api_key="sk-synthetic-offline")
    called = []
    llm._review_reasoning_started = lambda: called.append(True)
    raw = {
        "id": "chunk", "model": "deepseek-flash", "usage": None,
        "choices": [{"index": 0, "finish_reason": None, "delta": {
            "role": "assistant", "content": "",
            "reasoning_content": "HIDDEN_REASONING_13800138000",
        }}],
    }
    generation = llm._convert_chunk_to_generation_chunk(raw, AIMessageChunk, {})
    assert called == [True]
    assert generation.message.content == ""
    assert "reasoning_content" not in generation.message.additional_kwargs
    assert "HIDDEN_REASONING" not in json.dumps(generation.message.model_dump())


def test_parent_converter_receives_sanitized_delta_without_mutating_raw_chunk():
    llm = ReviewChatOpenAI(model="deepseek-flash", api_key="sk-synthetic-offline")
    raw = {"choices": [{"delta": {"content": "[]", "reasoning_content": "HIDDEN"}}]}
    with patch.object(ChatOpenAI, "_convert_chunk_to_generation_chunk", return_value=None) as convert:
        llm._convert_chunk_to_generation_chunk(raw, AIMessageChunk, {})
    sanitized = convert.call_args.args[0]
    assert "reasoning_content" not in sanitized["choices"][0]["delta"]
    assert sanitized["choices"][0]["delta"]["content"] == "[]"
    assert raw["choices"][0]["delta"]["reasoning_content"] == "HIDDEN"


def test_successful_sse_has_real_stages_authoritative_candidates_and_final_review():
    service = service_for(model_response(reasoning=True))
    previous = use_service(service)
    try:
        with TestClient(app) as client:
            response = post_sse(client)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-store"
        assert "Accept" in response.headers["vary"].split(", ")
        emitted = events(response)
        assert [name for name, _ in emitted] == [
            "input_checked", "configuration_completed", "retrieval_completed",
            "generation_started", "reasoning_started", "content_started",
            "critic_started", "done",
        ]
        candidates = emitted[2][1]
        assert candidates["count"] == 1
        law = candidates["candidates"][0]
        canonical = next(item for item in load_authoritative_laws() if item.law_id == "LAW-716")
        assert law == {
            "evidence_id": "LAW-716", "article_no": canonical.article_no,
            "law_name": canonical.law_name, "content": canonical.content,
            "source_url": str(canonical.source_url),
            "verified_date": canonical.verified_date.isoformat(),
        }
        final = emitted[-1][1]["review"]
        assert final["status"] == "success" and final["review_context_id"]
        assert final["results"][0]["original_clause"] == CLAUSE
        assert "HIDDEN" not in response.text and "reasoning_content" not in response.text
        assert service.llm.closed == 1
    finally:
        restore_service(previous)


def test_retry_event_follows_real_next_drafting_and_preserves_critic():
    service = service_for(model_response("broken", reasoning=True), model_response(reasoning=True))
    previous = use_service(service)
    try:
        with TestClient(app) as client:
            emitted = events(post_sse(client))
        names = [name for name, _ in emitted]
        assert names == [
            "input_checked", "configuration_completed", "retrieval_completed",
            "generation_started", "reasoning_started", "content_started", "critic_started",
            "retry_started", "generation_started", "reasoning_started", "content_started",
            "critic_started", "done",
        ]
        assert emitted[7][1] == {"attempt": 2}
        assert emitted[-1][1]["review"]["retry_count"] == 1
    finally:
        restore_service(previous)


@pytest.mark.parametrize("finish", [None, "length", "content_filter"])
def test_incomplete_or_unsuccessful_upstream_never_publishes_success(finish):
    service = service_for(model_response(finish=finish))
    previous = use_service(service)
    try:
        with TestClient(app) as client:
            emitted = events(post_sse(client))
        assert emitted[-1][0] == "needs_review"
        assert emitted[-1][1]["review"]["failure_code"] == "CHAT_CALL_FAILED"
        assert all(name != "critic_started" for name, _ in emitted)
    finally:
        restore_service(previous)


@pytest.mark.parametrize("finishes", [["length", "stop"], ["stop", "stop"], ["stop", "length"]])
def test_duplicate_or_conflicting_finish_reasons_fail_closed(finishes):
    scenario = model_response()
    scenario["finish_sequence"] = finishes
    service = service_for(scenario)
    previous = use_service(service)
    try:
        with TestClient(app) as client:
            emitted = events(post_sse(client))
        assert emitted[-1][0] == "needs_review"
        assert emitted[-1][1]["review"]["failure_code"] == "CHAT_CALL_FAILED"
        assert all(name != "done" for name, _ in emitted)
    finally:
        restore_service(previous)


def test_content_after_stop_is_rejected_but_usage_only_chunk_is_allowed():
    invalid = model_response()
    invalid["after_stop"] = [AIMessageChunk(content=FINDING)]
    service = service_for(invalid)
    previous = use_service(service)
    try:
        with TestClient(app) as client:
            emitted = events(post_sse(client))
        assert emitted[-1][0] == "needs_review"
    finally:
        restore_service(previous)

    valid = model_response()
    valid["after_stop"] = [AIMessageChunk(content="", usage_metadata={
        "input_tokens": 1, "output_tokens": 1, "total_tokens": 2,
    })]
    service = service_for(valid)
    previous = use_service(service)
    try:
        with TestClient(app) as client:
            emitted = events(post_sse(client))
        assert emitted[-1][0] == "done"
    finally:
        restore_service(previous)


def test_content_character_budget_is_enforced_during_collection():
    service = service_for(model_response("x" * 32001))
    previous = use_service(service)
    try:
        with TestClient(app) as client:
            emitted = events(post_sse(client))
        assert emitted[-1][0] == "needs_review"
        assert emitted[-1][1]["review"]["failure_code"] == "CHAT_CALL_FAILED"
    finally:
        restore_service(previous)


def test_default_json_path_does_not_use_streaming():
    service = service_for(model_response(reasoning=True))
    previous = use_service(service)
    try:
        with TestClient(app) as client:
            result = client.post("/api/review/analyze-detailed", json={
                "contract_text": CONTRACT, "top_k": 4,
            })
        assert result.status_code == 200 and result.json()["status"] == "success"
        assert service.llm.invoke_calls == 1 and service.llm.stream_calls == 0
        schema = client.get("/openapi.json").json()
        content = schema["paths"]["/api/review/analyze-detailed"]["post"]["responses"]["200"]["content"]
        assert content["application/json"]["schema"]["$ref"].endswith("ReviewDetailedResponse")
        assert "text/event-stream" in content
    finally:
        restore_service(previous)


def test_input_guard_has_no_fabricated_progress():
    service = service_for(model_response())
    previous = use_service(service)
    try:
        with TestClient(app) as client:
            result = client.post(
                "/api/review/analyze-detailed",
                headers={"Accept": "text/event-stream"},
                json={"contract_text": "二手车买卖合同，卖方交付车辆并收款。", "top_k": 4},
            )
        emitted = events(result)
        assert [name for name, _ in emitted] == ["needs_review"]
        assert emitted[0][1]["review"]["failure_code"] == "OUT_OF_SCOPE"
    finally:
        restore_service(previous)


@pytest.mark.parametrize("accept,expected", [
    (None, False), ("*/*", False), ("application/json", False),
    ("text/event-stream", True), ("text/event-stream;q=0", False),
    ("application/json, text/event-stream;q=0.8", False),
    ("application/json;q=0.5, text/event-stream", True),
])
def test_accept_negotiation(accept, expected):
    assert _accepts_sse(accept) is expected


@pytest.mark.parametrize("size", [4 * 1024 * 1024 + 1, 8 * 1024 * 1024])
def test_stream_budget_is_independent_from_sync_budget(size):
    assert REVIEW_STREAM_MAX_BYTES == 8 * 1024 * 1024
    body = b"x" * size
    transport = CloudTransport(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, stream=httpx.ByteStream(body)),
    ))
    request = httpx.Request("POST", "https://chat.example.invalid/v1/chat/completions")
    with cloud_response_budget(REVIEW_STREAM_MAX_BYTES):
        assert transport.handle_request(request).read() == body

    body = b"x" * (256 * 1024)
    assert transport.handle_request(request).read() == body
    body += b"x"
    with pytest.raises(ValueError, match="byte budget"):
        transport.handle_request(request).read()


def test_real_uvicorn_delivers_progress_before_model_finishes():
    release = threading.Event()
    started = threading.Event()
    finished = threading.Event()

    class HoldingLLM(FakeLLM):
        def stream(self, messages):
            started.set()
            assert release.wait(5)
            yield AIMessageChunk(content=FINDING)
            yield AIMessageChunk(content="", response_metadata={"finish_reason": "stop"})
            finished.set()

    service = ContractReviewService(llm=HoldingLLM(), vector_store=FakeStore())
    previous = use_service(service)
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        port = server.servers[0].sockets[0].getsockname()[1]
        seen = []
        with httpx.Client(timeout=5) as client:
            with client.stream(
                "POST", f"http://127.0.0.1:{port}/api/review/analyze-detailed",
                headers={"Accept": "text/event-stream", "X-Interaction-Version": "4"},
                json={"contract_text": CONTRACT, "top_k": 4},
            ) as response:
                for line in response.iter_lines():
                    if line.startswith("event:"):
                        event = line.split(":", 1)[1].strip()
                        seen.append(event)
                        if event == "generation_started":
                            assert started.wait(1) and not finished.is_set()
                            release.set()
                        if event == "done":
                            break
        assert seen[:4] == [
            "input_checked", "configuration_completed", "retrieval_completed", "generation_started",
        ]
        assert "done" in seen and finished.is_set()
    finally:
        release.set()
        server.should_exit = True
        thread.join(5)
        restore_service(previous)


def test_disconnect_keeps_accepted_work_until_actual_cleanup():
    release = threading.Event()
    finished = threading.Event()
    closed = []

    class HoldingLLM(FakeLLM):
        def stream(self, messages):
            assert release.wait(5)
            yield AIMessageChunk(content=FINDING)
            yield AIMessageChunk(content="", response_metadata={"finish_reason": "stop"})
            finished.set()

    service = ContractReviewService(llm=HoldingLLM(), vector_store=FakeStore())
    original_close = service.close

    def close():
        closed.append(True)
        original_close()

    service.close = close
    previous = use_service(service)
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        port = server.servers[0].sockets[0].getsockname()[1]
        with httpx.Client(timeout=5) as client:
            with client.stream(
                "POST", f"http://127.0.0.1:{port}/api/review/analyze-detailed",
                headers={"Accept": "text/event-stream", "X-Interaction-Version": "4"},
                json={"contract_text": CONTRACT, "top_k": 4},
            ) as response:
                for line in response.iter_lines():
                    if line == "event: input_checked":
                        break
        time.sleep(0.15)
        assert not finished.is_set() and closed == []
        release.set()
        deadline = time.monotonic() + 5
        while not closed and time.monotonic() < deadline:
            time.sleep(0.01)
        assert finished.is_set() and closed == [True]
    finally:
        release.set()
        server.should_exit = True
        thread.join(5)
        restore_service(previous)


def test_mocked_deepseek_wire_parameters_and_reasoning_privacy(monkeypatch, caplog):
    from langchain_core.messages import HumanMessage, SystemMessage
    from backend.app.core.config import Settings
    from backend.app.services.model_gateway import execution_deadline
    from backend.app.services.review_stream import invoke_model_stream

    captured = {}

    def handle(request):
        captured.update(json.loads(request.content))
        frames = []
        for delta in (
            {"role": "assistant", "content": "", "reasoning_content": "HIDDEN_SECRET" + "x" * 300000},
            {"content": "["}, {"content": "]"},
        ):
            frames.append("data: " + json.dumps({
                "id": "chunk", "model": "deepseek-flash", "created": 0,
                "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
            }) + "\n\n")
        frames.append("data: " + json.dumps({
            "id": "chunk", "model": "deepseek-flash", "created": 0,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }) + "\n\n")
        frames.append("data: [DONE]\n\n")
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                              stream=httpx.ByteStream("".join(frames).encode()))

    # Exercise the real response budget wrapper around the offline transport.
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(handle))
    settings = Settings(
        chat_base_url="https://api.deepseek.com", chat_model="deepseek-flash",
        chat_api_key="sk-synthetic-sse", embedding_base_url="https://unused.invalid",
        embedding_model="unused", embedding_api_key="", chroma_path=".runtime/unused",
    )
    with execution_deadline(240):
        service = ContractReviewService(settings=settings, defer_chat_init=True)
        service._initialize_chat_if_needed(stream_model=True)
        emitted = []
        try:
            messages = [
                SystemMessage(content="固定系统消息"),
                HumanMessage(content=json.dumps({"合同文本": "租赁合同", "法律依据": []})),
            ]
            content = invoke_model_stream(
                service.llm, messages, attempt=1,
                progress=lambda event, data: emitted.append((event, data)),
            )
        finally:
            service.close()
    assert content == "[]"
    assert emitted == [
        ("generation_started", {"attempt": 1}),
        ("reasoning_started", {"attempt": 1}),
        ("content_started", {"attempt": 1}),
    ]
    assert captured["stream"] is True
    assert captured["max_completion_tokens"] == 4096
    assert captured["thinking"] == {"type": "enabled"}
    assert captured["reasoning_effort"] == "high"
    assert "stream_options" not in captured and "max_tokens" not in captured
    assert "HIDDEN_SECRET" not in json.dumps(emitted)
    log = caplog.text
    assert "result=complete" in log and "limit_bytes=8388608" in log
    assert "wire_chunks=1" in log and "last_wire_ms=None" not in log
    assert "first_reasoning_ms=None" not in log and "first_content_ms=None" not in log
    assert "content_chars=2 finish=stop" in log
    assert all(value not in log for value in ("HIDDEN_SECRET", "sk-synthetic-sse", "租赁合同"))


def test_review_stream_diagnostics_budget_and_isolation(caplog):
    from backend.app.services.review_stream import invoke_model_stream

    messages = [SimpleNamespace(content="system"), SimpleNamespace(
        content=json.dumps({"合同文本": "private-contract", "法律依据": []}))]

    class OverBudgetStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"x" * (8 * 1024 * 1024)
            yield b"x"

    transport = CloudTransport(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, stream=OverBudgetStream())))

    def stream(_messages):
        yield AIMessageChunk(content="private-output")
        transport.handle_request(httpx.Request("POST", "https://unused.invalid")).read()

    llm = SimpleNamespace(stream=stream)
    with pytest.raises(ValueError, match="byte budget"):
        invoke_model_stream(llm, messages, attempt=1, progress=lambda *_: None)
    assert "result=byte_budget source=model_gateway:" in caplog.text
    assert "wire_bytes=8388609 limit_bytes=8388608 wire_chunks=2" in caplog.text
    assert "sdk_chunks=1" in caplog.text and "content_chars=14" in caplog.text
    assert "private-" not in caplog.text

    caplog.clear()
    llm.stream = lambda _: iter([AIMessageChunk(
        content="", response_metadata={"finish_reason": "private-finish"})])
    with pytest.raises(ValueError, match="did not complete"):
        invoke_model_stream(llm, messages, attempt=2, progress=lambda *_: None)
    assert "attempt=2 result=stream_validation" in caplog.text
    assert "wire_bytes=0 limit_bytes=None wire_chunks=0" in caplog.text
    assert "first_content_ms=None content_chars=0 finish=other" in caplog.text
    assert "private-" not in caplog.text

    def interrupted(_messages):
        raise ValueError("private-exception")

    llm.stream = interrupted
    with pytest.raises(ValueError, match="private-exception"):
        invoke_model_stream(llm, messages, attempt=3, progress=lambda *_: None)
    assert "attempt=3 result=other source=other:" in caplog.text
    assert "private-" not in caplog.text
