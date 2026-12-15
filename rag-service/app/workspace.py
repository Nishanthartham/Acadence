"""Owner-scoped Canvas snapshots. No credentials are written to the database."""
import hashlib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4
from urllib.parse import quote, urlparse
from bs4 import BeautifulSoup
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from .canvas import Canvas, plain
from .config import settings
from .db import connection
from .documents import parse
from .models import model_id
from .store import ingest

logger = logging.getLogger(__name__)
workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='canvas-sync')


def active_user(conn, user):
    if not conn.execute("SELECT 1 FROM users WHERE user_id=%s AND account_status='ACTIVE'", (user,)).fetchone():
        raise HTTPException(403, 'Active Acadence account required')


def start_sync(user, token):
    with connection() as conn:
        active_user(conn, user)
        conn.execute('SELECT pg_advisory_xact_lock(%s)', (user,))
        existing = conn.execute("SELECT job_id,status FROM canvas_sync_jobs WHERE owner_id=%s AND status IN ('queued','running')", (user,)).fetchone()
        if existing:
            return existing
        job = uuid4()
        conn.execute("INSERT INTO canvas_sync_jobs(job_id,owner_id,status) VALUES(%s,%s,'queued')", (job,user))
    workers.submit(run_job, job, user, token)
    return {'job_id': job, 'status': 'queued'}


def job_status(user, job):
    with connection() as conn:
        active_user(conn, user)
        row = conn.execute('SELECT * FROM canvas_sync_jobs WHERE job_id=%s AND owner_id=%s', (job,user)).fetchone()
    if not row:
        raise HTTPException(404, 'Sync job not found')
    return row


def progress(job, text):
    if job:
        with connection() as conn:
            conn.execute("UPDATE canvas_sync_jobs SET status='running',progress=%s WHERE job_id=%s", (text,job))


def run_job(job, user, token):
    try:
        result = sync_all(user, token, job)
        status = 'partial' if result['errors'] else 'completed'
        with connection() as conn:
            conn.execute('UPDATE canvas_sync_jobs SET status=%s,progress=%s,result=%s,completed_at=now() WHERE job_id=%s',
                         (status,'Sync completed with issues' if result['errors'] else 'Sync completed',Jsonb(result),job))
    except Exception as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else 'Sync failed. Check service availability and retry.'
        logger.warning('Canvas sync failed job=%s error_type=%s', job, type(exc).__name__)
        with connection() as conn:
            conn.execute("UPDATE canvas_sync_jobs SET status='failed',error=%s,progress='Sync failed',completed_at=now() WHERE job_id=%s", (str(detail),job))


def bind_account(user, canvas):
    canvas_user = int(canvas.get('users/self/profile').json()['id'])
    with connection() as conn:
        active_user(conn,user)
        conn.execute('INSERT INTO canvas_accounts(owner_id,origin,canvas_user_id) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',
                     (user,settings.canvas_url,canvas_user))
        saved = conn.execute('SELECT canvas_user_id FROM canvas_accounts WHERE owner_id=%s AND origin=%s', (user,settings.canvas_url)).fetchone()
        if saved['canvas_user_id'] != canvas_user:
            raise HTTPException(409, 'This Acadence account is linked to a different Canvas user. Use your original Canvas account token.')


