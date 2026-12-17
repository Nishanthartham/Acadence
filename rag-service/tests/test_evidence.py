from datetime import datetime, date
from zoneinfo import ZoneInfo
from dataclasses import replace
from unittest.mock import Mock
import httpx
import pytest
from fastapi import HTTPException
from app import canvas, models, records, store


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"data": None},
        {"data": [{"embedding": [1, 0], "index": 0}] * 2},
        {"data": [{"embedding": [1, 0], "index": 1}, {"embedding": [0, 1]}]},
        {"data": [{"embedding": [1, float("nan")]}] * 2},
        {"data": [{"embedding": [0, 0]}] * 2},
        {"data": [{"embedding": [1]}] * 2},
    ],
)
def test_corrupt_vector_batches_fail_closed(monkeypatch, payload):
    monkeypatch.setattr(
        models,
        "settings",
        replace(models.settings, provider="gemini", gemini_api_key="fixture", dimensions=2),
    )
    monkeypatch.setattr(models, "provider", lambda *a: payload)
    with pytest.raises(HTTPException) as error:
        models.embed(["one", "two"])
    assert error.value.status_code == 502


def test_cdn_and_auth(monkeypatch):
    monkeypatch.setattr(
        canvas, "settings", replace(canvas.settings, canvas_url="https://canvas.umn.edu", download_hosts="")
    )
    client = httpx.Client
    cdn = "a4356-123.cluster79.canvas-user-content.com"
    storage = "inst-fs-iad-prod.inscloudgate.net"
    edge = f"cdn.{storage}"

    def respond(req):
        if req.url.host == cdn:
            assert "Authorization" not in req.headers
            return httpx.Response(302, headers={"Location": f"https://{storage}/doc"})
        if req.url.host == storage:
            assert "Authorization" not in req.headers
            return httpx.Response(302, headers={"Location": f"https://{edge}/doc?sig=fixture"})
        if req.url.host == edge:
            assert "Authorization" not in req.headers
            assert req.url.params["sig"] == "fixture"
            return httpx.Response(200, content=b"lecture")
        assert req.headers["Authorization"] == "Bearer fixture"
        return httpx.Response(302, headers={"Location": f"https://{cdn}/doc"})

    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    c = canvas.Canvas("fixture")
    assert c.download("https://canvas.umn.edu/files/4/download") == b"lecture"
    for host in (
        cdn + ".invalid",
        cdn.replace("4356", "4357"),
        storage + ".invalid",
        edge + ".invalid",
        "other.inscloudgate.net",
        "other." + storage,
    ):
        with pytest.raises(HTTPException):
            c.download("https://" + host + "/doc")
    monkeypatch.setattr(canvas, "settings", replace(canvas.settings, canvas_url="https://canvas.example.edu"))
    with pytest.raises(HTTPException):
        c.download(f"https://{edge}/doc")


def test_unrelated_in_range_and_missing_citations_rejected(monkeypatch):
    monkeypatch.setattr(models, "settings", replace(models.settings, provider="openai"))
    for answer in (
        "Tree leaves split [1].",
        "No citations",
        "Tree leaves split [1,2].",
        "Tree leaves split [0]",
    ):
        monkeypatch.setattr(models, "chat", Mock(side_effect=[answer, "NO"]))
        assert models.generate("Trees", [{"content": "Poetry"}], []) == models.UNGROUNDED


def test_temporal_distinguishes_recap_schedule_future():
    rows = [
        dict(title="Notes", resource_type="canvas_page", content=t, resource_id=i)
        for i, t in enumerate(
            [
                "2026-12-13 we covered indexing",
                "2026-12-15 Lecture planned on graphs",
                "2026-12-18 Lecture on trees",
            ]
        )
    ]
    assert store.dated(rows, date(2026, 12, 15), "today")[0]["confirmed"] is False
    assert store.dated(rows, date(2026, 12, 14), "latest lecture")[0]["confirmed"] is True
    assert not store.dated(rows, date(2026, 12, 14), "today")


