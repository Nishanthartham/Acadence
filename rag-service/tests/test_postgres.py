"""Opt-in integration test; creates/drops only a random schema in a dedicated test database."""
import base64
import os
from pathlib import Path
from uuid import uuid4
from dataclasses import replace
import pytest
import psycopg
from psycopg.conninfo import make_conninfo
from fastapi.testclient import TestClient
from app import db, auth
from app.main import app

@pytest.mark.skipif(not os.getenv('ACADENCE_TEST_DATABASE_URL'), reason='Dedicated pgvector test database required')
def test_persistence_replacement_isolation_and_delete(monkeypatch):
    dsn=os.environ['ACADENCE_TEST_DATABASE_URL']
    schema='rag_test_'+uuid4().hex
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute('CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public')
        conn.execute(f'CREATE SCHEMA {schema}')
    try:
        scoped=make_conninfo(dsn,options=f'-c search_path={schema},public')
        monkeypatch.setattr(db,'settings',replace(db.settings,database_url=scoped))
        with db.connection() as conn:
            root=Path(__file__).resolve().parents[2]
            for migration in sorted((root/'acadence-backend/src/main/resources/db/migration').glob('*.sql')):
                conn.execute(migration.read_text())
            conn.execute("""INSERT INTO users(user_id,full_name,email,password_hash,account_status,created_at,updated_at)
                VALUES(1,'First','first@example.test','unused','ACTIVE',now(),now()),
                (2,'Second','second@example.test','unused','ACTIVE',now(),now()),
                (3,'Outsider','outside@example.test','unused','ACTIVE',now(),now());
                INSERT INTO courses(course_id,course_code,course_name,created_at,updated_at)
                VALUES(1,'DB','Databases',now(),now());
                INSERT INTO course_offerings(offering_id,course_id,semester,year,section) VALUES(1,1,'FALL',2026,'1'),(2,1,'FALL',2026,'2');
                INSERT INTO course_memberships(user_id,offering_id,role,joined_at) VALUES(1,1,'STUDENT',now()),(2,1,'STUDENT',now())""")
        import pymupdf
        document=pymupdf.open();page=document.new_page();page.insert_text((72,72),'B tree insertion splits full leaf nodes.')
        encoded=base64.b64encode(document.tobytes()).decode();document.close()
        client=TestClient(app)
        app.dependency_overrides[auth.identity]=lambda:1
        body={'title':'Lecture','filename':'lecture.pdf','content_base64':encoded}
        response=client.post('/rag/1/ingest',json=body)
        assert response.status_code==200,response.text
        resource=response.json()['resource_id']
        repeat=client.post('/rag/1/ingest',json=body)
        assert repeat.json()['resource_id']==resource and repeat.json()['unchanged']
        query=client.post('/rag/1/query',json={'question':'Explain B tree insertion'})
        assert query.status_code==200,query.text
        assert query.json()['sources'][0]['resource_id']==resource
        from app.store import ingest
        deck=ingest(1,1,'upload:lecture.pptx','Lecture_08_Indexing.pptx','upload',
                    [(1,'Balanced trees'),(2,'B+ tree indexing links adjacent leaves.')])
        result=client.post('/rag/1/query',json={'question':'Explain B+ tree indexing'}).json()
        assert len(result['sources'])==1
        evidence=result['sources'][0]
        assert evidence['resource_id']==deck['resource_id'] and evidence['location']=='slide'
        assert evidence['page']==2 and evidence['chunk_index']==1 and evidence['chunk_id']
        result=client.post('/rag/1/query',json={'question':'Explain Lecture 8'}).json()
        assert [s['page'] for s in result['sources']]==[1,2]
        assert client.delete('/rag/1/resources/'+deck['resource_id']).status_code==200
        assert client.post('/rag/2/query',json={'question':'insertion'}).status_code==403
        app.dependency_overrides[auth.identity]=lambda:2
        assert client.get('/rag/1/resources').json()==[]
        assert client.post('/rag/1/query',json={'question':'insertion'}).json()['sources']==[]
        assert client.delete('/rag/1/resources/'+resource).status_code==404
        app.dependency_overrides[auth.identity]=lambda:3
        assert client.get('/rag/1/resources').status_code==403
        app.dependency_overrides[auth.identity]=lambda:1
        assert client.delete('/rag/1/resources/'+resource).status_code==200
        with db.connection() as conn:
            assert conn.execute('SELECT count(*) AS n FROM resource_chunks').fetchone()['n']==0
            conn.execute("UPDATE users SET account_status='DISABLED' WHERE user_id=1")
        assert client.get('/rag/1/resources').status_code==403
    finally:
        app.dependency_overrides.clear()
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA {schema} CASCADE')
