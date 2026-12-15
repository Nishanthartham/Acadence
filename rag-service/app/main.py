import base64
import binascii
import re
import logging
import time
from uuid import UUID
from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict, field_validator
from .auth import identity, scope
from .config import settings
from .db import connection
from .documents import parse
from .store import ingest, retrieve
from .models import generate, provider_configured, evidence_preview
from .canvas import Canvas, sync, structured
from . import workspace

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')

app = FastAPI(title='Acadence RAG', version='1.0.0')

class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')

class Upload(Input):
    title: str = Field(min_length=1, max_length=255)
    filename: str = Field(min_length=1, max_length=255, pattern=r'^[^/\\]+\.(?i:pdf|pptx)$')
    content_base64: str = Field(max_length=21_000_000)

class Query(Input):
    question: str = Field(min_length=1, max_length=4000)
    canvas_token: str | None = Field(default=None, max_length=4096)
    canvas_course_id: int | None = Field(default=None, gt=0)

    @field_validator('question')
    @classmethod
    def nonblank_question(cls, value):
        if not value.strip():
            raise ValueError('Question must contain text')
        return value.strip()

class WorkspaceSync(Input):
    canvas_token: str = Field(min_length=1, max_length=4096)

class Sync(Input):
    canvas_course_id: int = Field(gt=0)
    canvas_token: str = Field(min_length=1, max_length=4096)

@app.get('/health')
def health():
    return {'status': 'UP', 'mode': settings.provider}

@app.get('/rag/canvas/instance')
def canvas_instance(user: int = Depends(identity)):
    from urllib.parse import urlparse
    parsed = urlparse(settings.canvas_url)
    origin = f'{parsed.scheme}://{parsed.netloc}' if parsed.scheme == 'https' and parsed.netloc else None
    return {'origin': origin}

@app.post('/rag/canvas/sync', status_code=202)
def sync_workspace(body: WorkspaceSync, user: int = Depends(identity)):
    return workspace.start_sync(user, body.canvas_token.strip())

@app.get('/rag/canvas/jobs/{job}')
def sync_job(job: UUID, user: int = Depends(identity)):
    return workspace.job_status(user, job)

@app.get('/rag/{offering}/records')
def records(offering: int, user: int = Depends(scope)):
    return workspace.cached_records(user,offering)

@app.get('/rag/offerings')
def offerings(user: int = Depends(identity)):
    with connection() as conn:
        workspace.active_user(conn,user)
        return conn.execute('''SELECT o.offering_id,cc.course_code,c.course_name,o.semester,o.year,o.section,m.role,
            cc.canvas_course_id,cc.origin AS canvas_origin,cc.term_name,e.last_synced_at
            FROM canvas_enrollments e JOIN canvas_courses cc USING(offering_id)
            JOIN course_offerings o USING(offering_id) JOIN courses c USING(course_id)
            JOIN course_memberships m ON m.offering_id=e.offering_id AND m.user_id=e.owner_id
            WHERE e.owner_id=%s AND e.active ORDER BY cc.course_code''', (user,)).fetchall()

@app.get('/rag/{offering}/resources')
def resources(offering: int, user: int = Depends(scope)):
    with connection() as conn:
        # Owner-scoped snapshot, available after sync without resending a token.
        return conn.execute('''SELECT resource_id,title,resource_type,updated_at,sync_status FROM course_resources
            WHERE offering_id=%s AND owner_id=%s ORDER BY updated_at DESC''', (offering,user)).fetchall()

@app.post('/rag/{offering}/ingest')
def upload(offering: int, body: Upload, user: int = Depends(scope)):
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(400, 'Invalid base64 document') from None
    if len(data) > settings.max_bytes:
        raise HTTPException(413, 'Maximum file size is 15 MiB')
    return ingest(user, offering, 'upload:' + body.filename, body.title, 'upload', parse(data, body.filename))

@app.delete('/rag/{offering}/resources/{resource}')
def delete(offering: int, resource: UUID, user: int = Depends(scope)):
    with connection() as conn:
        row = conn.execute('DELETE FROM course_resources WHERE resource_id=%s AND offering_id=%s AND owner_id=%s RETURNING resource_id',
                           (resource,offering,user)).fetchone()
        if not row:
            raise HTTPException(404, 'Resource not found')
    return {'deleted': True}

