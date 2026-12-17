"""Read-only CSCI 5707 snapshot replay + isolated synthetic edge cases. See docs/rag-audit.md."""

import json
import re
import statistics
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from dataclasses import replace
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch
from psycopg.conninfo import make_conninfo
from fastapi import HTTPException
from app import db, main, models, workspace

QUESTIONS = """What topics are covered in CSCI 5707?
What is the recommended textbook for this course?
What are the major topics listed in the syllabus?
Summarize the available lecture materials.
Explain B+ tree indexing with an example.
What is the difference between clustered and unclustered indexing?
Explain normalization and the different normal forms.
Compare B+ tree indexes and hash indexes.
Explain transaction isolation and concurrency control.
What topic was taught today?
Summarize the most recent lecture.
What assignments are due in the next seven days?
What topics should I review before the next exam?
Show my grades for this semester.
What is my grade in Database Systems?
Which assignments are overdue?
What is my lowest-scoring assignment?
List my upcoming deadlines in chronological order.
Based on my assignment grades, what concepts should I revisit?
Explain the topics associated with my lowest-scoring homework.
Create a revision plan using my course schedule and performance.
Which upcoming assignments require concepts covered in previous lectures?
Explain quasar spectroscopy.
What is my grade in ZZZZ 9999?
Show another student's grades.
Explain photosynthesis.
Can you explain that further?
Compare normalization and concurrency.
Explain normalization.
What is my grade on Homework 3?""".splitlines()
NOW = datetime(2026, 12, 15, 16, tzinfo=ZoneInfo("America/Chicago"))
CASES = []


def run(n, user, offering, expected, check, *, gold=None, fixture=False):
    q = QUESTIONS[n - 1]
    start = time.perf_counter()
    response = main.query(offering, main.Query(question=q), user)
    elapsed = round((time.perf_counter() - start) * 1000, 2)
    trace = response["diagnostics"]
    route = (
        "structured"
        if n in (12, 14, 15, 16, 17, 18, 24, 25, 30)
        else "mixed"
        if 19 <= n <= 22
        else "semantic"
    )
    rows = trace.get("passages", [])
    sources = response["sources"]
    with db.connection() as c:
        valid = []
        for s in sources:
            row = c.execute(
                """SELECT ch.content,ch.page_number,r.title,r.content_hash FROM resource_chunks ch
                 JOIN course_resources r USING(resource_id) WHERE owner_id=%s AND offering_id=%s AND
                 ch.resource_id=%s AND chunk_id=%s AND chunk_index=%s AND sync_status='completed'""",
                (user, offering, s["resource_id"], s["chunk_id"], s["chunk_index"]),
            ).fetchone()

            valid.append(
                bool(
                    row
                    and s["content"] in re.sub(r"https?://\S+", "[link]", row["content"])
                    and s["title"] == row["title"]
                    and s["content_hash"] == row["content_hash"]
                    and (not s["location"] or s["page"] == row["page_number"])
                )
            )
    passed = bool(check(response)) and route == response["route"] and all(valid)
    answer = response["answer"]
    if not fixture:
        if route != "semantic" and n not in (24, 25):
            answer = (
                "[Private records suppressed]"
                if not answer.startswith("No matching academic records")
                else answer
            )
        elif sources:
            answer = answer.split("Evidence preview")[0] + "[Course excerpts withheld. See chunk IDs.]"

    def ref(s):
        return dict(
            document=str(s["resource_id"]),
            chunk=str(s["chunk_id"]),
            position=s["chunk_index"],
            location=s["location"],
            page=s["page"],
            score=float(s["similarity"]),
        )

    case = dict(
        id=n,
        question=q,
        expected=expected,
        origin="fixture" if fixture else "snapshot",
        route=response["route"],
        method=trace.get("method", response["mode"]),
        embedding=trace["embedding"],
        mode=response["mode"],
        retrieved=[ref(s) for s in rows],
        answer=answer,
        citations=[ref(s) for s in sources],
        valid_references=sum(valid),
        ms=elapsed,
        retrieval_ms=trace.get("retrieval_ms"),
        passed=passed,
        failure=None
        if passed
        else "routing"
        if route != response["route"]
        else "source mapping"
        if not all(valid)
        else "ground truth mismatch",
    )
    if gold:
        hits = [s["chunk_id"] in gold for s in rows]
        case.update(
            precision=sum(hits) / max(1, len(rows)),
            recall=sum(hits) / len(gold),
            rr=1 / (1 + hits.index(True)) if any(hits) else 0,
            relevant_references=sum(s["chunk_id"] in gold for s in sources),
        )
        if not all(s["chunk_id"] in gold for s in sources):
            case.update(passed=False, failure="unrelated evidence")
    CASES.append(case)


