from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import httpx
import pytest
from fastapi import HTTPException

from app import models
from app.embedding_quota import EmbeddingBudget, retry_after


class FakeTime:
    now = 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def quota(monkeypatch):
    t = FakeTime()
    budget = EmbeddingBudget(90, 10, clock=t.clock, sleep=t.sleep)
    monkeypatch.setattr(models, "embedding_budget", budget)
    monkeypatch.setattr(
        models,
        "settings",
        replace(
            models.settings,
            provider="gemini",
            embedding_model="gemini-embedding-2",
            gemini_api_key="fixture",
            dimensions=2,
            model_url="https://fixture.invalid",
        ),
    )
    return t, budget


def transport(monkeypatch, handle):
    client = httpx.Client
    monkeypatch.setattr(
        models.httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs)
    )


def test_rolling_limit_reserves_query_capacity(quota):
    t, budget = quota
    for _ in range(5):
        budget.acquire(16)
    assert t.now == 48
    for _ in range(10):
        budget.acquire(1, interactive=True)
    with pytest.raises(HTTPException):
        budget.acquire(1, interactive=True)
    assert t.now == 48
    budget.acquire(16)
    assert t.now == 60
    assert len(budget.all_inputs) == 90
    assert len(budget.sync_inputs) == 80


def test_concurrent_admission_is_atomic(quota):
    t, budget = quota

    def attempt(_):
        try:
            budget.acquire(1, interactive=True)
            return True
        except HTTPException:
            return False

    with ThreadPoolExecutor(max_workers=8) as workers:
        assert sum(workers.map(attempt, range(120))) == 90
    assert t.now == 0


def test_sustained_sync_has_no_rolling_bursts(quota):
    t, budget = quota
    timestamps = []
    for n in [1, 16, 3, 7, 11, 16, 8, 14] * 20:
        budget.acquire(n)
        timestamps.extend([t.now] * n)
        assert sum(when + 60 > t.now for when in timestamps) <= 80


def test_429_obeys_longer_server_hint_and_charges_retry(monkeypatch, quota):
    t, budget = quota
    calls = []

    def handler(request):
        calls.append(t.now)
        if len(calls) == 1:
            return httpx.Response(
                429, headers={"Retry-After": "3"}, json={"error": {"details": [{"retryDelay": "7.5s"}]}}
            )
        return httpx.Response(200, json={"data": [{"embedding": [1, 0]}]})

    transport(monkeypatch, handler)
    assert models.embed(["lecture"]) == [[1, 0]]
    assert calls == [0, 7.5]
    assert len(budget.sync_inputs) == 2


def test_exhaustion_suppresses_retry_storm_and_queries_use_text(monkeypatch, quota):
    t, budget = quota
    calls = []

    def handler(request):
        calls.append(t.now)
        return httpx.Response(429, json={"error": {"message": "sensitive fixture"}})

    transport(monkeypatch, handler)
    for interactive in (False, True, False):
        with pytest.raises(HTTPException) as exc:
            models.embed(["lecture"], interactive=interactive)
        assert exc.value.status_code == 503
    assert calls == [0, 60]
    assert t.now == 60
    assert budget.resume_at == 360


def test_query_never_sleeps_and_long_retry_blocks_sync(monkeypatch, quota):
    t, budget = quota
    calls = []

    def handler(request):
        calls.append(t.now)
        return httpx.Response(429, headers={"Retry-After": "120"})

    transport(monkeypatch, handler)
    for interactive in (True, False):
        with pytest.raises(HTTPException):
            models.embed(["query"], interactive=interactive)
    assert calls == [0]
    assert t.now == 0 and budget.resume_at == 120


def test_mixed_index_recovery_consumes_budget(monkeypatch, quota):
    t, budget = quota
    calls = []

    def handler(request):
        calls.append(t.now)
        data = [{"embedding": [1, 0]}]
        if len(calls) == 1:
            data.append({"index": 1, "embedding": [0, 1]})
        return httpx.Response(200, json={"data": data})

    transport(monkeypatch, handler)
    assert len(models.embed(["first", "second"])) == 2
    assert calls == [0, 1.5, 2.25]
    assert len(budget.sync_inputs) == 4


def test_non_rate_errors_are_not_retried(monkeypatch, quota):
    t, budget = quota
    calls = []

    def handler(request):
        calls.append(t.now)
        return httpx.Response(400, json={})

    transport(monkeypatch, handler)
    with pytest.raises(HTTPException) as exc:
        models.embed(["invalid"])
    assert exc.value.status_code == 502 and calls == [0] and not budget.resume_at


def test_malformed_retry_header_uses_default():
    assert retry_after(httpx.Response(429, headers={"Retry-After": "invalid"}, text="no")) is None
