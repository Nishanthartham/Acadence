import hashlib
from .evidence import final_scope, charging_argument, lecture_footer, lecture_bodies
import json
import re
from uuid import uuid4
from fastapi import HTTPException
from .db import connection
from .documents import chunks
from . import nomic
from .models import embed, model_id, LOCAL_MODEL_ID, local_embeddings
from .auth import authorize


def ingest(
    user,
    offering,
    source_key,
    title,
    kind,
    pages,
    source_url=None,
    canvas_course=None,
    canvas_id=None,
    source_updated=None,
    *,
    audit=None,
):
    digest = hashlib.sha256(json.dumps(pages, ensure_ascii=False).encode()).hexdigest()
    job = uuid4()
    with connection() as conn:
        authorize(conn, user, offering)
        conn.execute(
            "INSERT INTO resource_ingestion_jobs(job_id,offering_id,owner_id,status) VALUES(%s,%s,%s,%s)",
            (job, offering, user, "running"),
        )
    try:
        with connection() as conn:
            authorize(conn, user, offering)
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"{user}:{offering}:{source_key}",)
            )
            existing = conn.execute(
                "SELECT resource_id,content_hash,embedding_model,sync_status FROM course_resources WHERE owner_id=%s AND offering_id=%s AND source_key=%s",
                (user, offering, source_key),
            ).fetchone()
            if (
                existing
                and existing["sync_status"] == "completed"
                and existing["content_hash"] == digest
                and existing["embedding_model"] == model_id(offering)
            ):
                conn.execute(
                    "UPDATE course_resources SET title=%s,source_updated_at=%s,source_url=%s,updated_at=now() WHERE resource_id=%s AND (title,source_updated_at,source_url) IS DISTINCT FROM (%s,%s,%s)",
                    (
                        title,
                        source_updated,
                        source_url,
                        existing["resource_id"],
                        title,
                        source_updated,
                        source_url,
                    ),
                )
                conn.execute(
                    "UPDATE resource_ingestion_jobs SET status='completed',resource_id=%s,completed_at=now() WHERE job_id=%s",
                    (existing["resource_id"], job),
                )
                return {"resource_id": str(existing["resource_id"]), "job_id": str(job), "unchanged": True}
        passages = chunks(pages)
        if not passages:
            raise HTTPException(422, "No searchable text")
        if audit is not None:
            audit["chunks"] += len(passages)
        texts = [p["content"] for p in passages]
        stored_model = model_id(offering)
        try:
            vectors = nomic.embed(texts) if stored_model == nomic.MODEL_ID else embed(texts)
        except HTTPException as exc:
            if stored_model == LOCAL_MODEL_ID or exc.status_code not in (502, 503):
                raise
            # A failed remote batch must not discard already parsed pages.
            # Replace the entire batch, never mix vector spaces in a document.
            stored_model = LOCAL_MODEL_ID
            vectors = local_embeddings(texts)
        with connection() as conn:
            authorize(conn, user, offering)
            # Serialize updates of the same logical resource, including first insertion.
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"{user}:{offering}:{source_key}",)
            )
            resource = conn.execute(
                """INSERT INTO course_resources(resource_id,offering_id,owner_id,source_key,
                title,resource_type,source_url,canvas_course_id,canvas_resource_id,source_updated_at,content_hash,embedding_model,sync_status)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'completed')
                ON CONFLICT(offering_id,owner_id,source_key) DO UPDATE SET title=excluded.title,
                source_updated_at=excluded.source_updated_at,source_url=excluded.source_url,content_hash=excluded.content_hash,embedding_model=excluded.embedding_model,
                sync_status='completed',updated_at=now() RETURNING resource_id""",
                (
                    uuid4(),
                    offering,
                    user,
                    source_key,
                    title,
                    kind,
                    source_url,
                    canvas_course,
                    canvas_id,
                    source_updated,
                    digest,
                    stored_model,
                ),
            ).fetchone()["resource_id"]
            conn.execute("DELETE FROM resource_chunks WHERE resource_id=%s", (resource,))
            with conn.cursor() as cursor:
                cursor.executemany(
                    """INSERT INTO resource_chunks(chunk_id,resource_id,chunk_index,content,embedding,page_number)
                    VALUES(%s,%s,%s,%s,%s::vector,%s)""",
                    [
                        (uuid4(), resource, i, p["content"], json.dumps(v), p["page"])
                        for i, (p, v) in enumerate(zip(passages, vectors))
                    ],
                )
            conn.execute(
                "UPDATE resource_ingestion_jobs SET status='completed',resource_id=%s,completed_at=now() WHERE job_id=%s",
                (resource, job),
            )
        return {
            "resource_id": str(resource),
            "job_id": str(job),
            "chunks": len(passages),
            "local_fallback": stored_model != model_id(offering),
        }
    except Exception:
        with connection() as conn:
            conn.execute(
                "UPDATE resource_ingestion_jobs SET status='failed',error_message='Ingestion failed; retry upload or sync',completed_at=now() WHERE job_id=%s",
                (job,),
            )
            if canvas_course is not None:
                conn.execute(
                    "UPDATE course_resources SET sync_status='failed' WHERE owner_id=%s AND offering_id=%s AND source_key=%s AND content_hash<>%s",
                    (user, offering, source_key, digest),
                )
        raise


