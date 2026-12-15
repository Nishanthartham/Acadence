from dataclasses import replace
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient
from app import auth, canvas
from app.main import app

@pytest.fixture
def keys(tmp_path,monkeypatch):
    private=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    path=tmp_path/'public.pem';path.write_bytes(private.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setattr(auth,'settings',replace(auth.settings,public_key_path=str(path)))
    return private


def test_auth_rejects_missing_forged_expired_wrong_audience(keys):
    client=TestClient(app)
    assert client.get('/rag/1/resources').status_code==401
    now=datetime.now(timezone.utc)
    claims={'sub':'1','iss':'acadence','aud':'acadence-api','nbf':now,'exp':now+timedelta(minutes=1)}
    invalid=[jwt.encode(claims,'x'*32,algorithm='HS256'),
             jwt.encode({**claims,'exp':now-timedelta(minutes=1)},keys,algorithm='RS256'),
             jwt.encode({**claims,'aud':'wrong'},keys,algorithm='RS256'),
             jwt.encode({k:v for k,v in claims.items() if k!='exp'},keys,algorithm='RS256')]
    for token in invalid:
        assert client.get('/rag/1/resources',headers={'Authorization':'Bearer '+token}).status_code==401


def test_canvas_rejects_cross_host_token_forwarding(monkeypatch):
    monkeypatch.setattr(canvas,'settings',replace(canvas.settings,canvas_url='https://canvas.example.edu'))
    c=canvas.Canvas('secret')
    with pytest.raises(Exception) as exc:c.get('https://evil.example/api/v1/files')
    assert exc.value.status_code==502
    with pytest.raises(Exception) as exc:c.download('http://127.0.0.1/secrets')
    assert exc.value.status_code==502


def test_canvas_denies_locked_or_changed_content(monkeypatch):
    monkeypatch.setattr(canvas,'settings',replace(canvas.settings,canvas_url='https://canvas.example.edu'))
    c=canvas.Canvas('secret')
    from unittest.mock import Mock
    resource={'resource_type':'canvas_file','canvas_course_id':1,'canvas_resource_id':'4','source_updated_at':'v1'}
    c.get=Mock()
    c.get.return_value.json.return_value={'locked_for_user':True,'updated_at':'v1'}
    assert not c.visible(resource)
    c.get.return_value.json.return_value={'locked_for_user':False,'updated_at':'v2'}
    assert not c.visible(resource)
    c.get.return_value.json.return_value={'locked_for_user':False,'updated_at':'v1'}
    assert c.visible(resource)


def test_download_reports_only_blocked_hostname_and_checks_each_redirect(monkeypatch):
    import httpx
    monkeypatch.setattr(canvas,'settings',replace(canvas.settings,canvas_url='https://canvas.example.edu',download_hosts=' cdn.example.edu '))
    calls=[]
    def respond(request):
        calls.append(request)
        assert 'Authorization' not in request.headers
        if request.url.host=='canvas.example.edu':
            return httpx.Response(302,headers={'Location':'https://cdn.example.edu/file?signature=private'})
        return httpx.Response(200,content=b'course content')
    client=httpx.Client
    monkeypatch.setattr(canvas.httpx,'Client',lambda **kwargs:client(transport=httpx.MockTransport(respond),**kwargs))
    c=canvas.Canvas('never-forward-this-token')
    assert c.download('https://canvas.example.edu/download')==b'course content'
    assert len(calls)==2
    monkeypatch.setattr(canvas,'settings',replace(canvas.settings,download_hosts=''))
    with pytest.raises(Exception) as exc:c.download('https://canvas.example.edu/download')
    assert exc.value.status_code==502
    assert 'cdn.example.edu' in exc.value.detail and 'CANVAS_DOWNLOAD_HOSTS' in exc.value.detail
    assert 'signature' not in exc.value.detail and 'private' not in exc.value.detail
    assert len(calls)==3 # Blocked CDN is not contacted.
