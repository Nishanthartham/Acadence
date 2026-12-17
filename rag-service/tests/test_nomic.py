from dataclasses import replace

import httpx
import pytest
from fastapi import HTTPException

from app import models, nomic


def test_override_is_scoped_and_keeps_answer_model(monkeypatch):
    original = models.settings
    monkeypatch.setattr(
        models, "settings", replace(original, provider="gemini", nomic_offerings=frozenset({2}))
    )
    assert models.model_id(2) == nomic.MODEL_ID
    assert models.model_id(3) == models.model_id()
    assert models.model_id(3).startswith("gemini:")
    assert models.settings.generation_model == original.generation_model


def test_local_batches_preserve_order_and_prefix(monkeypatch):
    calls = []

    def reply(request):
        import json

        body = json.loads(request.content)
        assert request.url.path == "/api/embed"
        assert "authorization" not in request.headers
        assert body["truncate"] is False
        calls.extend(body["input"])
        return httpx.Response(200, json={"embeddings": [[int(t.split()[-1])] * 768 for t in body["input"]]})

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(reply), **kw))
    result = nomic.embed([str(i) for i in range(1, 20)])
    assert [v[0] for v in result] == list(range(1, 20))
    nomic.embed(["20"], interactive=True)
    assert calls == [f"search_document: {i}" for i in range(1, 20)] + ["search_query: 20"]


@pytest.mark.parametrize("vectors", [[], [[1] * 384], [[0] * 768], [[1] * 768, [1] * 768]])
def test_invalid_local_vectors_fail_closed(monkeypatch, vectors):
    client = httpx.Client
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"embeddings": vectors}))
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=transport, **kw))
    with pytest.raises(HTTPException) as e:
        nomic.embed(["fixture"])
    assert e.value.status_code == 502
