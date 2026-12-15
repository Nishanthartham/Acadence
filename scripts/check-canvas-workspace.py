"""Local stack HTTP smoke test. Creates and removes only its own temporary users/jobs.
Run inside the Compose rag container (DATABASE_URL is already configured).
No Canvas or model provider requests are made.
"""
import os
import secrets
from uuid import uuid4
import httpx
import psycopg

users=[]
try:
    client=httpx.Client(base_url='http://backend:8080',timeout=20)
    html=client.get('/').text
    assert 'id="sync-dialog"' in html and 'id="create-course"' not in html
    assert client.post('/api/v1/assistant/canvas/sync',json={'canvas_token':'fixture-only'}).status_code==401
    headers=[]
    for index in range(2):
        email=f'canvas-smoke-{uuid4().hex}@example.test';password=secrets.token_urlsafe(24)
        registration=client.post('/api/v1/users/register',json={'fullName':'Canvas smoke test','email':email,'password':password})
        assert registration.status_code==201,registration.status_code
        login=client.post('/api/v1/auth/login',json={'email':email,'password':password})
        assert login.status_code==200
        users.append(login.json()['userId']);headers.append({'Authorization':'Bearer '+login.json()['accessToken']})
    assert client.get('/api/v1/assistant/offerings',headers=headers[0]).json()==[]
    invalid=client.post('/api/v1/assistant/canvas/sync',json={'canvas_token':''},headers=headers[0])
    assert invalid.status_code==422,invalid.status_code
    job=uuid4()
    with psycopg.connect(os.environ['DATABASE_URL']) as conn:
        conn.execute("INSERT INTO canvas_sync_jobs(job_id,owner_id,status) VALUES(%s,%s,'queued')",(job,users[0]))
    # Existing job short-circuits start; no dummy credential is sent to Canvas.
    for _ in range(2):
        response=client.post('/api/v1/assistant/canvas/sync',json={'canvas_token':'fixture-only'},headers=headers[0])
        assert response.status_code==202,response.status_code
        assert response.json()['job_id']==str(job)
    status=client.get('/api/v1/assistant/canvas/jobs/'+str(job),headers=headers[0])
    assert status.status_code==200 and status.json()['status']=='queued'
    assert client.get('/api/v1/assistant/canvas/jobs/'+str(job),headers=headers[1]).status_code==404
    assert client.get('/api/v1/assistant/999999999/records',headers=headers[0]).status_code==403
    print('PASS: deployed UI, authentication, empty-course onboarding, sync validation, duplicate-click reuse, owner-only job status, membership checks')
finally:
    with psycopg.connect(os.environ['DATABASE_URL']) as conn:
        conn.execute('DELETE FROM canvas_sync_jobs WHERE owner_id=ANY(%s::bigint[])',(users,))
        conn.execute('DELETE FROM user_platform_roles WHERE user_id=ANY(%s::bigint[])',(users,))
        conn.execute('DELETE FROM users WHERE user_id=ANY(%s::bigint[])',(users,))
    print('Temporary smoke-test accounts and jobs removed.')
