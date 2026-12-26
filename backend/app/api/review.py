"""Contract risk-review endpoint with request-scoped service cleanup."""

import asyncio
import json
import logging
import threading
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Header, Response
from fastapi.responses import StreamingResponse
from backend.app.core.interaction import require_visible_fields
from backend.app.core.privacy import redact_pii
from backend.app.services.vector_store import mask_sensitive_text
from backend.app.schemas.interaction import validate_headers

from backend.app.core.config import Settings, get_settings
from backend.app.schemas.review import ReviewDetailedResponse, ReviewRequest, ReviewResponse
from backend.app.services.review import ContractReviewService, REVIEW_DEADLINE_SECONDS
from backend.app.schemas.proposal import ProposalRequest, ProposalResponse
from backend.app.services.proposal import (
    ProposalService, ProposalConflict, ProposalClauseMissing, ProposalCapacityExceeded, ProposalAnswerInvalid, proposal_service,
)
from backend.app.services.review_context import ReviewContextMissing
from backend.app.services.operation_store import OperationBusy, OperationExpired
from backend.app.services.model_gateway import CloudExecutor, cloud_executor

router = APIRouter(tags=["review"])
# Long reviews must not occupy the workers used by proposals and quote analysis.
review_executor = CloudExecutor(deadline=REVIEW_DEADLINE_SECONDS)
logger = logging.getLogger(__name__)
_STREAM_TASKS = set()
_STREAM_TASK_LIMIT = 8
_STREAM_COMPLETE = object()


def _accepts_sse(accept):
    if not accept:
        return False
    weights = {}
    for entry in accept.lower().split(","):
        parts = [part.strip() for part in entry.split(";")]
        media = parts[0]
        quality = 1.0
        for parameter in parts[1:]:
            if parameter.startswith("q="):
                try:
                    quality = float(parameter[2:])
                except ValueError:
                    quality = 0.0
        if not 0.0 <= quality <= 1.0:
            quality = 0.0
        weights[media] = max(weights.get(media, 0.0), quality)
    sse = weights.get("text/event-stream", 0.0)
    return sse > 0.0 and sse > weights.get("application/json", 0.0)


def _sse_frame(sequence, event, data):
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return f"id: {sequence}\nevent: {event}\ndata: {payload}\n\n".encode("utf-8")


class _ProgressSink:
    def __init__(self, loop, queue):
        self.loop = loop
        self.queue = queue
        self.active = threading.Event()
        self.active.set()

    def __call__(self, event, data):
        if not self.active.is_set():
            return
        try:
            self.loop.call_soon_threadsafe(self._enqueue, event, data)
        except RuntimeError:
            self.active.clear()

    def _enqueue(self, event, data):
        if self.active.is_set():
            self.queue.put_nowait((event, data))

    def stop(self):
        self.active.clear()


async def _stream_events(task, queue, sink):
    sequence = 0
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=15.0)
            except TimeoutError:
                yield b": keep-alive\n\n"
                continue
            if item is _STREAM_COMPLETE:
                try:
                    review = task.result()
                    sequence += 1
                    event = "done" if review.status == "success" else "needs_review"
                    yield _sse_frame(sequence, event, {"review": review.model_dump(mode="json")})
                except OperationBusy:
                    sequence += 1
                    yield _sse_frame(sequence, "error", {
                        "code": "SERVICE_BUSY", "message": "云端处理繁忙，请稍后重试。",
                        "retry_after_seconds": 2,
                    })
                except OperationExpired:
                    sequence += 1
                    yield _sse_frame(sequence, "error", {
                        "code": "OPERATION_EXPIRED",
                        "message": "本次处理已超过期限，请保留输入后重试。",
                        "retry_after_seconds": None,
                    })
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    logger.warning("Review producer failed (%s)", type(error).__name__)
                    sequence += 1
                    yield _sse_frame(sequence, "error", {
                        "code": "INTERNAL_ERROR", "message": "本次分析未完成，请保留输入后重试。",
                        "retry_after_seconds": None,
                    })
                return
            event, data = item
            sequence += 1
            yield _sse_frame(sequence, event, data)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        logger.warning("Review SSE response failed (%s)", type(error).__name__)
        try:
            sequence += 1
            yield _sse_frame(sequence, "error", {
                "code": "INTERNAL_ERROR", "message": "本次分析未完成，请保留输入后重试。",
                "retry_after_seconds": None,
            })
        except Exception:
            return
    finally:
        sink.stop()


def _streaming_review(service, request):
    if len(_STREAM_TASKS) >= _STREAM_TASK_LIMIT:
        service.close()
        raise HTTPException(
            status_code=503,
            detail={"code": "SERVICE_BUSY", "message": "云端处理繁忙，请稍后重试。"},
            headers={"Retry-After": "2"},
        )
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()
    sink = _ProgressSink(loop, queue)

    def work():
        return service.analyze_contract_detailed(
            request.contract_text, top_k=request.top_k,
            progress=sink, stream_model=True,
        )

    try:
        task = asyncio.create_task(review_executor.run(work, cleanup=service.close))
    except Exception:
        service.close()
        sink.stop()
        raise
    _STREAM_TASKS.add(task)

    def complete(done):
        _STREAM_TASKS.discard(done)
        if not done.cancelled():
            done.exception()
        if sink.active.is_set():
            queue.put_nowait(_STREAM_COMPLETE)

    task.add_done_callback(complete)
    return StreamingResponse(
        _stream_events(task, queue, sink),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store", "X-Accel-Buffering": "no",
            "X-Content-Type-Options": "nosniff", "Vary": "Accept",
        },
    )


