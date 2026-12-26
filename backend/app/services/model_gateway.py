"""Bound cloud work; a worker owns clients/capacity until it actually exits."""

import asyncio
import json
import httpx
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import BoundedSemaphore
from time import monotonic, perf_counter

from backend.app.core.privacy import unsafe_egress
from backend.app.core.model_payload import decode_model_payload
from backend.app.services.operation_store import OperationBusy, OperationExpired

_deadline = ContextVar("cloud_deadline", default=None)
_response_byte_budget = ContextVar("cloud_response_byte_budget", default=None)
_response_stats = ContextVar("cloud_response_stats", default=None)
logger = logging.getLogger(__name__)


def cloud_error_chain(error):
    """Bounded diagnostics: types only, never exception text or request data."""
    names, seen = [], set()
    while error is not None and id(error) not in seen and len(names) < 8:
        seen.add(id(error))
        name = type(error).__name__
        names.append(name if name.isidentifier() and len(name) <= 80 else "Exception")
        error = error.__cause__ or error.__context__
    return " -> ".join(names)


def check_deadline():
    deadline = _deadline.get()
    if deadline is not None and monotonic() >= deadline:
        raise OperationExpired("cloud deadline exceeded")


def remaining_timeout(limit=20.0):
    check_deadline()
    deadline = _deadline.get()
    return limit if deadline is None else max(0.001, min(limit, deadline - monotonic()))


@contextmanager
def execution_deadline(seconds):
    existing = _deadline.get()
    deadline = monotonic() + seconds
    token = _deadline.set(min(existing, deadline) if existing is not None else deadline)
    try:
        check_deadline()
        yield
    finally:
        _deadline.reset(token)


@dataclass
class ResponseStats:
    """Per-call transport counters. Never retain a request, response or chunk."""
    started: float = field(default_factory=perf_counter)
    limit: int | None = None
    received: int = 0
    chunks: int = 0
    last_ms: int | None = None
    rejection: str | None = None

    def elapsed_ms(self):
        return round((perf_counter() - self.started) * 1000)


@contextmanager
def cloud_response_budget(max_bytes, *, stats=None):
    token = _response_byte_budget.set(max_bytes)
    stats_token = _response_stats.set(stats)
    try:
        yield
    finally:
        _response_stats.reset(stats_token)
        _response_byte_budget.reset(token)


def validate_model_messages(messages, *, max_chars=48000):
    check_deadline()
    # Conservative character admission, not a claim of tokenizer equivalence.
    text = "".join(message.content for message in messages if isinstance(message.content, str))
    if len(text) > max_chars:
        raise ValueError("unsafe or oversized model payload")
    # Payload envelope is assembled by the server. Do not treat opaque server
    # IDs as free text: a UUID can coincidentally contain a phone-shaped run.
    data = decode_model_payload(messages[1].content)
    if unsafe_egress(data, trusted_ids=True) or any(
        unsafe_egress(message.content) for i, message in enumerate(messages) if i != 1
    ):
        raise ValueError("unsafe model text field")


def invoke_model(llm, messages, *, max_chars=48000, timings=None):
    validate_model_messages(messages, max_chars=max_chars)
    started = perf_counter()
    try:
        result = llm.invoke(messages)
    finally:
        if timings is not None:
            timings.setdefault("invoke_ms", []).append(round((perf_counter() - started) * 1000, 3))
    check_deadline()
    return result


class _BoundedStream(httpx.SyncByteStream):
    def __init__(self, stream, limit):
        self.stream, self.limit = stream, limit
        self.stats = _response_stats.get()
        if self.stats is not None:
            self.stats.limit = limit
        self.closed = False

    def __iter__(self):
        size = 0
        try:
            for chunk in self.stream:
                check_deadline()
                size += len(chunk)
                if self.stats is not None:
                    self.stats.received += len(chunk)
                    self.stats.chunks += 1
                    self.stats.last_ms = self.stats.elapsed_ms()
                if size > self.limit:
                    if self.stats is not None:
                        self.stats.rejection = "byte_budget"
                    raise ValueError("cloud response exceeds byte budget")
                yield chunk
        finally:
            self.close()

    def close(self):
        if not self.closed:
            self.closed = True
            self.stream.close()


class CloudTransport(httpx.BaseTransport):
    """Bound actual response bytes, including absent/false Content-Length."""

    def __init__(self, transport=None, max_bytes=256 * 1024):
        self.transport = transport if transport is not None else httpx.HTTPTransport(retries=0)
        self.max_bytes = max_bytes

    def handle_request(self, request):
        check_deadline()
        request.headers["Accept-Encoding"] = "identity"
        response = self.transport.handle_request(request)
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            stats = _response_stats.get()
            if stats is not None:
                stats.rejection = "compressed_response"
            response.close()
            raise ValueError("compressed cloud response is not supported")
        max_bytes = _response_byte_budget.get()
        response.stream = _BoundedStream(
            response.stream, self.max_bytes if max_bytes is None else max_bytes,
        )
        return response

    def close(self):
        self.transport.close()


def post_embeddings(url, *, headers, json, timeout):
    # 32 x 1024 finite values need a larger wire budget than chat JSON.
    with httpx.Client(transport=CloudTransport(max_bytes=4 * 1024 * 1024)) as client:
        return client.post(url, headers=headers, json=json, timeout=timeout)


class CloudExecutor:
    def __init__(self, *, workers=4, queue=4, queue_timeout=2.0, deadline=90.0):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="zhizu-cloud")
        self._slots = BoundedSemaphore(workers + queue)
        self._queue_timeout, self._deadline_seconds = queue_timeout, deadline

    async def run(self, call, *, cleanup=None):
        def close_resources():
            if cleanup is not None:
                try:
                    cleanup()
                except Exception as error:
                    # Cleanup must not replace a committed result or expose a
                    # raw exception in logs. Capacity is still released below.
                    logger.warning("Cloud task cleanup failed (%s)", type(error).__name__)

        if not self._slots.acquire(blocking=False):
            close_resources()
            raise OperationBusy("cloud executor full")
        accepted = monotonic()

        def work():
            if monotonic() - accepted > self._queue_timeout:
                raise OperationBusy("cloud queue deadline exceeded")
            with execution_deadline(self._deadline_seconds - (monotonic() - accepted)):
                result = call()
                check_deadline()
                return result

        def finish(_future=None):
            try:
                close_resources()
            finally:
                self._slots.release()

        try:
            future = self._pool.submit(work)
        except BaseException:
            finish()
            raise
        # Successful submit transfers ownership immediately, including queued
        # work. Future completion handles execution, pre-call expiry or cancel;
        # HTTP timeout/cancellation never closes submitted work's resources.
        future.add_done_callback(finish)
        wrapped = asyncio.wrap_future(future)
        try:
            return await asyncio.wait_for(asyncio.shield(wrapped), timeout=self._deadline_seconds)
        except (asyncio.CancelledError, TimeoutError) as error:
            # HTTP loss does not cancel accepted work or discard its receipt.
            wrapped.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            if isinstance(error, TimeoutError):
                raise OperationExpired("cloud operation timed out") from None
            raise

    def close(self):
        self._pool.shutdown(wait=True)


cloud_executor = CloudExecutor()