def ensure_course(user, obj):
    cid = int(obj['id'])
    term = obj.get('term') or {}
    term_name = term.get('name') or 'Canvas term'
    year_match = re.search(r'\b(20\d{2})\b', term_name)
    year = int(year_match[1]) if year_match else datetime.now(timezone.utc).year
    semester = 'SPRING' if re.search('spring|winter',term_name,re.I) else 'SUMMER' if re.search('summer',term_name,re.I) else 'FALL'
    code = obj.get('course_code') or f'Canvas {cid}'
    name = obj.get('name') or code
    # Internal course code fits the legacy schema and cannot collide across origins.
    internal = 'CV-' + hashlib.sha256(f'{settings.canvas_url}:{cid}'.encode()).hexdigest()[:24]
    with connection() as conn:
        active_user(conn,user)
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (f'canvas-course:{settings.canvas_url}:{cid}',))
        course = conn.execute('''INSERT INTO courses(course_code,course_name,created_at,updated_at)
            VALUES(%s,%s,now(),now()) ON CONFLICT(course_code) DO UPDATE SET course_name=excluded.course_name,
            updated_at=CASE WHEN courses.course_name IS DISTINCT FROM excluded.course_name THEN now() ELSE courses.updated_at END RETURNING course_id''', (internal,name[:255])).fetchone()['course_id']
        mapping = conn.execute('SELECT offering_id FROM canvas_courses WHERE origin=%s AND canvas_course_id=%s', (settings.canvas_url,cid)).fetchone()
        if mapping:
            offering = mapping['offering_id']
        else:
            offering = conn.execute('''INSERT INTO course_offerings(course_id,semester,year,section) VALUES(%s,%s,%s,'Canvas') RETURNING offering_id''', (course,semester,year)).fetchone()['offering_id']
        conn.execute('''INSERT INTO canvas_courses(origin,canvas_course_id,offering_id,course_code,term_name)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT(origin,canvas_course_id) DO UPDATE SET course_code=excluded.course_code,term_name=excluded.term_name''',
                     (settings.canvas_url,cid,offering,code,term_name))
        # Sync grants only read/student workspace privileges, never instructor/admin roles.
        conn.execute("INSERT INTO course_memberships(user_id,offering_id,role,joined_at) VALUES(%s,%s,'STUDENT',now()) ON CONFLICT DO NOTHING", (user,offering))
        grades = [{k:e.get(k) for k in ('type','computed_current_score','computed_final_score','computed_current_grade','computed_final_grade')} for e in obj.get('enrollments',[]) if e.get('type') == 'student']
        conn.execute('''INSERT INTO canvas_enrollments(owner_id,offering_id,grades) VALUES(%s,%s,%s)
            ON CONFLICT(owner_id,offering_id) DO UPDATE SET active=true,grades=excluded.grades
            WHERE NOT canvas_enrollments.active OR canvas_enrollments.grades IS DISTINCT FROM excluded.grades''', (user,offering,Jsonb(grades)))
    return offering


def sync_all(user, token, job=None):
    canvas = Canvas(token)
    progress(job,'Checking Canvas account and discovering active courses')
    bind_account(user,canvas)
    # Fully collect all pages before reconciling enrollments; a failed page must not hide courses.
    courses = [c for c in canvas.items('courses', {'enrollment_type':'student','enrollment_state':'active',
        'state[]':'available','include[]':['term','syllabus_body','total_scores','concluded']})
        if not c.get('concluded') and c.get('workflow_state','available') == 'available' and not c.get('access_restricted_by_date')]
    result = {'courses':len(courses),'updated':0,'unchanged':0,'assignments':0,'errors':[],'skipped':[]}
    offerings = []
    for index, course in enumerate(courses):
        progress(job,f'Syncing course {index+1} of {len(courses)}: {course.get("name",course["id"])}')
        offering = ensure_course(user,course)
        offerings.append(offering)
        report = sync_course(user,offering,course,canvas)
        for key in ('updated','unchanged','assignments'):
            result[key] += report[key]
        for key in ('errors','skipped'):
            result[key].extend({'course_id':course['id'],**item} for item in report[key])
        if not report['errors']:
            with connection() as conn:
                conn.execute('UPDATE canvas_enrollments SET last_synced_at=now() WHERE owner_id=%s AND offering_id=%s', (user,offering))
    with connection() as conn:
        conn.execute('''UPDATE canvas_enrollments e SET active=false FROM canvas_courses c
            WHERE e.offering_id=c.offering_id AND e.owner_id=%s AND c.origin=%s AND NOT(e.offering_id=ANY(%s::bigint[])) AND e.active''',
                     (user,settings.canvas_url,offerings))
    return result


def rich_text(html):
    soup = BeautifulSoup(html or '', 'html.parser')
    links = [f"{a.get_text(' ',strip=True)}: {a['href']}" for a in soup.select('a[href]') if a['href'].startswith(('https://','/courses/'))]
    return soup.get_text(' ',strip=True) + ('\nReferences:\n'+'\n'.join(links) if links else '')