async def shutdown_review_streams():
    """Cancel HTTP waiters without claiming to terminate accepted cloud work."""
    tasks = list(_STREAM_TASKS)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def get_proposal_service() -> ProposalService:
    return proposal_service


@router.post("/proposal", response_model=ProposalResponse, operation_id="generate_review_proposal")
async def generate_proposal(
    request: ProposalRequest,
    service: Annotated[ProposalService, Depends(get_proposal_service)],
    interaction_version: Annotated[str | None, Header(alias="X-Interaction-Version")] = None,
) -> ProposalResponse:
    validate_headers(interaction_version)
    require_visible_fields(interaction_version, [{"field": "goal_text", "text": request.goal_text},
                          *[{"field": "answers", "index": index, "question_id": answer.question_id, "text": answer.text}
                            for index, answer in enumerate(request.answers)]])
    if interaction_version is None:
        lengths = [len(redact_pii(answer.text)) for answer in request.answers]
        if any(n > 1000 for n in lengths) or len(redact_pii(request.goal_text)) + sum(lengths) > 2000:
            raise HTTPException(422, detail="脱敏后目标或回答超出字数限制。")
    try:
        return await cloud_executor.run(lambda: service.generate(request))
    except ReviewContextMissing:
        raise HTTPException(status_code=410, detail="审查上下文已失效，请重新分析合同后生成草稿。") from None
    except ProposalClauseMissing:
        raise HTTPException(status_code=404, detail="该条款不属于当前审查结果，请重新选择。") from None
    except ProposalConflict:
        raise HTTPException(status_code=409, detail="草稿请求编号已用于不同内容，请使用新编号。") from None
    except ProposalCapacityExceeded:
        raise HTTPException(status_code=429, detail="当前审查的草稿请求已达上限，请重新分析合同。") from None
    except ProposalAnswerInvalid:
        raise HTTPException(status_code=422, detail="补充回答不属于当前条款的有效问题，请重新核对。") from None
    except OperationBusy:
        raise HTTPException(503, detail={"code": "REQUEST_INFLIGHT", "message": "服务繁忙或原请求仍在处理，请保留编号稍后重试。"}, headers={"Retry-After": "2"}) from None
    except OperationExpired:
        raise HTTPException(410, detail={"code": "OPERATION_EXPIRED", "message": "原操作已超过处理期限，结果不会发布；请保留内容并明确重新生成。"}) from None


def get_review_service(
    settings: Annotated[Settings, Depends(get_settings)],
) -> ContractReviewService:
    # Both APIs check masked input before creating any cloud client.
    return ContractReviewService(settings=settings, defer_chat_init=True)


async def _review_job(service, request, *, detailed):
    def work():
        method = service.analyze_contract_detailed if detailed else service.analyze_contract
        return method(request.contract_text, top_k=request.top_k)
    try:
        return await review_executor.run(work, cleanup=service.close)
    except OperationBusy:
        raise HTTPException(503, detail={"code": "SERVICE_BUSY", "message": "云端处理繁忙，请稍后重试。"}, headers={"Retry-After": "2"}) from None
    except OperationExpired:
        raise HTTPException(503, detail={"code": "OPERATION_EXPIRED", "message": "本次处理已超过期限，请保留输入后重试。"}) from None


@router.post("/analyze", response_model=ReviewResponse)
async def analyze_contract(
    request: ReviewRequest,
    service: Annotated[ContractReviewService, Depends(get_review_service)],
) -> ReviewResponse:
    if not 10 <= len(mask_sensitive_text(request.contract_text)) <= 5000:
        raise HTTPException(422, detail="脱敏后合同应为 10～5000 字。")
    return await _review_job(service, request, detailed=False)


@router.post(
    "/analyze-detailed",
    response_model=ReviewDetailedResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
async def analyze_contract_detailed(
    request: ReviewRequest,
    service: Annotated[ContractReviewService, Depends(get_review_service)],
    http_response: Response,
    interaction_version: Annotated[str | None, Header(alias="X-Interaction-Version")] = None,
    accept: Annotated[str | None, Header()] = None,
):
    validate_headers(interaction_version)
    require_visible_fields(interaction_version, [{"field": "contract_text", "text": request.contract_text}])
    if interaction_version is None and not 10 <= len(redact_pii(request.contract_text)) <= 5000:
        raise HTTPException(422, detail="脱敏后合同应为 10～5000 字。")
    http_response.headers["Vary"] = "Accept"
    if _accepts_sse(accept):
        return _streaming_review(service, request)
    return await _review_job(service, request, detailed=True)