def is_overview(question):
    return bool(
        re.search(
            r"\b(?:course|class|syllabus|synced)\b.*\b(?:topics?|materials?|overview|contents?)\b|"
            r"\b(?:topics?|materials?|contents?)\b.*\b(?:course|class|syllabus|synced|covered in [a-z]+ \d+)\b|"
            r"\b(?:available lecture materials|course overview|summarize (?:the )?(?:course|syllabus))\b",
            question,
            re.I,
        )
    )


# Keep the evidence identity on every retrieval path. Old assignment chunks
# contained submission JSON and must be refreshed before semantic use.
BASE = """SELECT ch.chunk_id,ch.resource_id,ch.chunk_index,ch.content,ch.page_number AS page,
    r.title,r.source_url,r.resource_type,r.canvas_resource_id,r.canvas_course_id,r.offering_id,
    r.source_updated_at,r.updated_at,r.content_hash,r.embedding_model,ch.embedding,
    CASE WHEN lower(r.source_key) LIKE '%%.pptx' OR lower(r.title) LIKE '%%.pptx' THEN 'slide'
         WHEN lower(r.source_key) LIKE '%%.pdf' OR lower(r.title) LIKE '%%.pdf' THEN 'page' END AS location
    FROM resource_chunks ch JOIN course_resources r USING(resource_id)
    WHERE r.owner_id=%s AND r.offering_id=%s AND r.resource_id=ANY(%s) AND r.sync_status='completed'
    AND (r.resource_type <> 'canvas_assignment' OR NOT EXISTS
        (SELECT 1 FROM resource_chunks old WHERE old.resource_id=r.resource_id
         AND old.chunk_index=0 AND left(ltrim(old.content),1)='{'))"""


def temporal(question):
    return bool(re.search(r"\btoday\b|\b(?:most recent|latest|last) (?:lecture|class)\b", question, re.I))


