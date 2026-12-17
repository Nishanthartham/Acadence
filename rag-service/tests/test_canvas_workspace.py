"""Real PostgreSQL + local HTTPS Canvas fixture; never contacts an institution.
Run with ACADENCE_TEST_DATABASE_URL. Each run creates/drops its own schema.
"""
import json
import os
import ssl
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from uuid import uuid4
from dataclasses import replace
import pytest
import psycopg
from psycopg.conninfo import make_conninfo
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app import auth, canvas, db, main, models, workspace


@pytest.fixture
def canvas_https(tmp_path,monkeypatch):
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(days=1)).not_valid_after(now+timedelta(days=1))
          .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')]),critical=False).sign(key,hashes.SHA256()))
    certpath=tmp_path/'cert.pem';keypath=tmp_path/'key.pem'
    certpath.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keypath.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.TraditionalOpenSSL,serialization.NoEncryption()))
    state={'score':8,'comment':'Explain normalization more clearly.','version':'v1','active':True,'fail_pages':False,'deleted':False,'requests':[], 'account':99}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            parsed=urlparse(self.path);path=parsed.path;query=parse_qs(parsed.query)
            state['requests'].append(path)
            if path!='/download/lecture' and self.headers.get('Authorization')!='Bearer fixture-only':
                self.send_response(401);self.end_headers();return
            body=None;headers={};status=200
            if path=='/api/v1/users/self/profile':body={'id':state['account']}
            elif path=='/api/v1/courses':
                if not query.get('page'): assert query['enrollment_state']==['active']
                if query.get('page')==['2']:
                    body=[{'id':20,'name':'Algorithms','course_code':'CS 200','term':{'name':'Fall 2026'},'enrollments':[]}] if state['active'] else []
                else:
                    body=[{'id':10,'name':'Databases','course_code':'CS 100','term':{'name':'Fall 2026'},'syllabus_body':'Textbook: Database Systems <a href="https://books.example/text">Book reference</a>',
                           'enrollments':[{'type':'student','computed_current_score':state['score']*10}]}] if state['active'] else []
                    headers['Link']=f'<{origin}/api/v1/courses?page=2>; rel="next"'
            elif path.endswith('/assignments'):
                body=[] if state['deleted'] else [{'id':1,'name':'Homework normalization','description':'Explain normalization and functional dependencies.','due_at':'2026-12-15T23:00:00Z','points_possible':10,'updated_at':'assignment-v1'}]
            elif path.endswith('/submissions/self'):
                body={'score':state['score'],'grade':str(state['score']),'workflow_state':'graded','body':'My normalization answer','submission_comments':[{'id':1,'author_name':'Instructor','comment':state['comment']}]}
            elif path.endswith('/discussion_topics'):body=[]
            elif path.endswith('/modules'):body=[{'id':1,'name':'Database textbook chapter'}]
            elif path.endswith('/modules/1/items'):body=[{'type':'ExternalUrl','title':'Read the textbook','external_url':'https://books.example/text'}]
            elif path.endswith('/pages'):
                if state['fail_pages']:status=403;body={'error':'not allowed'}
                else:body=[] if state['deleted'] else [{'url':'normalization','published':True}]
            elif path.endswith('/pages/normalization'):
                body={'title':'Normalization lecture','body':'Normalization decomposes relations using functional dependencies.','updated_at':state['version'],'published':True}
            elif path.endswith('/files'):
                body=[] if state['deleted'] else [{'id':5,'display_name':'lecture.txt','url':origin+'/download/lecture','updated_at':state['version']}]
            elif path=='/download/lecture':
                assert self.headers.get('Authorization') is None
                body=b'Normalization decomposes relations to remove update anomalies.'
            else:status=501;body={'error':'fixture route undefined'}
            data=body if isinstance(body,bytes) else json.dumps(body).encode()
            self.send_response(status)
            for k,v in headers.items():self.send_header(k,v)
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    server=ThreadingHTTPServer(('localhost',443),Handler)
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(certpath,keypath);server.socket=tls.wrap_socket(server.socket,server_side=True)
    origin='https://localhost'
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    monkeypatch.setenv('SSL_CERT_FILE',str(certpath));monkeypatch.setenv('NO_PROXY','localhost,127.0.0.1')
    for module in (canvas,workspace):monkeypatch.setattr(module,'settings',replace(module.settings,canvas_url=origin))
    yield state
    server.shutdown();thread.join();server.server_close()


