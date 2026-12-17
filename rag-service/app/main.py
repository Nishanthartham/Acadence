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
from .evidence import READING, preview
from .store import ingest, retrieve, temporal
from .records import route, lookup, now_local
from .models import generate, provider_configured, evidence_preview, UNGROUNDED
from .canvas import Canvas, sync
from . import workspace

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(title="Acadence RAG", version="1.0.0")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Upload(Input):
    title: str = Field(min_length=1, max_length=255)
    filename: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\]+\.(?i:pdf|pptx)$")
    content_base64: str = Field(max_length=21_000_000)


class Query(Input):
    question: str = Field(min_length=1, max_length=4000)
    canvas_token: str | None = Field(default=None, max_length=4096)
    canvas_course_id: int | None = Field(default=None, gt=0)

    @field_validator("question")
    @classmethod
    def nonblank_question(cls, value):
        if not value.strip():
            raise ValueError("Question must contain text")
        return value.strip()


class WorkspaceSync(Input):
    canvas_token: str = Field(min_length=1, max_length=4096)


class Sync(Input):
    canvas_course_id: int = Field(gt=0)
    canvas_token: str = Field(min_length=1, max_length=4096)


@app.get("/health")
def health():
    return {"status": "UP", "mode": settings.provider}


@app.get("/rag/canvas/instance")
def canvas_instance(user: int = Depends(identity)):
    from urllib.parse import urlparse

    parsed = urlparse(settings.canvas_url)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme == "https" and parsed.netloc else None
    return {"origin": origin}


@app.post("/rag/canvas/sync", status_code=202)
def sync_workspace(body: WorkspaceSync, user: int = Depends(identity)):
    return workspace.start_sync(user, body.canvas_token.strip())


@app.get("/rag/canvas/jobs/{job}")
def sync_job(job: UUID, user: int = Depends(identity)):
    return workspace.job_status(user, job)


@app.get("/rag/{offering}/records")
def records(offering: int, user: int = Depends(scope)):
    return workspace.cached_records(user, offering)


@app.get("/rag/offerings")
def offerings(user: int = Depends(identity)):
    with connection() as conn:
        workspace.active_user(conn, user)
        return conn.execute(
            """SELECT o.offering_id,cc.course_code,c.course_name,o.semester,o.year,o.section,m.role,
            cc.canvas_course_id,cc.origin AS canvas_origin,cc.term_name,e.last_synced_at
            FROM canvas_enrollments e JOIN canvas_courses cc USING(offering_id)
            JOIN course_offerings o USING(offering_id) JOIN courses c USING(course_id)
            JOIN course_memberships m ON m.offering_id=e.offering_id AND m.user_id=e.owner_id
            WHERE e.owner_id=%s AND e.active ORDER BY cc.course_code""",
            (user,),
        ).fetchall()


@app.get("/rag/{offering}/resources")
def resources(offering: int, user: int = Depends(scope)):
    with connection() as conn:
        # Owner-scoped snapshot, available after sync without resending a token.
        return conn.execute(
            """SELECT resource_id,title,resource_type,updated_at,sync_status FROM course_resources
            WHERE offering_id=%s AND owner_id=%s ORDER BY updated_at DESC""",
            (offering, user),
        ).fetchall()


@app.post("/rag/{offering}/ingest")
def upload(offering: int, body: Upload, user: int = Depends(scope)):
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(400, "Invalid base64 document") from None
    if len(data) > settings.max_bytes:
        raise HTTPException(413, "Maximum file size is 15 MiB")
    return ingest(user, offering, "upload:" + body.filename, body.title, "upload", parse(data, body.filename))