def dated(rows, today, question):
    from datetime import date

    matches = []
    years = {}
    for row in rows:
        if row["resource_type"] == "canvas_syllabus":
            years.setdefault(row["resource_id"], set()).update(
                re.findall(r"(?i)\b(?:fall|summer|spring|winter)\s+(20\d\d)\b", row["content"])
            )
    for row in rows:
        term = years.get(row["resource_id"], set())
        if len(term) == 1 and "today" in question.lower() and str(today.year) in term:
            # Date-only entries in a syllabus establish plans, never attendance.
            token = rf"(?<![\d/])0?{today.month}/0?{today.day}(?![\d/])"
            hit = re.search(token, row["content"])
            if hit:
                excerpt = row["content"][max(0, hit.start() - 110) : hit.end() + 90]
                matches.append(
                    (today, dict(row, lecture_date=today.isoformat(), confirmed=False, content=excerpt))
                )
            continue
        # A module schedule can establish a plan only. Upload and edit dates
        # don't establish either a lecture date or attendance.
        title = row["title"]
        for line in [title] + row["content"].splitlines():
            dates = set(re.findall(r"\b20\d\d-\d\d-\d\d\b", line))
            if len(dates) != 1 or not re.search(r"\b(?:lecture|class|covered|taught)\b", line, re.I):
                continue
            try:
                day = date.fromisoformat(dates.pop())
            except ValueError:
                continue
            if day > today or ("today" in question.lower() and day != today):
                continue
            confirmed = bool(re.search(r"\b(?:we covered|we discussed|was taught|we studied)\b", line, re.I))
            matches.append((day, dict(row, lecture_date=day.isoformat(), confirmed=confirmed)))
            break
    latest = max((d for d, r in matches), default=None)
    chosen = []
    for d, row in matches:
        if d == latest and not any(
            row["resource_id"] == r["resource_id"] and row["content"] == r["content"] for r in chosen
        ):
            chosen.append(row)
    return chosen[:6]


def next_exam(rows, today):
    """Only use dates near an exam heading, never assignment/update timestamps."""
    from datetime import date

    scheduled = []
    for row in rows:
        years = set(
            re.findall(
                r"(?i)\b(?:fall|spring|summer|winter)\s+(20\d\d)\b",
                " ".join(r["content"] for r in rows if r["resource_id"] == row["resource_id"]),
            )
        )
        for match in re.finditer(r"(?i)\b(?:exam(?:ination)?(?:\s*#?\d+)?|midterm)\b", row["content"]):
            excerpt = row["content"][match.start() : match.end() + 200]
            value = re.search(r"\b(?:(20\d\d)-)?(\d{1,2})[/-](\d{1,2})(?![\d/])", excerpt[:120])
            if not value or (not value[1] and len(years) != 1):
                continue
            try:
                when = date(int(value[1] or next(iter(years))), int(value[2]), int(value[3]))
            except ValueError:
                continue
            if when >= today:
                scheduled.append((when, dict(row, content=excerpt, exam_date=when.isoformat())))
    return [min(scheduled, key=lambda pair: pair[0])[1]] if scheduled else []


