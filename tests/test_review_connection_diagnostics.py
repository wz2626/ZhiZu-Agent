from unittest.mock import patch

import pytest

from backend.app.core.config import Settings
from backend.app.services.review import ContractReviewService
from backend.app.services.model_gateway import cloud_error_chain


@pytest.mark.parametrize('host,model,enabled', [
    ('https://api.deepseek.com', 'deepseek-flash', True),
    ('https://api.deepseek.com/v1', 'deepseek-flash', True),
    ('https://other.invalid', 'deepseek-flash', False),
    ('https://api.deepseek.com', 'another-model', False),
])
def test_review_thinking_is_provider_scoped(host, model, enabled):
    settings = Settings(chat_base_url=host, chat_model=model, chat_api_key='sk-test-diagnostic',
                        embedding_base_url='https://unused.invalid', embedding_model='unused',
                        embedding_api_key='', chroma_path='.runtime/unused')
    with patch('backend.app.services.review.ChatOpenAI') as chat:
        service = ContractReviewService(settings=settings)
        try:
            args = chat.call_args.kwargs
            assert args.get('extra_body') == ({'thinking': {'type': 'enabled'}} if enabled else None)
            assert args.get('reasoning_effort') == ('high' if enabled else None)
            assert args['max_retries'] == 0
        finally:
            service.close()


@pytest.mark.parametrize("finish", ["stop", "length"])
def test_offline_wire_budget_and_high_thinking(monkeypatch, finish):
    import httpx
    from scripts.run_eval_20 import HttpObserver, Measurements
    from backend.app.services.model_gateway import execution_deadline
    from openai import APIConnectionError
    from backend.app.services.model_gateway import CloudTransport

    def handle(request):
        import json
        request.extensions["trace"]("http11.send_request_body.complete", {})
        body = json.dumps({"id": "test", "model": "deepseek-flash", "created": 0,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "[]"}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}})
        return httpx.Response(200, stream=httpx.ByteStream(body.encode()))

    monkeypatch.setattr(CloudTransport, "handle_request", httpx.MockTransport(handle).handle_request)
    settings = Settings(chat_base_url="https://api.deepseek.com", chat_model="deepseek-flash",
                        embedding_base_url="https://unused.invalid", embedding_model="unused",
                        chat_api_key="sk-test-diagnostic", embedding_api_key="", chroma_path=".runtime/unused")
    with execution_deadline(240):
        service = ContractReviewService(settings=settings)
        with HttpObserver(httpx, ()) as observer:
            observer.stop_on_length = True
            observer.current = Measurements()
            try:
                if finish == "length":
                    with pytest.raises(APIConnectionError):
                        service.llm.invoke("合成测试")
                else:
                    service.llm.invoke("合成测试")
            finally:
                service.close()
            call, = observer.current.calls
            assert call["parameters"] == {"max_tokens": None, "max_completion_tokens": 4096,
                                          "thinking": "enabled", "reasoning_effort": "high"}
            assert call["finish_reason"] == finish and call["usage"]["output"] == 10
            network = call["network"]
            assert network["read_timeout_s"] == 120
            assert 0 <= network["sent_ms"] <= network["headers_ms"] <= network["first_body_ms"] <= network["body_complete_ms"]
    assert settings.chat_timeout_seconds == 20


def test_review_deadline_is_isolated_from_other_cloud_work():
    import asyncio
    from types import SimpleNamespace
    from backend.app.api import review, quote_analysis
    from backend.app.services.model_gateway import remaining_timeout

    def budget(*args, **kwargs):
        return remaining_timeout(300)

    async def scenario():
        service = SimpleNamespace(analyze_contract=budget, analyze_contract_detailed=budget, close=lambda: None)
        request = SimpleNamespace(contract_text="合成测试", top_k=4)
        for detailed in (False, True):
            seconds = await review._review_job(service, request, detailed=detailed)
            assert 235 < seconds <= 240
        assert review.cloud_executor is quote_analysis.cloud_executor
        assert review.review_executor is not review.cloud_executor
        assert 85 < await review.cloud_executor.run(budget) <= 90

    asyncio.run(scenario())


def test_error_chain_omits_sensitive_messages_and_handles_cycles():
    outer = RuntimeError('secret contract and key')
    inner = TimeoutError('private payload')
    outer.__cause__ = inner
    inner.__cause__ = outer
    assert cloud_error_chain(outer) == 'RuntimeError -> TimeoutError'