def sync_course(user, offering, course, canvas):
    cid = int(course['id'])
    report = {'updated':0,'unchanged':0,'assignments':0,'errors':[],'skipped':[]}
    seen = {}
    linked_files, linked_pages = set(),set()
    submission_files = {}
    def links(html):
        for a in BeautifulSoup(html or '', 'html.parser').select('a[href]'):
            parsed=urlparse(a['href'])
            if parsed.netloc and parsed.netloc != urlparse(settings.canvas_url).netloc:
                continue
            match=re.search(rf'/(?:api/v1/)?courses/{cid}/files/(\d+)',parsed.path)
            if match: linked_files.add(match[1])
            match=re.search(rf'/(?:api/v1/)?courses/{cid}/pages/([^/]+)',parsed.path)
            if match: linked_pages.add(match[1])
    def save(kind, rid, title, pages, updated=None, url=None):
        key=f'{settings.canvas_url}:{cid}:{kind}:{rid}'
        seen.setdefault(kind,[]).append(key)
        if not any(text.strip() for _,text in pages):
            report['skipped'].append({'resource':str(rid),'reason':'No searchable text'})
            with connection() as conn:
                conn.execute('DELETE FROM course_resources WHERE owner_id=%s AND offering_id=%s AND source_key=%s', (user,offering,key))
            return
        result=ingest(user,offering,key,title,kind,pages,url or f'{settings.canvas_url}/courses/{cid}',cid,str(rid),updated)
        report['unchanged' if result.get('unchanged') else 'updated']+=1
    def failure(category, exc):
        report['errors'].append({'category':category,'detail':str(exc.detail) if isinstance(exc,HTTPException) else 'Could not sync this category; retry.'})
    def prune(kind):
        with connection() as conn:
            conn.execute('''DELETE FROM course_resources WHERE owner_id=%s AND offering_id=%s AND canvas_course_id=%s
                AND resource_type=%s AND NOT(source_key=ANY(%s::text[]))''', (user,offering,cid,kind,seen.get(kind,[])))
    try:
        links(course.get('syllabus_body'))
        if course.get('syllabus_body'):
            save('canvas_syllabus','syllabus','Course syllabus and textbook references',[(1,rich_text(course['syllabus_body']))],course.get('updated_at'))
        prune('canvas_syllabus')
    except Exception as exc: failure('syllabus',exc)
    try:
        assignments=list(canvas.items(f'courses/{cid}/assignments',{'include[]':'submission'}))
        ids=[]; assignments_failed=False
        for assignment in assignments:
            if assignment.get('published') is False or assignment.get('locked_for_user'):
                continue
            try:
                aid=int(assignment['id']); ids.append(aid)
                submission=canvas.get(f'courses/{cid}/assignments/{aid}/submissions/self',{'include[]':'submission_comments'}).json()
                if submission.get('grade_matches_current_submission') is False:
                    submission['grade_note']='Grade may refer to a previous submission.'
                # Store only this user's visible fields; no teacher-only or other-user submissions.
                data={k:assignment.get(k) for k in ('id','name','description','due_at','points_possible','html_url','submission_types','updated_at')}
                data['description']=rich_text(data['description'])
                data['submission']={k:submission.get(k) for k in ('score','grade','workflow_state','submitted_at','late','missing','body','grade_note','graded_at')}
                data['submission']['body']=plain(submission.get('body'))
                data['comments']=[{k:c.get(k) for k in ('id','author_name','comment','created_at')} for c in submission.get('submission_comments',[]) if c.get('comment')]
                attachments=list(submission.get('attachments') or [])
                for comment in submission.get('submission_comments',[]):
                    attachments.extend(comment.get('attachments') or [])
                data['attachments']=[{'id':f.get('id'),'filename':f.get('display_name') or f.get('filename')} for f in attachments]
                for attachment in attachments:
                    if attachment.get('id') and attachment.get('url'):
                        submission_files[str(attachment['id'])]=attachment
                links(assignment.get('description'))
                with connection() as conn:
                    conn.execute('''INSERT INTO canvas_assignments(owner_id,offering_id,assignment_id,data) VALUES(%s,%s,%s,%s)
                        ON CONFLICT(owner_id,offering_id,assignment_id) DO UPDATE SET data=excluded.data,updated_at=now()
                        WHERE canvas_assignments.data IS DISTINCT FROM excluded.data''', (user,offering,aid,Jsonb(data)))
                report['assignments']+=1
                save('canvas_assignment',aid,assignment['name'],[(1,json.dumps(data,ensure_ascii=False))],assignment.get('updated_at'),assignment.get('html_url'))
            except Exception as exc:
                assignments_failed=True; failure(f'assignment {assignment.get("id")}',exc)
        if not assignments_failed:
            with connection() as conn:
                conn.execute('DELETE FROM canvas_assignments WHERE owner_id=%s AND offering_id=%s AND NOT(assignment_id=ANY(%s::bigint[]))', (user,offering,ids))
            prune('canvas_assignment')

    except Exception as exc: failure('assignments and feedback',exc)
    try:
        for module in canvas.items(f'courses/{cid}/modules'):
            lines=[module['name']]
            for item in canvas.items(f'courses/{cid}/modules/{module["id"]}/items'):
                if item.get('published') is False: continue
                lines.append(f"{item.get('title','')} {item.get('external_url') or item.get('html_url') or ''}")
                if item.get('type')=='File': linked_files.add(str(item['content_id']))
                if item.get('type')=='Page': linked_pages.add(item['page_url'])
            save('canvas_module',module['id'],module['name'],[(1,'\n'.join(lines))])
        prune('canvas_module')
    except Exception as exc: failure('modules and references',exc)
    try:
        pages={str(p['url']):p for p in canvas.items(f'courses/{cid}/pages')}
        pages.update({p:{} for p in linked_pages if p not in pages})
        pages_failed=False
        for slug,summary in pages.items():
            if summary.get('published') is False or summary.get('locked_for_user'): continue
            try:
                page=canvas.get(f'courses/{cid}/pages/{quote(slug,safe="")}').json()
                # Missing locked_for_user is not evidence of a lock; Canvas often omits it.
                if page.get('published') is False or page.get('locked_for_user') or page.get('hidden_for_user'): continue
                links(page.get('body'))
                save('canvas_page',slug,page.get('title',slug),[(1,rich_text(page.get('body')))],page.get('updated_at'),f'{settings.canvas_url}/courses/{cid}/pages/{quote(slug,safe="")}')
            except Exception as exc:
                pages_failed=True; failure(f'page {slug}',exc)
        if not pages_failed: prune('canvas_page')
    except Exception as exc: failure('pages',exc)
    try:
        files={str(f['id']):f for f in canvas.items(f'courses/{cid}/files')}
        files.update(submission_files)
        for fid in linked_files-files.keys():
            files[fid]=canvas.get(f'courses/{cid}/files/{fid}').json()
        failed=False
        for fid,obj in files.items():
            if obj.get('locked_for_user') or obj.get('hidden_for_user'): continue
            name=obj.get('display_name') or obj.get('filename') or fid
            if not name.lower().endswith(('.pdf','.pptx','.txt','.md','.html','.htm','.docx')):
                report['skipped'].append({'resource':name,'reason':'Unsupported file type (audio and legacy PPT are not indexed)'})
                continue
            key=f'{settings.canvas_url}:{cid}:canvas_file:{fid}'
            seen.setdefault('canvas_file',[]).append(key)
            try:
                with connection() as conn:
                    old=conn.execute('SELECT source_updated_at,embedding_model FROM course_resources WHERE owner_id=%s AND offering_id=%s AND source_key=%s', (user,offering,key)).fetchone()
                if old and obj.get('updated_at') and old['source_updated_at']==obj['updated_at'] and old['embedding_model']==model_id():
                    report['unchanged']+=1; continue
                save('canvas_file',fid,name,parse(canvas.download(obj['url']),name),obj.get('updated_at'),f'{settings.canvas_url}/courses/{cid}/files/{fid}')
            except Exception as exc:
                failed=True; failure(f'file {fid}',exc)
        if not failed: prune('canvas_file')
    except Exception as exc: failure('files',exc)
    return report


def cached_records(user,offering):
    with connection() as conn:
        from .auth import authorize
        authorize(conn,user,offering)
        enrollment=conn.execute('SELECT grades,last_synced_at FROM canvas_enrollments WHERE owner_id=%s AND offering_id=%s AND active', (user,offering)).fetchone()
        rows=conn.execute('SELECT data FROM canvas_assignments WHERE owner_id=%s AND offering_id=%s ORDER BY data->>\'due_at\' NULLS LAST,assignment_id', (user,offering)).fetchall()
    return {'assignments':[r['data'] for r in rows], 'grades':enrollment['grades'] if enrollment else [], 'last_synced_at':enrollment['last_synced_at'] if enrollment else None}