def retrieve(conn, user, offering, question, permitted, *, trace=None, today=None):
    if not permitted:
        return []
    from .models import provider_configured
    from .records import now_local

    trace = trace if trace is not None else {}
    trace["embedding"] = "not needed"
    scope = (user, offering, permitted)
    base = BASE

    def search(sql, args=()):
        rows = conn.execute("WITH docs AS MATERIALIZED (" + base + ") " + sql, (*scope, *args)).fetchall()
        for row in rows:
            row.pop("embedding", None)
            row["content"] = re.sub(r"https?://\S+", "[link]", row["content"])
            if not row["location"]:
                row["page"] = None
        return rows

    intent_question = trace.get("question", question)
    if final_scope(intent_question):
        trace["method"] = "final exam references"
        return search(r"""SELECT *,0.0 AS similarity FROM docs
            WHERE (title || ' ' || content) ~* '\mfinal[[:space:]_-]+exam(ination)?s?\M'
            OR title ~* '^final( |$)'
            ORDER BY (title ~* 'final.*(exam|review|study)') DESC,
              (content ~* 'final exam(ination)? (info|cover|topic|review)') DESC,
              resource_id,chunk_index LIMIT 6""")
    if re.search(r"\bnext (?:exam|midterm|examination)\b", intent_question, re.I):
        trace["method"] = "dated exam search"
        rows = search("""SELECT *,0.0 AS similarity FROM docs
            WHERE resource_type IN ('canvas_syllabus','canvas_page','canvas_announcement','canvas_module')
            ORDER BY resource_id,chunk_index""")
        return next_exam(rows, today or now_local().date())
    if not temporal(intent_question) and re.search(
        r"\b(?:summarize|list|show|available)\b.*\blecture (?:materials|slides|notes)\b", question, re.I
    ):
        trace["method"] = "lecture materials"
        return search("""SELECT *,0.0 AS similarity FROM docs WHERE resource_type IN ('canvas_file','upload','canvas_page')
            AND (title ~* 'lecture|slides' OR content ~* 'lecture')
            ORDER BY chunk_index,title LIMIT 20""")
    if temporal(intent_question):
        trace["method"] = "dated lecture search"
        rows = search("""SELECT *,0.0 AS similarity FROM docs
            WHERE resource_type='canvas_syllabus' OR title ~ '20[0-9]{2}-' OR content ~ '20[0-9]{2}-'
            ORDER BY resource_id,chunk_index""")
        return dated(rows, today or now_local().date(), intent_question)
    if trace.get("intent") != "mixed" and re.search(r"\btext ?books?\b", question, re.I):
        trace["method"] = "textbook body search"
        return search(r"""SELECT *,0.0 AS similarity FROM docs
            WHERE content ~* '\mtext *books?\M' ORDER BY (resource_type='canvas_syllabus') DESC,
            resource_id,chunk_index LIMIT 6""")
    if (
        trace.get("intent") != "mixed"
        and is_overview(question)
        and not re.search(r"\b(?:exam|grades?|assignments?|performance)\b", question, re.I)
    ):
        trace["method"] = "document overview"
        rows = search("""SELECT *,0.0 AS similarity FROM docs
            WHERE resource_type<>'canvas_assignment'
            ORDER BY chunk_index,CASE resource_type WHEN 'canvas_syllabus' THEN 0
            WHEN 'canvas_module' THEN 1 WHEN 'canvas_file' THEN 2 ELSE 3 END,title,resource_id LIMIT 20""")
        return [
            r
            for r in rows
            if r["resource_type"] != "canvas_syllabus"
            or r["chunk_index"] == 0
            or re.search(r"\b(?:week|chapter|lecture|unit|topic|module)s?\b", r["content"], re.I)
        ]
    trace["method"] = "full text and compatible vectors"
    stop = set(
        "what which how why is are the a an this that of in on for to and my me please explain tell about course class can you i summarize with example between difference compare concepts concept taught".split()
    )
    words = [
        w for w in re.findall("[a-z0-9]+", question.lower()) if w not in stop and (len(w) > 1 or w.isdigit())
    ]
    if not words:
        return []
    terms = " | ".join(dict.fromkeys(words))
    focused = re.search(
        r"\b(?:explain|difference|compare|example|lecture|concepts?|summarize)\b", question, re.I
    )
    if focused or trace.get("intent") == "mixed":
        # Apply type constraints before ranking so administrative matches
        # cannot crowd relevant slides out of the candidate set.
        base += " AND r.resource_type NOT IN ('canvas_module','canvas_syllabus','canvas_assignment')"
    number = re.search(r"\blecture\s*#?\s*(\d+)\b", intent_question, re.I)
    if number:
        # Apply before LIMIT, including names like Lecture_08_Indexing.pdf.
        base += " AND (r.title || ' ' || ch.content) ~* %s"
        scope += (rf"\mlecture[ #_-]*0*{number[1]}([^0-9]|$)",)
        trace["method"] = "numbered lecture"
        return search("SELECT *,0.0 AS similarity FROM docs ORDER BY chunk_index,title LIMIT 6")
    # PostgreSQL tokenization strips plus signs. Preserve a symbolic
    # modifier (e.g. B+ tree) for focused searches, allowing hyphenation.
    symbolic = re.search(r"\b([a-z])\s*\+[- ]*([a-z]{2,})\b", intent_question, re.I)
    if symbolic and not re.search(r"\b(compare|versus|vs|difference)\b", intent_question, re.I):
        base += " AND (r.title || ' ' || ch.content) ~* %s"
        noun = symbolic[2].removesuffix("s")
        scope += (rf"\m{symbolic[1]}[ -]*([+]|plus)[ -]*{noun}s?\M",)
        terms += f" | {symbolic[1]}{noun} | {symbolic[1]}plus | {symbolic[1]}plus{noun}"
    # Require co-occurrence for expanded vocabulary, so mentions of credits
    # in grading policies and broad lecture agendas cannot outrank a worked example.
    charging = charging_argument(intent_question)
    if charging:
        terms = "(amortized | amortised | amortization | amortisation) & (accounting | banker | credit | charge | prepay:* | overcharg:*)"
        trace["method"] = "expanded full text and compatible vectors"
    lexical = search(
        """SELECT *,ts_rank_cd(to_tsvector('english',title||' '||content),
        to_tsquery('english',%s)) AS similarity FROM docs
        WHERE to_tsvector('english',title||' '||content) @@ to_tsquery('english',%s)
        ORDER BY similarity DESC,resource_id,chunk_index LIMIT 6""",
        (terms, terms),
    )
    active_model = model_id(offering)
    trace["embedding_model"] = active_model
    compatible = conn.execute(
        """SELECT 1 FROM course_resources r JOIN resource_chunks ch USING(resource_id)
        WHERE r.owner_id=%s AND r.offering_id=%s AND r.resource_id=ANY(%s)
        AND r.embedding_model=%s AND vector_dims(ch.embedding)=%s AND r.sync_status='completed' LIMIT 1""",
        (user, offering, permitted, active_model, int(active_model.rsplit(":", 1)[1])),
    ).fetchone()
    matches = []
    local = active_model == LOCAL_MODEL_ID
    trace["embedding"] = "incompatible or unconfigured"
    if compatible and (active_model == nomic.MODEL_ID or provider_configured()):
        try:
            encoder = nomic.embed if active_model == nomic.MODEL_ID else embed
            vector = encoder([question], interactive=True)[0]
            trace["embedding"] = "generated"
            rows = search(
                """, allowed AS MATERIALIZED (SELECT * FROM docs
                WHERE embedding_model=%s AND vector_dims(embedding)=%s)
                SELECT *,1-(embedding <=> %s::vector) AS similarity FROM allowed
                ORDER BY similarity DESC NULLS LAST,resource_id,chunk_index LIMIT 6""",
                (active_model, len(vector), json.dumps(vector)),
            )
            threshold = nomic.MIN_SIMILARITY if active_model == nomic.MODEL_ID else (0.12 if local else 0.2)
            matches = [r for r in rows if r["similarity"] >= threshold]
        except HTTPException:
            trace["embedding"] = "failed, using text"
    # Local hash collisions are not independent semantic evidence.
    combined = {}
    lexical_ids = {r["chunk_id"] for r in lexical}
    for group in (lexical, matches):
        for rank, row in enumerate(group):
            key = row["chunk_id"]
            if local and key not in lexical_ids:
                continue
            score = combined.get(key, (None, 0))[1]
            combined[key] = (row, score + 1 / (60 + rank))
    ranked = [r for r, _ in sorted(combined.values(), key=lambda item: item[1], reverse=True)]
    if charging:
        specific = [row for row in ranked if charging_argument(row["content"])]
        if specific:
            return specific[:6]
    footer = lecture_footer(intent_question) if trace.get("intent", "semantic") == "semantic" else None
    if footer:
        decks = list(
            dict.fromkeys(
                r["resource_id"]
                for r in ranked
                if r.get("location") == "page" and footer.search(r["content"])
            )
        )
        if decks:
            pages = search(
                """SELECT *,NULL::float AS similarity FROM docs
                WHERE resource_id=ANY(%s) ORDER BY chunk_index,resource_id LIMIT 240""",
                (decks,),
            )
            bodies = lecture_bodies(pages, footer)
            if bodies:
                trace["method"] += " + lecture body selection"
                return bodies
    return ranked[:6]