def test_local_boundaries_missing_and_scores():
    now = datetime(2026, 12, 15, 17, tzinfo=ZoneInfo("America/Chicago"))

    def row(i, due, score, points):
        return {
            "data": dict(
                id=i,
                name=f"Homework {i}",
                due_at=due,
                points_possible=points,
                submission=dict(score=score, workflow_state="graded" if score is not None else "unsubmitted"),
            )
        }

    a = row(1, "2026-12-16T05:59:00Z", 5, 10)
    b = row(2, "2026-12-21T06:00:00Z", 80, 100)
    c = row(3, None, None, 10)
    d = row(4, "2026-12-01T06:00:00Z", None, 50)
    rows = [a, b, c, d]
    for question, expected in [
        ("today", [a]),
        ("this week", [a]),
        ("next seven days", [a, b]),
        ("lowest-scoring", [a]),
        ("lost the most points", [b]),
        ("overdue", [d]),
        ("not submitted", [d, c]),
        ("Homework 3", [c]),
        ("Homework 33", []),
    ]:
        assert records.select(rows, question, now) == expected
    assert records.course_grade([dict(computed_current_score=0)]) == "0%"
    assert "unavailable" in records.course_grade([dict(computed_current_score=None)])


def test_reordered_provider_indices(monkeypatch):
    monkeypatch.setattr(
        models, "settings", replace(models.settings, provider="openai", api_key="fixture", dimensions=2)
    )
    monkeypatch.setattr(
        models,
        "provider",
        lambda *a: {"data": [{"index": 1, "embedding": [1, 0]}, {"index": 0, "embedding": [0, 1]}]},
    )
    assert models.embed(["a", "b"]) == [[0, 1], [1, 0]]


def test_recursive_links_when_list_denied(monkeypatch):
    from contextlib import contextmanager
    from app import workspace

    @contextmanager
    def connection():
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = None
        yield conn

    monkeypatch.setattr(workspace, "connection", connection)
    saved = Mock(return_value={"chunks": 1})
    monkeypatch.setattr(workspace, "ingest", saved)

    class Fixture:
        def items(self, path, *args):
            if path.endswith(("/pages", "/files")):
                raise HTTPException(403, "Listing denied")
            return []

        def get(self, path):
            if path.endswith("/pages/a"):
                obj = dict(body='<a href="/courses/7/pages/b">next</a>')
            elif path.endswith("/pages/b"):
                obj = dict(
                    body='<a href="/courses/7/pages/a">cycle</a><iframe src="/courses/7/files/3"></iframe><a href="/courses/7/files/2">missing</a>'
                )
            elif path.endswith("/files/3"):
                obj = dict(id=3, display_name="Notes.html", url="signed")
            else:
                raise HTTPException(404, "Missing")
            response = Mock()
            response.json.return_value = obj
            return response

        def download(self, url):
            return b"<h1>Notes</h1><p>Example</p>"

    report = workspace.sync_course(
        1, 1, dict(id=7, syllabus_body='<a href="/courses/7/pages/a">start</a>'), Fixture()
    )
    assert report["audit"]["discovered"] == 5
    assert report["audit"]["downloaded"] == 3
    assert report["updated"] == 4
    assert len(report["errors"]) == 3
    assert saved.call_args.args[5] == [(1, "Notes Example")]


def test_audio_adapter_and_pptx_table(monkeypatch):
    import io
    from types import SimpleNamespace
    from pptx import Presentation
    from app import documents

    speech = Mock()
    speech.transcribe.return_value = ([SimpleNamespace(start=1.2, text="Audio evidence")], None)
    monkeypatch.setattr(documents, "speech_model", lambda path: speech)
    assert documents.parse(b"fixture", "lecture.wav") == [(1, "1.2s Audio evidence")]
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.shapes.add_table(1, 1, 0, 0, 10000, 10000).table.cell(0, 0).text = "Sorted relation"
    data = io.BytesIO()
    deck.save(data)
    assert documents.parse(data.getvalue(), "lecture.pptx") == [(1, "Sorted relation")]


def test_exam_schedule_needs_term_and_future_date():
    row = dict(resource_id=1, content="Fall 2026 Exam 1 10/12. Exam 2 12/23 covers joins.")
    assert store.next_exam([row], date(2026, 12, 15))[0]["content"].startswith("Exam 2")
    assert store.next_exam([row], date(2026, 12, 24)) == []
    assert store.next_exam([dict(row, content="Exam 1 12/23")], date(2026, 12, 15)) == []


def test_mixed_indices_retry_single_inputs_without_guessing(monkeypatch):
    monkeypatch.setattr(
        models,
        "settings",
        replace(models.settings, provider="gemini", gemini_api_key="fixture", dimensions=2),
    )
    provider = Mock(
        side_effect=[
            {"data": [{"embedding": [0, 1], "index": 1}, {"embedding": [1, 0]}]},
            {"data": [{"embedding": [1, 0]}]},
            {"data": [{"embedding": [0, 1]}]},
        ]
    )
    monkeypatch.setattr(models, "provider", provider)
    assert models.embed(["first", "second"]) == [[1, 0], [0, 1]]
    assert [call.args[1]["input"] for call in provider.call_args_list] == [
        ["first", "second"],
        ["first"],
        ["second"],
    ]