@app.delete("/rag/{offering}/resources/{resource}")
def delete(offering: int, resource: UUID, user: int = Depends(scope)):
    with connection() as conn:
        row = conn.execute(
            "DELETE FROM course_resources WHERE resource_id=%s AND offering_id=%s AND owner_id=%s RETURNING resource_id",
            (resource, offering, user),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Resource not found")
    return {"deleted": True}


@app.get("/rag/{offering}/jobs/{job}")
def job_status(offering: int, job: UUID, user: int = Depends(scope)):
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM resource_ingestion_jobs WHERE job_id=%s AND offering_id=%s AND owner_id=%s",
            (job, offering, user),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
        return row


@app.post("/rag/{offering}/canvas/sync")
def canvas_sync(offering: int, body: Sync, user: int = Depends(scope)):
    with connection() as conn:
        managed = conn.execute("SELECT 1 FROM canvas_courses WHERE offering_id=%s", (offering,)).fetchone()
    if managed:
        raise HTTPException(409, "Use workspace sync for linked Canvas courses.")
    return sync(user, offering, body.canvas_course_id, body.canvas_token)


def refusal(q, managed):
    if re.search("grade|score|submission|feedback|points", q, re.I) and re.search(
        r"\b(?:someone else|another student|other students?|classmate|their|his|her)\b|\w+['’]s (?:grades?|scores?)",
        q,
        re.I,
    ):
        return "I can only show your own academic records."
    if re.search(r"\b(?:that|it|this) (?:further|again|in more detail)\b", q, re.I):
        return "Please name the topic or lecture you want me to explain."
    code = re.search(r"\b([a-zA-Z]{2,8})[ -]?(\d{4})\b", q)
    if (
        code
        and managed
        and code[1].lower() not in ("lecture", "homework", "exam", "fall", "spring", "summer")
    ):
        if "".join(code.groups()).lower() not in re.sub(r"\W", "", managed["course_code"]).lower():
            return "That course does not match the selected enrollment. Select the matching synced course."
    if managed and re.search(r"\b(?:grade|score) in ", q, re.I) and not code:
        name = re.split(r"\b(?:grade|score) in ", q, flags=re.I)[-1].strip(" ?.").lower()
        if name not in ("this course", "this class") and name not in managed["course_name"].lower():
            return "I cannot match that course name to the selected enrollment."
    return None


@app.post("/rag/{offering}/query")
def query(offering: int, body: Query, user: int = Depends(scope)):
    from .auth import authorize

    q = body.question
    kind = route(q)
    now = now_local()
    with connection() as conn:
        authorize(conn, user, offering)
        managed = conn.execute(
            """SELECT cc.canvas_course_id,cc.course_code,c.course_name,e.last_synced_at
            FROM canvas_courses cc JOIN course_offerings o USING(offering_id) JOIN courses c USING(course_id)
            JOIN canvas_enrollments e USING(offering_id) WHERE cc.offering_id=%s AND e.owner_id=%s AND e.active""",
            (offering, user),
        ).fetchone()
    last = managed["last_synced_at"] if managed else None
    trace = {"embedding": "not needed", "intent": kind, "offering": offering, "question": q}

    def result(answer, mode="no_evidence", sources=()):
        response = {
            "answer": answer,
            "sources": list(sources),
            "mode": mode,
            "route": kind,
            "evidence_status": "missing" if mode == "no_evidence" else "available",
            "last_synced_at": last,
        }
        if settings.diagnostics:
            response["diagnostics"] = trace
        return response

    blocked = refusal(q, managed)
    if blocked:
        trace["method"] = "scope or clarification guard"
        return result(blocked)
    if managed and body.canvas_course_id and body.canvas_course_id != managed["canvas_course_id"]:
        raise HTTPException(403, "Course mismatch")
    facts, extra = [], ""
    if kind != "semantic":
        trace["method"] = "owner-scoped Canvas SQL"
        facts, extra = lookup(user, offering, q, now)
        if not facts:
            return result(
                "No matching academic records in this snapshot. Check sync status and submission availability."
            )
        if kind == "structured":
            return result("\n".join(facts), "postgres")
    with connection() as conn:
        records = conn.execute(
            """SELECT * FROM course_resources WHERE owner_id=%s AND offering_id=%s
            AND sync_status='completed'""",
            (user, offering),
        ).fetchall()
    canvas = Canvas(body.canvas_token) if body.canvas_token and not managed else None
    permitted = []
    for record in records:
        cid = record["canvas_course_id"]
        if cid is None or (managed and cid == managed["canvas_course_id"]):
            permitted.append(record["resource_id"])
        elif canvas and body.canvas_course_id in (None, cid) and canvas.visible(record):
            permitted.append(record["resource_id"])
    trace["indexed_resources"] = len(permitted)
    start = time.monotonic()
    with connection() as conn:
        authorize(conn, user, offering)
        sources = retrieve(
            conn, user, offering, q + " " + extra if extra else q, permitted, trace=trace, today=now.date()
        )
    if kind == "mixed":
        trace["method"] = "owner-scoped Canvas SQL + " + trace.get("method", "retrieval")
    trace["retrieval_ms"] = round((time.monotonic() - start) * 1000, 2)
    trace["retrieved"] = len(sources)
    if settings.diagnostics:
        trace["passages"] = sources
    prefix = "\n".join(facts) + "\n" if facts else ""
    if sources and sources[0].get("exam_date"):
        prefix += f"Scheduled exam {sources[0]['exam_date']}.\n"
    if temporal(q) and (not sources or sources[0].get("lecture_date")):
        if not sources:
            return result(
                prefix
                + f"No dated lecture evidence for this request as of {now:%Y-%m-%d %Z}. A dated schedule or lecture recap is needed."
            )
        prefix += f"Course date {sources[0]['lecture_date']}. "
        if not all(s["confirmed"] for s in sources):
            prefix += "Scheduled or dated material only. What was actually taught is unconfirmed.\n"
    if not sources:
        if permitted:
            return result(
                prefix
                + "Materials are indexed for this course, but no passages matched this question. Check the sync report for missing downloads."
            )
        return result(
            prefix
            + "No accessible materials are indexed for this course yet. Sync materials and check the report for failed downloads."
        )
    fallback = preview(q, sources) if kind == "semantic" and not temporal(q) else None
    if fallback and all(READING.search(s["title"]) for s in sources):
        return result(prefix + fallback[0], "local", fallback[1])
    if not provider_configured() or settings.provider == "local":
        notice = "" if provider_configured() else "AI generation is not configured. "
        if fallback and sources[0].get("lecture_topic"):
            return result(prefix + notice + fallback[0], "local", fallback[1])
        if kind == "mixed":
            notice += "These records and passages need review. No study recommendation was generated.\n"
        return result(prefix + notice + evidence_preview(sources, []), "local", sources)
    try:
        answer = generate(q, sources, facts)
    except HTTPException as exc:
        if exc.status_code not in (502, 503) or not fallback:
            raise
        trace["generation"] = "provider unavailable"
        return result(prefix + fallback[0], "local", fallback[1])
    if answer == UNGROUNDED:
        if fallback:
            return result(prefix + fallback[0], "local", fallback[1])
        return result(
            prefix
            + "I found related material, but could not verify an answer against its sources. Check whether the relevant lecture or exam guide finished syncing."
        )
    used = list(dict.fromkeys(int(n) for n in re.findall(r"\[(\d+)\]", answer)))
    answer = re.sub(r"\[(\d+)\]", lambda m: f"[{used.index(int(m[1])) + 1}]", answer)
    return result(prefix + answer, settings.provider, [sources[i - 1] for i in used])


@app.on_event("startup")
def startup():
    import psycopg

    for attempt in range(60):
        try:
            with connection() as conn:
                conn.execute(
                    "UPDATE canvas_sync_jobs SET status='failed',error='Service restarted; retry sync with your token.',completed_at=now() WHERE status IN ('queued','running')"
                )
            break
        except (psycopg.errors.UndefinedTable, psycopg.OperationalError):
            if attempt == 59:
                raise
            time.sleep(1)
    logger.info(
        "RAG service started provider=%s model_url_configured=%s canvas_configured=%s",
        settings.provider,
        bool(settings.model_url),
        bool(settings.canvas_url),
    )


@app.on_event("shutdown")
def shutdown():
    logger.info("RAG service shutting down")


@app.middleware("http")
async def http_logging(request, call_next):
    started = time.monotonic()
    try:
        response = await call_next(request)
        logger.info(
            "HTTP request completed method=%s path=%s status=%s duration_ms=%d",
            request.method,
            request.url.path,
            response.status_code,
            round((time.monotonic() - started) * 1000),
        )
        return response
    except Exception:
        logger.error(
            "HTTP request failed method=%s path=%s duration_ms=%d",
            request.method,
            request.url.path,
            round((time.monotonic() - started) * 1000),
        )
        raise
