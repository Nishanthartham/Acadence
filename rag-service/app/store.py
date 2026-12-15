import hashlib
import json
import re
from uuid import uuid4
from fastapi import HTTPException
from .db import connection
from .documents import chunks
from .models import embed, model_id
from .auth import authorize


def ingest(user, offering, source_key, title, kind, pages, source_url=None, canvas_course=None, canvas_id=None, source_updated=None):
    digest = hashlib.sha256(json.dumps(pages, ensure_ascii=False).encode()).hexdigest()
    job = uuid4()
    with connection() as conn:
        authorize(conn, user, offering)
        conn.execute('INSERT INTO resource_ingestion_jobs(job_id,offering_id,owner_id,status) VALUES(%s,%s,%s,%s)',
                     (job, offering, user, 'running'))
    try:
        with connection() as conn:
            authorize(conn, user, offering)
            conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (f'{user}:{offering}:{source_key}',))
            existing = conn.execute('SELECT resource_id,content_hash,embedding_model FROM course_resources WHERE owner_id=%s AND offering_id=%s AND source_key=%s', (user,offering,source_key)).fetchone()
            if existing and existing['content_hash'] == digest and existing['embedding_model'] == model_id():
                conn.execute('UPDATE course_resources SET title=%s,source_updated_at=%s,source_url=%s,updated_at=now() WHERE resource_id=%s AND (title,source_updated_at,source_url) IS DISTINCT FROM (%s,%s,%s)', (title,source_updated,source_url,existing['resource_id'],title,source_updated,source_url))
                conn.execute("UPDATE resource_ingestion_jobs SET status='completed',resource_id=%s,completed_at=now() WHERE job_id=%s", (existing['resource_id'],job))
                return {'resource_id': str(existing['resource_id']), 'job_id': str(job), 'unchanged': True}
        passages = chunks(pages)
        if not passages:
            raise HTTPException(422, 'No searchable text')
        vectors = embed([p['content'] for p in passages])
        with connection() as conn:
            authorize(conn, user, offering)
            # Serialize updates of the same logical resource, including first insertion.
            conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (f'{user}:{offering}:{source_key}',))
            resource = conn.execute('''INSERT INTO course_resources(resource_id,offering_id,owner_id,source_key,
                title,resource_type,source_url,canvas_course_id,canvas_resource_id,source_updated_at,content_hash,embedding_model,sync_status)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'completed')
                ON CONFLICT(offering_id,owner_id,source_key) DO UPDATE SET title=excluded.title,
                source_updated_at=excluded.source_updated_at,source_url=excluded.source_url,content_hash=excluded.content_hash,embedding_model=excluded.embedding_model,
                sync_status='completed',updated_at=now() RETURNING resource_id''',
                (uuid4(), offering, user, source_key, title, kind, source_url, canvas_course, canvas_id, source_updated, digest, model_id())).fetchone()['resource_id']
            conn.execute('DELETE FROM resource_chunks WHERE resource_id=%s', (resource,))
            with conn.cursor() as cursor:
                cursor.executemany('''INSERT INTO resource_chunks(chunk_id,resource_id,chunk_index,content,embedding,page_number)
                    VALUES(%s,%s,%s,%s,%s::vector,%s)''',
                    [(uuid4(), resource, i, p['content'], json.dumps(v), p['page']) for i, (p, v) in enumerate(zip(passages, vectors))])
            conn.execute("UPDATE resource_ingestion_jobs SET status='completed',resource_id=%s,completed_at=now() WHERE job_id=%s", (resource, job))
        return {'resource_id': str(resource), 'job_id': str(job), 'chunks': len(passages)}
    except Exception:
        with connection() as conn:
            conn.execute("UPDATE resource_ingestion_jobs SET status='failed',error_message='Ingestion failed; retry upload or sync',completed_at=now() WHERE job_id=%s", (job,))
        raise


def is_overview(question):
    return bool(re.search(
        r'\b(summarize|summary|overview)\b|what should i (?:review|study)|'
        r'\b(?:list|show|what|which|outline)\b.*\b(?:topics?|materials?|contents?|syllabus|modules?)\b|'
        r'\b(?:topics?|materials?)\b.*\b(?:course|class|covered|synced)\b', question, re.I))


