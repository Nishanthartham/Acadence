"""Deterministic answers over the authenticated student's Canvas snapshot."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from .config import settings
from .db import connection
from .auth import authorize


def route(question):
    q = question.lower()
    factual = re.search(
        r"\b(due|overdue|deadlines?|grades?|scores?|scoring|points?|feedback|submitted|unsubmitted|submissions?|marks?|performance|assignments?|homeworks?)\b",
        q,
    )
    factual = factual or re.search(r"\bwhen\b.*\b(exam|quiz)\b", q)
    semantic = re.search(
        r"\b(explain|study|review|revise|revision|revisit|understand|concepts?|topics?|approach|why|lectures?|involve|require)\b",
        q,
    )
    return "mixed" if factual and semantic else "structured" if factual else "semantic"


def now_local():
    return datetime.now(ZoneInfo(settings.time_zone))


def instant(value):
    return datetime.fromisoformat(value).astimezone(ZoneInfo(settings.time_zone)) if value else None


def course_grade(grades):
    # Use Canvas totals, which already account for group weights and exclusions.
    values = []
    for grade in grades:
        score = grade.get("computed_current_score")
        letter = grade.get("computed_current_grade")
        if score is not None or letter:
            values.append(" ".join(filter(None, [f"{score}%" if score is not None else "", letter])))
    return ", ".join(dict.fromkeys(values)) or "Current grade unavailable"


def select(rows, question, now):
    q = question.lower()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    monday = start - timedelta(days=start.weekday())
    named = re.search(r"\b(homework|hw|assignment|quiz|exam|project|lab)\s*#?\s*(\d+)\b", q)
    titles = {
        r["data"]["name"].lower()
        for r in rows
        if len(r["data"]["name"]) >= 4 and r["data"]["name"].lower() in q
    }
    found = []
    for row in rows:
        a = row["data"]
        s = a.get("submission") or {}
        due = instant(a.get("due_at"))
        if titles and not named and a["name"].lower() not in titles:
            continue
        if named:
            noun = "(?:homework|hw)" if named[1] in ("homework", "hw") else named[1]
            if not re.search(rf"\b{noun}[ #_-]*0*{named[2]}\b", a["name"], re.I):
                continue
        if "homework" in q and not re.search(r"\b(?:homework|hw)[-_ ]*\d*\b", a["name"], re.I):
            continue
        missing = (
            not s.get("excused")
            and not s.get("submitted_at")
            and (s.get("missing") or s.get("workflow_state") == "unsubmitted")
        )
        if "overdue" in q and not (missing and due and due < now):
            continue
        if re.search(r"not submitted|unsubmitted|missing|haven.t submitted", q) and not missing:
            continue
        if "this week" in q and not (due and monday <= due < monday + timedelta(days=7)):
            continue
        if re.search(r"next (seven|7) days", q) and not (due and now <= due < now + timedelta(days=7)):
            continue
        if "today" in q and not (due and due.date() == now.date()):
            continue
        if (
            re.search(r"upcoming|nearest|remaining|next deadline", q)
            and not (due and due >= now)
            and not ("performance" in q and s.get("score") is not None)
        ):
            continue
        found.append(row)
    found.sort(key=lambda r: (not r["data"].get("due_at"), instant(r["data"].get("due_at")), r["data"]["id"]))
    if "when" in q and not named:
        for name in ("exam", "quiz", "project"):
            if name in q:
                found = [r for r in found if name in r["data"]["name"].lower()]
    if re.search("nearest|next deadline", q):
        return found[:1]
    if re.search("lowest|lost (the )?most", q):

        def loss(row):
            a = row["data"]
            score = a["submission"]["score"]
            return a["points_possible"] - score if "lost" in q else -score / a["points_possible"]

        graded = [
            r
            for r in found
            if (r["data"].get("points_possible") or 0) > 0
            and (r["data"].get("submission") or {}).get("score") is not None
            and not r["data"]["submission"].get("excused")
        ]
        return sorted(graded, key=loss, reverse=True)[:1]
    return found


def lookup(user, offering, question, now):
    q = question.lower()
    across = bool(re.search(r"which course|all courses|across courses|this semester", q))
    with connection() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        authorize(conn, user, offering)
        courses = conn.execute(
            """SELECT e.offering_id,cc.course_code,e.grades,e.last_synced_at
            FROM canvas_enrollments e JOIN canvas_courses cc USING(offering_id)
            JOIN course_memberships m ON m.user_id=e.owner_id AND m.offering_id=e.offering_id
            JOIN course_offerings o ON o.offering_id=e.offering_id
            JOIN canvas_courses selected ON selected.offering_id=%s AND selected.origin=cc.origin
            JOIN course_offerings term ON term.offering_id=selected.offering_id
            WHERE e.owner_id=%s AND e.active AND (e.offering_id=%s OR
              (%s AND (%s OR (o.semester=term.semester AND o.year=term.year))))
            ORDER BY cc.course_code""",
            (offering, user, offering, across, "this semester" not in q),
        ).fetchall()
        totals = re.search(r"\b(grades?|scores?)\b", q) and not re.search(
            r"assignments?|homework|\bhw|quiz|exam|lab |project|feedback|lowest|points|deadlines?|performance",
            q,
        )
        if totals and route(q) == "structured" and not re.search(r"\bon\b", q):
            return [f"{r['course_code']} — {course_grade(r['grades'])}" for r in courses], ""
        rows = conn.execute(
            """SELECT a.data,cc.course_code FROM canvas_assignments a
            JOIN canvas_courses cc USING(offering_id)
            WHERE a.owner_id=%s AND a.offering_id=ANY(%s::bigint[])""",
            (user, [c["offering_id"] for c in courses]),
        ).fetchall()
    chosen = select(rows, q, now)
    if route(q) == "mixed" and re.search(r"grades?|performance", q):
        # Start retrieval with the weakest graded work. Keep remaining
        # deadlines in the SQL context for planning.
        def performance(row):
            a = row["data"]
            score = (a.get("submission") or {}).get("score")
            points = a.get("points_possible")
            return score / points if score is not None and points else float("inf")

        chosen.sort(key=performance)
    facts, terms = [], []
    for row in chosen:
        a = row["data"]
        s = a.get("submission") or {}
        due = instant(a.get("due_at"))
        points = a.get("points_possible")
        score = s.get("score")
        grade = (
            "Excused"
            if s.get("excused")
            else (
                str(score) + (f"/{points}" if points is not None else "")
                if score is not None
                else s.get("grade") or "Ungraded"
            )
        )
        deadline = due.strftime("%Y-%m-%d %H:%M %Z") if due else "No due date"
        parts = [row["course_code"], a["name"], deadline, grade, s.get("workflow_state"), s.get("grade_note")]
        if re.search("feedback|grade|score|review|revise|revisit", q):
            parts.extend(c.get("comment") for c in a.get("comments", []))
        facts.append(" · ".join(filter(None, parts)))
        if len(terms) < 3:
            terms.append(a["name"] + " " + (a.get("description") or "")[:180])
    return facts, " ".join(terms)