def test_reading_pointer_and_exam_reference_do_not_invent_coverage():
    from app.evidence import preview, final_scope

    reading = dict(
        resource_id=1,
        title="Topics and readings",
        content="Designing for amortization: Fibonacci Heaps. Ch. 19.",
    )
    unrelated = dict(resource_id=2, title="Access", content="Videos end on the last day of final exams.")
    info = dict(
        resource_id=3, title="Lecture info.", content="See link for 12/02 Final Exam info. 12/09 link"
    )
    q = "what topics are present for my final examination?"
    assert final_scope(q) and not final_scope("What is the topic for my final project?")
    text, refs = preview(q, [reading, unrelated, info])
    assert refs == [info] and "couldn't verify" in text
    q = "explain about fibonacci heaps mentioned in course"
    text, refs = preview(q, [reading, reading, unrelated])
    assert refs == [reading] and "Ch. 19." in text
    assert preview(q, [unrelated]) is None


def test_folder_link_and_preview_discovery(monkeypatch):
    from app import workspace
    from contextlib import contextmanager

    @contextmanager
    def connection():
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = None
        yield conn

    monkeypatch.setattr(workspace, "connection", connection)
    saved = Mock(return_value={"chunks": 1})
    monkeypatch.setattr(workspace, "ingest", saved)

    class Fixture:
        def items(self, path, *args):
            if path == "folders/42/files":
                return [dict(id=3, folder_id=42, display_name="lecture.txt", url="signed")]
            return []

        def get(self, path):
            if path == "courses/7/folders/by_path/Lecture%20Slides":
                obj = [{"id": 1}, {"id": 42, "context_id": 7, "context_type": "Course"}]
            elif path == "courses/7/files/4":
                obj = dict(id=4, display_name="exam.txt", url="signed")
            else:
                raise AssertionError(path)
            res = Mock()
            res.json.return_value = obj
            return res

        def download(self, url):
            return b"Material"

    body = '<a href="/courses/7/files/folder/Lecture%20Slides?preview=4">Final info</a><a href="/courses/8/files/folder/Other?preview=8">Other</a>'
    report = workspace.sync_course(1, 1, dict(id=7, syllabus_body=body), Fixture())
    assert not report["errors"]
    assert report["audit"]["downloaded"] == 2
    assert {c.args[8] for c in saved.call_args_list} == {"syllabus", "3", "4"}


def test_lecture_footer_ranking_and_excerpt_identity():
    from app.evidence import lecture_footer, lecture_bodies, preview

    q = "explain balanced trees mentioned in this course"
    footer = " CSci 1000: Balanced trees April 20, 2026 1 / 10"
    definition = "A tree is a collection of linked nodes arranged so that each child has exactly one parent."
    rows = [
        dict(resource_id=1, page=i, content=body + footer)
        for i, body in enumerate(
            [
                "Balanced trees",
                "Summary We have shown that a tree can have many nodes and that it has only one root.",
                "Structure of trees 1 3 2 " + definition,
            ],
            1,
        )
    ]
    results = lecture_bodies(rows, lecture_footer(q))
    assert [r["page"] for r in results] == [3, 2]
    text, refs = preview(q, results)
    assert refs[0]["content"] == definition and definition in text and "2026" not in text
    assert not lecture_bodies(rows, lecture_footer("explain search trees"))


def test_partial_verification_keeps_only_supported_claims(monkeypatch):
    monkeypatch.setattr(models, "settings", replace(models.settings, provider="gemini"))
    chat = Mock(
        side_effect=[
            "**Overview**\nNo source [99].\nTrees have roots [2].\nTrees have wings [1].",
            models._TransportFailure(502),
            "[1]",
        ]
    )
    monkeypatch.setattr(models, "chat", chat)
    sources = [{"content": "Birds have wings."}, {"content": "The root is part of the tree."}]
    assert models.generate("Explain trees", sources, []) == "Trees have roots [2]."
    assert chat.call_args.args[1]["pairs"][0]["passage"]["citation"] == 2
    for verdict in ("YES", "[true]", "[99]", "[]"):
        monkeypatch.setattr(models, "chat", Mock(side_effect=["Trees have wings [1].", verdict]))
        assert models.generate("Explain trees", sources, []) == models.UNGROUNDED
