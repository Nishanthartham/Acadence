"""Surface exact excerpts separately from generated claims and citations."""

import re

FINAL = re.compile(r"\bfinal(?:s|\s+exam(?:ination)?s?)?\b", re.I)
SCOPE = re.compile(r"\b(?:topics?|covers?|coverage|included?|scope|review|study|syllabus|chapters?)\b", re.I)
READING = re.compile(
    r"\b(?:topics and readings|reading list|course schedule|weekly schedule|syllabus)\b", re.I
)


# Match terminology in the body of a passage, independent of filenames.
# Charging arguments often describe the accounting method without naming it.
AMORTIZATION = re.compile(r"\bamorti[sz]\w*", re.I)
ACCOUNTING = re.compile(
    r"\b(?:accounting|banker\w*|credit\w*|charg(?:e[ds]?|ing)|prepay\w*|overcharg\w*)\b", re.I
)


def charging_argument(text):
    return bool(AMORTIZATION.search(text) and ACCOUNTING.search(text))


def final_scope(question):
    return bool(
        FINAL.search(question)
        and SCOPE.search(question)
        and re.search(r"\b(?:exam(?:ination)?s?|finals?)\b", question, re.I)
        and not re.search(r"\bfinal (?:project|paper|grade|report)\b", question, re.I)
    )


def excerpts(question, rows):
    """Only quote explicit mentions, with page/chunk identity intact."""
    if rows and all(r.get("lecture_topic") for r in rows):
        selected = []
        for row in rows[:3]:
            body = row["content"]
            # Skip schematic labels before a prose definition.
            definition = re.search(r"\b(?:An?|The) [^.!?]{2,75} is (?:a|an|the) ", body)
            if definition and definition.start() < 120:
                body = body[definition.start() :]
            end = body.rfind(". ", 0, 520)
            if end > 100 and (len(body) > 520 or not body.endswith(".")):
                body = body[: end + 1]
            selected.append(dict(row, content=body))
        return selected
    exam = final_scope(question)
    charging = charging_argument(question)
    stop = set(
        "what how when where why explain about mentioned present course class this that from with please tell more give some describe summarize concept concepts lecture lectures slide slides discussed notes example examples understand".split()
    )
    words = [w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) > 2 and w not in stop]
    if not exam and not words:
        return []
    pattern = (
        re.compile(r"\bfinal\s+exam(?:ination)?\b", re.I)
        if exam
        else re.compile(r"\b" + r"[\s-]+".join(map(re.escape, words)) + r"\b", re.I)
    )
    found = []
    seen = set()
    for row in rows:
        text = row["content"]
        if charging:
            if not charging_argument(text):
                continue
            hit = ACCOUNTING.search(text)
        else:
            hit = pattern.search(text)
        if not hit or row["resource_id"] in seen:
            continue
        if exam and not re.search(
            r"\b(?:info(?:rmation)?|review|coverage|covers?|topics?|scope|chapters?)\b",
            text[hit.start() : hit.end() + 65],
            re.I,
        ):
            continue
        if charging:
            start = text.rfind(". ", 0, hit.start()) + 2
            start = 0 if start == 1 else start
            end = text.rfind(". ", hit.end(), hit.end() + 600)
            end = end + 1 if end > hit.end() else min(len(text), hit.end() + 600)
        else:
            start = max(0, hit.start() - 55)
            end = min(len(text), hit.end() + 95)
        found.append(dict(row, content=text[start:end]))
        seen.add(row["resource_id"])
    return found[:3]


def preview(question, rows):
    selected = excerpts(question, rows)
    if not selected:
        return None
    if selected[0].get("lecture_topic"):
        message = f"{selected[0]['lecture_topic']} — direct excerpts from the lecture"
        quotes = [f"“{s['content']}” [{i}]" for i, s in enumerate(selected, 1)]
        return message + "\n\n" + "\n\n".join(quotes), selected
    if final_scope(question):
        message = "I found a final exam reference, but I couldn't verify which topics are on the exam. Check the linked exam information in Canvas."
    else:
        message = "I found the topic in the course materials, but I couldn't verify a full explanation from the indexed text."
    quotes = []
    for i, s in enumerate(selected, 1):
        location = f", {s['location']} {s['page']}" if s.get("location") and s.get("page") else ""
        quotes.append(f"[{i}] {s['title']}{location} — “{s['content']}”")
    return message + "\n\n" + "\n\n".join(quotes), selected


def lecture_footer(question):
    """Recognize a whole requested lecture title in numbered handout footers."""
    if not re.search(r"\b(explain|describe|summarize|what|tell)\b", question, re.I):
        return None
    stop = set(
        "the are and about can you what explain describe summarize tell more please mentioned discussed taught lecture lectures course class this slides slide notes from with example examples concept concepts".split()
    )
    terms = [w for w in re.findall(r"[\w+]+", question.lower()) if len(w) > 2 and w not in stop]
    if not 1 <= len(terms) <= 8:
        return None
    topic = r"[\s-]+".join(map(re.escape, terms))
    return re.compile(
        r"\b[a-z]{2,8}\s*\d{3,5}\s*:\s*(?P<topic>"
        + topic
        + r")\s+[a-z]{3,9}\s+\d{1,2},?\s+\d{4}\s+\d+\s*/\s*\d+\b",
        re.I,
    )


def lecture_bodies(rows, footer):
    """Prefer definitions, mechanisms and results over repeated slide titles."""
    roles = [
        r"^(?:structure of|definition|overview of)\b|\bis (?:defined as|a collection of)\b",
        r"\b(?:high.level algorithm|how it works|procedure for)\b",
        r"^(?:summary|conclusions?|key results?)\b|\bwe have shown that\b",
        r"\b(?:worked example|illustration|example of)\b",
        r"^(?:doing|algorithm|operation|analysis of)\b",
    ]
    groups = [[] for _ in roles]
    seen = set()
    for row in rows:
        match = footer.search(row["content"])
        if not match:
            continue
        # Keep a contiguous span of the original page for citation expansion.
        body = row["content"][: match.start()].strip()
        body = re.sub(r"(?<=[.!?])\s+[A-Z][a-z]+ [A-Z][a-z]+$", "", body)
        if len(re.findall(r"[a-zA-Z]{3,}", body)) < 10 or body in seen:
            continue
        for group, pattern in zip(groups, roles):
            if re.search(pattern, body[:240], re.I):
                group.append(dict(row, content=body, lecture_topic=match["topic"]))
                seen.add(body)
                break
    return [g[i] for i in range(6) for g in groups if i < len(g)][:6]