def retrieve(conn, user, offering, question, permitted):
    if not permitted:
        return []
    scope = (user,offering,permitted)
    # Text is still usable when the configured embedding model changes. Never
    # compare vectors from different models/dimensions, or rewrite stored vectors.
    if is_overview(question):
        return conn.execute('''WITH candidates AS (
            SELECT ch.resource_id,ch.chunk_index,ch.content,ch.page_number AS page,r.title,r.source_url,
                row_number() OVER(PARTITION BY r.resource_id ORDER BY ch.chunk_index) AS position,
                CASE r.resource_type WHEN 'canvas_syllabus' THEN 0 WHEN 'canvas_module' THEN 1
                    WHEN 'canvas_file' THEN 2 WHEN 'canvas_page' THEN 3 ELSE 4 END AS priority
            FROM resource_chunks ch JOIN course_resources r USING(resource_id)
            WHERE r.owner_id=%s AND r.offering_id=%s AND r.resource_id=ANY(%s) AND r.sync_status='completed')
            SELECT resource_id,chunk_index,content,page,title,source_url,0.0 AS similarity
            FROM candidates ORDER BY position,priority,title,resource_id LIMIT 20''',scope).fetchall()
    words = re.findall(r'[a-zA-Z0-9]+',question.lower())
    terms = ' | '.join(dict.fromkeys(w for w in words if w not in {
        'what','which','how','why','is','are','the','a','an','this','that','of','in','on','for','to','and',
        'my','me','please','explain','tell','about','course','class','can','you','i'})) or 'acadenceemptyquery'
    lexical = conn.execute('''SELECT ch.resource_id,ch.chunk_index,ch.content,ch.page_number AS page,r.title,r.source_url,
            ts_rank_cd(to_tsvector('english',r.title || ' ' || ch.content),to_tsquery('english',%s)) AS similarity
        FROM resource_chunks ch JOIN course_resources r USING(resource_id)
        WHERE r.owner_id=%s AND r.offering_id=%s AND r.resource_id=ANY(%s) AND r.sync_status='completed'
          AND to_tsvector('english',r.title || ' ' || ch.content) @@ to_tsquery('english',%s)
        ORDER BY similarity DESC,r.resource_id,ch.chunk_index LIMIT 6''',(terms,*scope,terms)).fetchall()
    compatible = conn.execute('''SELECT 1 FROM course_resources r JOIN resource_chunks ch USING(resource_id)
        WHERE r.owner_id=%s AND r.offering_id=%s AND r.resource_id=ANY(%s)
          AND r.embedding_model=%s AND r.sync_status='completed' LIMIT 1''',(*scope,model_id())).fetchone()
    if not compatible:
        return lexical
    from .models import provider_configured
    if not provider_configured():
        return lexical
    try:
        vector = json.dumps(embed([question])[0])
    except HTTPException:
        if lexical:
            return lexical
        raise
    rows = conn.execute('''WITH allowed AS MATERIALIZED (
        SELECT ch.*,r.title,r.source_url FROM resource_chunks ch JOIN course_resources r USING(resource_id)
        WHERE r.owner_id=%s AND r.offering_id=%s AND r.resource_id=ANY(%s)
          AND r.embedding_model=%s AND r.sync_status='completed')
        SELECT resource_id,chunk_index,content,page_number AS page,title,source_url,
          1-(embedding <=> %s::vector) AS similarity
        FROM allowed ORDER BY embedding <=> %s::vector LIMIT 6''',
        (*scope,model_id(),vector,vector)).fetchall()
    matches = [r for r in rows if r['similarity'] >= (0.12 if model_id().startswith('local') else 0.2)]
    # Rank fusion keeps keyword hits rather than discarding them using a cosine cutoff.
    combined = {}
    for group in (matches,lexical):
        for rank,row in enumerate(group):
            key=(row['resource_id'],row['chunk_index'])
            previous=combined.get(key,(row,0))
            combined[key]=(row,previous[1]+1/(60+rank))
    return [row for row,score in sorted(combined.values(),key=lambda item:item[1],reverse=True)[:6]]
