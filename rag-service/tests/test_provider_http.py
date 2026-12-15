"""Run against the optional Postman local HTTP fixture, not the live model provider."""
import os
from dataclasses import replace
import pytest
from fastapi import HTTPException
from app import models

@pytest.mark.skipif(not os.getenv('MODEL_FIXTURE_URL'),reason='Local HTTP model fixture not running')
def test_real_http_client_and_failure_mapping(monkeypatch):
    monkeypatch.setattr(models,'settings',replace(models.settings,provider='openai',api_key='fixture-only',
        model_url=os.environ['MODEL_FIXTURE_URL'],dimensions=3))
    assert models.embed(['leaf split'])==[[1,0,0]]
    assert '[1]' in models.generate('Explain insertion',[{'content':'A full leaf splits during insertion.'}],[])
    with pytest.raises(HTTPException) as exc: models.provider('/unimplemented',{})
    assert exc.value.status_code==502

def test_gemini_provider_configuration(monkeypatch):
    monkeypatch.setattr(models,'settings',replace(models.settings,provider='gemini',gemini_api_key='gemini-key',
        model_url='https://generativelanguage.googleapis.com/v1beta/openai/',dimensions=3,
        embedding_model='gemini-embedding-001'))
    captured = {}

    def fake_provider(path, body):
        captured.update(path=path, body=body)
        return {'data':[{'embedding':[1,0,0]}, {'embedding':[0,1,0]}]}

    monkeypatch.setattr(models,'provider',fake_provider)
    assert models.embed(['first text', 'second text']) == [[1,0,0], [0,1,0]]
    assert captured['path'] == '/embeddings'
    assert captured['body']['model'] == 'gemini-embedding-001'


def test_provider_503_logs_sanitized_upstream_error(monkeypatch, caplog):
    import httpx
    from unittest.mock import Mock

    response = Mock(status_code=503)
    response.json.return_value = {'error': {
        'code': 503, 'status': 'UNAVAILABLE', 'message': 'Model overloaded; retry shortly.'}}
    request = httpx.Request('POST', 'https://example.test/chat/completions')
    response.request = request
    response.raise_for_status.side_effect = httpx.HTTPStatusError(
        '503 Service Unavailable', request=request, response=response)

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return response

    monkeypatch.setattr(models.httpx, 'Client', Client)
    monkeypatch.setattr(models, 'settings', replace(models.settings, provider='gemini',
        gemini_api_key='do-not-log', generation_model='gemini-3.8-flash'))
    caplog.set_level('ERROR', logger='app.models')

    with pytest.raises(HTTPException) as exc:
        models.provider('/chat/completions', {'model': 'gemini-3.8-flash',
            'messages': [{'role': 'user', 'content': 'private prompt'}]})

    assert exc.value.status_code == 502
    record = next(record for record in caplog.records if record.name == 'app.models')
    assert record.provider_error_code == 'UNAVAILABLE'
    assert record.provider_error_message == 'Model overloaded; retry shortly.'
    assert 'private prompt' not in record.getMessage()
    assert 'do-not-log' not in record.getMessage()