@app.get('/rag/{offering}/jobs/{job}')
def job_status(offering: int, job: UUID, user: int = Depends(scope)):
    with connection() as conn:
        row = conn.execute('SELECT * FROM resource_ingestion_jobs WHERE job_id=%s AND offering_id=%s AND owner_id=%s', (job,offering,user)).fetchone()
        if not row:
            raise HTTPException(404, 'Job not found')
        return row

@app.post('/rag/{offering}/canvas/sync')
def canvas_sync(offering: int, body: Sync, user: int = Depends(scope)):
    return sync(user,offering,body.canvas_course_id,body.canvas_token)


def route(question):
    factual = bool(re.search(r'\b(due|deadlines?|grades?|scores?|feedback|submissions?|marks?|performance|assignments?|homeworks?)\b', question.lower()))
    factual = factual or bool(re.search(r'\bwhen\b.*\b(homework|assignment|exam|quiz)\b', question.lower()))
    semantic = bool(re.search(r'\b(explain|study|review|understand|concept|approach|why)\b', question.lower()))
    return 'mixed' if factual and semantic else 'structured' if factual else 'semantic'

@app.post('/rag/{offering}/query')
def query(offering: int, body: Query, user: int = Depends(scope)):
    kind = route(body.question)
    logger.info('Assistant query started offering=%d user=%d route=%s provider=%s',
                offering, user, kind, settings.provider)
    with connection() as conn:
        records = conn.execute('SELECT * FROM course_resources WHERE owner_id=%s AND offering_id=%s', (user,offering)).fetchall()
    cached = workspace.cached_records(user,offering)
    with connection() as conn:
        managed = conn.execute('SELECT canvas_course_id FROM canvas_courses WHERE offering_id=%s', (offering,)).fetchone()
    permitted = []
    canvas = Canvas(body.canvas_token) if body.canvas_token and not managed else None
    for record in records:
        if record['canvas_course_id'] is None or (managed and record['canvas_course_id'] == managed['canvas_course_id']):
            permitted.append(record['resource_id'])
        elif canvas and (body.canvas_course_id is None or record['canvas_course_id'] == body.canvas_course_id) and canvas.visible(record):
            permitted.append(record['resource_id'])
    import json
    facts = [json.dumps(x,ensure_ascii=False) for x in cached['assignments']] if kind != 'semantic' else []
    if kind != 'semantic' and cached['grades']:
        facts.append(json.dumps({'course_grades':cached['grades']}))
    with connection() as conn:
        from .auth import authorize
        authorize(conn,user,offering)
        sources = retrieve(conn,user,offering,body.question,permitted)
    available = bool(sources or facts)
    mode = settings.provider if available else 'no_evidence'
    if available:
        if provider_configured():
            answer = generate(body.question,sources,facts)
        else:
            answer = 'AI generation is not configured, but your synced text is available.\n\n' + evidence_preview(sources,facts)
            mode = 'local'
    elif permitted:
        answer = ('Materials are indexed for this course, but no passages matched this question. '
                  'Try a specific topic or ask “list the topics in this course” to inspect the saved materials.')
    else:
        answer = 'No accessible materials are indexed for this course yet. Sync materials and check the report for failed downloads.'
    return {'answer': answer, 'sources': [{**s, 'resource_id': str(s['resource_id'])} for s in sources],
            'route': kind, 'mode': mode,
            'evidence_status': 'available' if available else 'missing', 'last_synced_at': cached['last_synced_at']}

@app.on_event('startup')
def startup():
    import psycopg
    for attempt in range(60):
        try:
            with connection() as conn:
                conn.execute("UPDATE canvas_sync_jobs SET status='failed',error='Service restarted; retry sync with your token.',completed_at=now() WHERE status IN ('queued','running')")
            break
        except (psycopg.errors.UndefinedTable, psycopg.OperationalError):
            if attempt == 59: raise
            time.sleep(1)
    logger.info('RAG service started provider=%s model_url_configured=%s canvas_configured=%s',
                settings.provider, bool(settings.model_url), bool(settings.canvas_url))

@app.on_event('shutdown')
def shutdown():
    logger.info('RAG service shutting down')

@app.middleware('http')
async def http_logging(request, call_next):
    started = time.monotonic()
    try:
        response = await call_next(request)
        logger.info('HTTP request completed method=%s path=%s status=%s duration_ms=%d',
                    request.method, request.url.path, response.status_code,
                    round((time.monotonic() - started) * 1000))
        return response
    except Exception:
        logger.exception('HTTP request failed method=%s path=%s duration_ms=%d',
                         request.method, request.url.path,
                         round((time.monotonic() - started) * 1000))
        raise