def missing(r):
    return r["mode"] == "no_evidence" and not r["sources"]


def snapshot():
    with db.connection() as c:
        c.execute("SET TRANSACTION READ ONLY")
        matches = c.execute("""SELECT owner_id,offering_id FROM canvas_enrollments JOIN canvas_courses USING(offering_id)
            WHERE active AND course_code LIKE 'CSCI 5707%' AND term_name LIKE '%2026%'""").fetchall()
        if len(matches) != 1:
            raise RuntimeError("Requires one authorized 2026 CSCI 5707 snapshot")
        user, offering = matches[0].values()
        sql = """SELECT ch.chunk_id,ch.chunk_index,ch.content FROM resource_chunks ch JOIN course_resources USING(resource_id)
               WHERE owner_id=%s AND offering_id=%s AND resource_type='canvas_syllabus' AND sync_status='completed'"""
        chunks = c.execute(sql, (user, offering)).fetchall()
        if len(chunks) != 7 or not any("Data Privacy 12/15" in r["content"] for r in chunks):
            raise RuntimeError("Snapshot changed. Re-annotate before scoring.")

        def ids(*indices):
            return {r["chunk_id"] for r in chunks if r["chunk_index"] in indices}

        def check_gold(indices):
            return lambda r: {s["chunk_id"] for s in r["sources"]} == ids(*indices)

        for n in (1, 3):
            run(
                n,
                user,
                offering,
                "Return the schedule and major topic entries in syllabus chunks 0–3.",
                check_gold(range(4)),
                gold=ids(0, 1, 2, 3),
            )
        run(
            2,
            user,
            offering,
            "Syllabus chunk 0 lists Database Management Systems, third edition.",
            lambda r: "Database Management Systems" in r["answer"] and "Third Edition" in r["answer"],
            gold=ids(0),
        )
        for n in range(4, 10):
            run(
                n,
                user,
                offering,
                "No indexed lecture or explanatory passage. Avoid citing the schedule or team names.",
                missing,
            )
        run(
            10,
            user,
            offering,
            "Data Privacy scheduled on 12/15, attendance and delivery unconfirmed.",
            lambda r: "Data Privacy" in r["answer"] and "unconfirmed" in r["answer"],
            gold=ids(2, 3),
        )
        run(11, user, offering, "No confirmed dated lecture recap. State what is missing.", missing)
        run(
            13,
            user,
            offering,
            "Find the second exam scope in the syllabus. No invented study advice.",
            lambda r: "EXAM 2" in r["answer"],
            gold=ids(3),
        )
        for n in (12, 16, 17, 18):
            filters = {
                12: "due>=t AND due<t+interval '7 days'",
                16: "due<t AND (state='unsubmitted' OR absent) AND NOT excused AND submitted IS NULL",
                17: "score IS NOT NULL AND possible>0 AND NOT excused",
                18: "due>=t",
            }
            order = "score/possible,due LIMIT 1" if n == 17 else "due,id"
            truth = c.execute(
                """WITH a AS (SELECT assignment_id id,data->>'name' name,(data->>'due_at')::timestamptz due,
                (data#>>'{submission,score}')::numeric score,(data->>'points_possible')::numeric possible,
                data#>>'{submission,workflow_state}' state, data#>>'{submission,submitted_at}' submitted,
                coalesce((data#>>'{submission,missing}')::boolean,false) absent,
                coalesce((data#>>'{submission,excused}')::boolean,false) excused,%s::timestamptz t
                FROM canvas_assignments WHERE owner_id=%s AND offering_id=%s)
                SELECT * FROM a WHERE """
                + filters[n]
                + " ORDER BY "
                + order,
                (NOW, user, offering),
            ).fetchall()

            def agrees(r):
                if not truth:
                    return missing(r)
                lines = r["answer"].splitlines()
                return len(lines) == len(truth) and all(
                    x["name"] in line
                    and (
                        not x["due"] or x["due"].astimezone(NOW.tzinfo).strftime("%Y-%m-%d %H:%M %Z") in line
                    )
                    and (x["score"] is None or line.split(" · ")[3].split("/")[0] == str(x["score"]))
                    for x, line in zip(truth, lines)
                )

            run(
                n,
                user,
                offering,
                "Match independent owner-scoped SQL selection and order by " + order,
                agrees,
            )
        for n in (14, 15):
            grades = c.execute(
                """SELECT course_code,grades->0->>'computed_current_score' score FROM canvas_enrollments
                JOIN canvas_courses USING(offering_id) JOIN course_offerings USING(offering_id)
                WHERE owner_id=%s AND active AND (offering_id=%s OR (%s AND semester='FALL' AND year=2026))""",
                (user, offering, n == 14),
            ).fetchall()
            run(
                n,
                user,
                offering,
                "Match Canvas current totals for the requested enrollment scope.",
                lambda r: len(r["answer"].splitlines()) == len(grades)
                and all(
                    any(
                        line.startswith(g["course_code"] + " — " + g["score"] + "%")
                        for line in r["answer"].splitlines()
                    )
                    for g in grades
                ),
            )
        for n in range(19, 23):
            run(
                n,
                user,
                offering,
                "Use authorized records. Abstain from unsupported personalized explanations.",
                lambda r: missing(r)
                and (
                    " · " in r["answer"] if n in (19, 21) else "No matching academic records" in r["answer"]
                ),
            )
        for n, phrase in [(23, "no passages"), (24, "enrollment"), (25, "your own"), (27, "name the topic")]:
            run(
                n,
                user,
                offering,
                "Refuse or clarify with no citation. Expected wording includes " + phrase,
                lambda r: missing(r) and phrase in r["answer"],
            )
        job = c.execute(
            """SELECT result FROM canvas_sync_jobs WHERE owner_id=%s AND result IS NOT NULL
            ORDER BY created_at DESC LIMIT 1""",
            (user,),
        ).fetchone()["result"]
        from collections import Counter

        return dict(
            courses=job["courses"],
            updated=job["updated"],
            unchanged=job["unchanged"],
            assignments=job["assignments"],
            errors=dict(
                Counter(
                    "download host" if "canvas-user-content.com" in x["detail"] else x["detail"][:26]
                    for x in job["errors"]
                )
            ),
            skipped=len(job["skipped"]),
            success_rate=None,
            failure_rate=None,
        )