@pytest.mark.skipif(not os.getenv('ACADENCE_TEST_DATABASE_URL'),reason='Dedicated pgvector test database required')
def test_full_sync_repeat_changes_offline_query_and_isolation(monkeypatch,canvas_https):
    dsn=os.environ['ACADENCE_TEST_DATABASE_URL'];schema='canvas_test_'+uuid4().hex
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute('CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public');conn.execute(f'CREATE SCHEMA {schema}')
    try:
        monkeypatch.setattr(db,'settings',replace(db.settings,database_url=make_conninfo(dsn,options=f'-c search_path={schema},public')))
        monkeypatch.setattr(models,'settings',replace(models.settings,provider='local'))
        with db.connection() as conn:
            root=Path(__file__).resolve().parents[2]
            for migration in sorted((root/'acadence-backend/src/main/resources/db/migration').glob('*.sql')):conn.execute(migration.read_text())
            conn.execute("INSERT INTO users(user_id,full_name,email,password_hash,account_status,created_at,updated_at) VALUES(1,'First','first@fixture.test','unused','ACTIVE',now(),now()),(2,'Second','second@fixture.test','unused','ACTIVE',now(),now())")
        first=workspace.sync_all(1,'fixture-only')
        assert first['courses']==2 and first['assignments']==2 and first['updated']==9,first
        assert first['errors']==[],first
        assert sum(x['discovered'] for x in first['audit'])==9
        assert sum(x['embeddings'] for x in first['audit'])==9
        with db.connection() as conn:
            before=conn.execute('SELECT resource_id,content_hash,updated_at FROM course_resources ORDER BY resource_id').fetchall()
            assignments_before=conn.execute('SELECT updated_at FROM canvas_assignments ORDER BY offering_id').fetchall()
            offering=conn.execute('SELECT offering_id FROM canvas_courses WHERE canvas_course_id=10').fetchone()['offering_id']
        downloads=canvas_https['requests'].count('/download/lecture')
        second=workspace.sync_all(1,'fixture-only')
        assert second['updated']==0 and second['unchanged']==9 and not second['errors'],second
        assert canvas_https['requests'].count('/download/lecture')==downloads
        with db.connection() as conn:
            assert conn.execute('SELECT resource_id,content_hash,updated_at FROM course_resources ORDER BY resource_id').fetchall()==before
            assert conn.execute('SELECT updated_at FROM canvas_assignments ORDER BY offering_id').fetchall()==assignments_before
            assert conn.execute('SELECT count(*) AS n FROM courses').fetchone()['n']==2
        canvas_https.update(score=9,comment='Improved normalization explanation.')
        changed=workspace.sync_all(1,'fixture-only')
        # Grades and feedback change SQL records without re-embedding private data.
        assert changed['updated']==0 and changed['unchanged']==9,changed
        records=workspace.cached_records(1,offering)
        assert records['assignments'][0]['submission']['score']==9
        assert records['assignments'][0]['comments'][0]['comment'].startswith('Improved')
        app=main.app;app.dependency_overrides[auth.identity]=lambda:1;client=TestClient(app)
        count=len(canvas_https['requests'])
        response=client.post(f'/rag/{offering}/query',json={'question':'Explain normalization'})
        assert response.status_code==200,response.text
        assert response.json()['sources'] and response.json()['evidence_status']=='available'
        grade=client.post(f'/rag/{offering}/query',json={'question':'What is my grade on homework?'})
        assert 'Improved normalization' in grade.json()['answer']
        with monkeypatch.context() as sql:
            def forbidden(*args,**kwargs):
                raise AssertionError('SQL-only query invoked the model or document retrieval')
            sql.setattr(main,'retrieve',forbidden)
            sql.setattr(main,'generate',forbidden)
            totals=client.post(f'/rag/{offering}/query',json={'question':'What is my grade?'})
            assert totals.json()['mode']=='postgres' and '90%' in totals.json()['answer']
            assert totals.json()['sources']==[]
        with monkeypatch.context() as generated:
            generated.setattr(main,'settings',replace(main.settings,provider='openai'))
            generated.setattr(models,'settings',replace(models.settings,provider='openai',api_key='fixture'))
            def respond(instructions,payload):
                assert 'passages' in payload
                assert '9/10' in ' '.join(payload['facts'])
                item=next(p for p in payload['passages'] if 'update anomalies' in p['text'])
                return f"Normalization decomposes relations to remove update anomalies [{item['citation']}]."
            generated.setattr(models,'chat',respond)
            mixed=client.post(f'/rag/{offering}/query',json={'question':'Explain my lowest-scoring homework concepts'}).json()
            assert mixed['route']=='mixed' and len(mixed['sources'])==1 and '[1]' in mixed['answer']
            assert mixed['sources'][0]['canvas_resource_id']=='5'
            assert mixed['sources'][0]['canvas_course_id']==10
            assert mixed['sources'][0]['source_url']== 'https://localhost/courses/10/files/5'
        assert len(canvas_https['requests'])==count # Queries use the DB; no Canvas token or traffic.
        # A provider switch must not make the stored text disappear. All vectors
        # here remain local:384 while the active provider expects Gemini:1536.
        from app import store
        with monkeypatch.context() as mismatch:
            mismatch.setattr(models,'settings',replace(models.settings,provider='gemini',gemini_api_key='',dimensions=1536,embedding_model='gemini-embedding-001'))
            mismatch.setattr(main,'settings',replace(main.settings,provider='gemini'))
            def no_embedding(*args): raise AssertionError('Incompatible vectors must not be compared or re-embedded during query')
            mismatch.setattr(store,'embed',no_embedding)
            for question in ('list the topics as part of this course','all the materials are synced check properly','Explain normalization'):
                response=client.post(f'/rag/{offering}/query',json={'question':question})
                assert response.status_code==200,response.text
                assert response.json()['sources'],response.json()
                assert response.json()['mode']=='local'
                assert 'AI generation is not configured' in response.json()['answer']
            unmatched=client.post(f'/rag/{offering}/query',json={'question':'quasar spectroscopy'})
            assert 'Materials are indexed' in unmatched.json()['answer']
            assert unmatched.json()['sources']==[]
        with db.connection() as conn:
            assert conn.execute('SELECT DISTINCT embedding_model FROM course_resources').fetchall()==[{'embedding_model':'local-hash-v1:384'}]
        app.dependency_overrides[auth.identity]=lambda:2
        assert client.get(f'/rag/{offering}/records').status_code==403
        assert client.get(f'/rag/{offering}/resources').status_code==403
        # Same Canvas course does not create duplicate catalogs; each owner has separate records.
        workspace.sync_all(2,'fixture-only')
        with db.connection() as conn:
            assert conn.execute('SELECT count(*) AS n FROM courses').fetchone()['n']==2
            conn.execute('DELETE FROM canvas_assignments WHERE owner_id=2')
        assert client.get(f'/rag/{offering}/records').json()['assignments']==[]
        canvas_https['account']=100
        with pytest.raises(HTTPException) as exc:workspace.sync_all(1,'fixture-only')
        assert exc.value.status_code==409
        canvas_https['account']=99
        canvas_https['fail_pages']=True
        partial=workspace.sync_all(1,'fixture-only');assert partial['errors']
        with db.connection() as conn:
            assert conn.execute("SELECT count(*) AS n FROM course_resources WHERE owner_id=1 AND resource_type='canvas_page'").fetchone()['n']==2
        canvas_https.update(fail_pages=False,deleted=True)
        workspace.sync_all(1,'fixture-only')
        with db.connection() as conn:
            assert conn.execute('SELECT count(*) AS n FROM canvas_assignments WHERE owner_id=1').fetchone()['n']==0
            assert conn.execute("SELECT count(*) AS n FROM course_resources WHERE owner_id=1 AND resource_type IN ('canvas_page','canvas_file','canvas_assignment')").fetchone()['n']==0
        # Duplicate clicks return one job; the token is never part of its row.
        from unittest.mock import Mock
        monkeypatch.setattr(workspace.workers,'submit',Mock())
        job=workspace.start_sync(1,'fixture-only');repeat=workspace.start_sync(1,'fixture-only')
        assert job['job_id']==repeat['job_id'];workspace.workers.submit.assert_called_once()
        assert 'fixture-only' not in str(workspace.job_status(1,job['job_id']))
        with pytest.raises(HTTPException) as exc:workspace.job_status(2,job['job_id'])
        assert exc.value.status_code==404
        workspace.run_job(job['job_id'],1,'fixture-only')
        assert workspace.job_status(1,job['job_id'])['status']=='completed'
        canvas_https['active']=False;workspace.sync_all(1,'fixture-only')
        app.dependency_overrides[auth.identity]=lambda:1
        assert client.get('/rag/offerings').json()==[]
        assert client.post(f'/rag/{offering}/query',json={'question':'Explain normalization'}).status_code==403
    finally:
        main.app.dependency_overrides.clear()
        with psycopg.connect(dsn,autocommit=True) as conn:conn.execute(f'DROP SCHEMA {schema} CASCADE')