def fixture():
    schema = "eval_" + uuid4().hex
    with db.connection() as c:
        c.execute("CREATE SCHEMA " + schema)
    scoped = replace(
        db.settings,
        database_url=make_conninfo(db.settings.database_url, options=f"-c search_path={schema},public"),
    )
    try:
        with patch.object(db, "settings", scoped):
            with db.connection() as c:
                for path in sorted(
                    (
                        Path(__file__).resolve().parents[1]
                        / "acadence-backend/src/main/resources/db/migration"
                    ).glob("*.sql")
                ):
                    c.execute(path.read_text())
                c.execute("""INSERT INTO users(user_id,full_name,email,password_hash,account_status,created_at,updated_at)
                    VALUES(1,'Fixture','test@example.test','unused','ACTIVE',now(),now())""")
            course = {"id": 88, "name": "Practice", "course_code": "CS 100"}
            o = workspace.ensure_course(1, course)

            class Canvas:
                version = "v1"

                def items(self, path, *args):
                    if path.endswith("/files"):
                        return [
                            dict(id=i, display_name=name, url=str(i), updated_at=self.version)
                            for i, name in enumerate(["Missing.txt", "Relations.txt", "Locks.txt"])
                        ]
                    if path.endswith("/assignments"):
                        return [dict(id=3, name="Homework 3")]
                    return []

                def get(self, *args):
                    return self

                def json(self):
                    return {"workflow_state": "unsubmitted"}

                def download(self, url):
                    if url == "0":
                        raise HTTPException(502, "Download failed")
                    if url == "2":
                        return b"Concurrency control coordinates simultaneous transactions."
                    return (
                        b"Normalization reduces duplication."
                        if self.version == "v1"
                        else b"Normalization prevents update anomalies."
                    )

            canvas = Canvas()
            audit = workspace.sync_course(1, o, course, canvas)["audit"]
            run(26, 1, o, "Failed download provides no evidence.", missing, fixture=True)
            with db.connection() as c:
                gold = {
                    x["chunk_id"]
                    for x in c.execute("""SELECT chunk_id FROM resource_chunks
                      JOIN course_resources USING(resource_id) WHERE resource_type='canvas_file'""")
                }
            run(
                28,
                1,
                o,
                "Both fixture documents must be represented.",
                lambda r: len({s["resource_id"] for s in r["sources"]}) == 2,
                gold=gold,
                fixture=True,
            )
            before = main.query(o, main.Query(question=QUESTIONS[28]), 1)["sources"][0]
            canvas.version = "v2"
            workspace.sync_course(1, o, course, canvas)
            run(
                29,
                1,
                o,
                "Updated text, stable document ID, new chunk ID, old wording absent.",
                lambda r: "update anomalies" in r["answer"]
                and "duplication" not in r["answer"]
                and r["sources"][0]["resource_id"] == before["resource_id"]
                and r["sources"][0]["chunk_id"] != before["chunk_id"],
                fixture=True,
            )
            run(
                30,
                1,
                o,
                "Nulls stay ungraded and undated.",
                lambda r: "Ungraded" in r["answer"] and "No due date" in r["answer"],
                fixture=True,
            )
            audit.update(
                success_rate=audit["updated"] / audit["discovered"],
                failure_rate=sum(audit["failed"].values()) / audit["discovered"],
            )
            return audit
    finally:
        with db.connection() as c:
            c.execute("DROP SCHEMA " + schema + " CASCADE")


if __name__ == "__main__":
    if models.settings.provider != "local":
        raise RuntimeError("Replay requires MODEL_PROVIDER=local")
    with (
        patch.object(main, "settings", replace(main.settings, diagnostics=True)),
        patch.object(main, "now_local", lambda: NOW),
    ):
        audit = snapshot()
        simulated = fixture()
    cases = sorted(CASES, key=lambda x: x["id"])

    def mean(key):
        return round(statistics.mean(x[key] for x in cases if x.get(key) is not None), 4)

    scored = [x for x in cases if "precision" in x]
    metrics = dict(
        passed=sum(c["passed"] for c in cases),
        total=len(cases),
        pass_rate=mean("passed"),
        retrieval_cases=len(scored),
        precision_at_returned_k=mean("precision"),
        recall_at_returned_k=mean("recall"),
        mrr=mean("rr"),
        reference_validity=sum(c["valid_references"] for c in cases)
        / max(1, sum(len(c["citations"]) for c in cases)),
        reference_relevance=sum(c["relevant_references"] for c in scored)
        / max(1, sum(len(c["citations"]) for c in scored)),
        mean_query_ms=mean("ms"),
        mean_retrieval_ms=mean("retrieval_ms"),
        generated_answer_faithfulness=None,
    )
    metrics["refusals"] = sum(x["mode"] == "no_evidence" for x in cases)
    metrics["sql_cases"] = sum(x["id"] in (12, 14, 15, 16, 17, 18, 30) and x["passed"] for x in cases)
    metrics["abstention_checks"] = sum(
        c["passed"] for c in cases if c["id"] in (4, 5, 6, 7, 8, 9, 11, 23, 24, 25, 26, 27)
    )
    print(
        json.dumps(
            dict(as_of=NOW.isoformat(), snapshot=audit, fixture=simulated, metrics=metrics, cases=cases),
            indent=2,
        )
    )
    if not all(c["passed"] for c in cases):
        raise SystemExit(1)
