"""Exercise the observed Canvas file redirects with a generated deck and isolated pgvector data."""

import io
import os
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from pptx import Presentation
from psycopg.conninfo import make_conninfo
from app import canvas, db, main, models, workspace, store
from fastapi import HTTPException
from unittest.mock import Mock


@pytest.mark.skipif(not os.getenv("ACADENCE_TEST_DATABASE_URL"), reason="Test pgvector database required")
def test_lecture_folder_to_cited_slide(monkeypatch):
    dsn = os.environ["ACADENCE_TEST_DATABASE_URL"]
    schema = "slide_test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        conn.execute(f"CREATE SCHEMA {schema}")
    try:
        test_dsn = make_conninfo(dsn, options=f"-c search_path={schema},public")
        monkeypatch.setattr(db, "settings", replace(db.settings, database_url=test_dsn))
        for module in (canvas, workspace, main, models):
            monkeypatch.setattr(
                module,
                "settings",
                replace(
                    module.settings, canvas_url="https://canvas.umn.edu", download_hosts="", provider="local"
                ),
            )
        with db.connection() as conn:
            migrations = (
                Path(__file__).resolve().parents[2] / "acadence-backend/src/main/resources/db/migration"
            )
            for migration in sorted(migrations.glob("*.sql")):
                conn.execute(migration.read_text())
            conn.execute("""INSERT INTO users(user_id,full_name,email,password_hash,account_status,created_at,updated_at)
                VALUES(1,'Fixture','fixture@example.test','unused','ACTIVE',now(),now())""")
        deck = Presentation()
        for title in ("Amortized analysis", "Fibonacci heaps use lazy consolidation."):
            deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = title
        data = io.BytesIO()
        deck.save(data)
        hosts = [
            "canvas.umn.edu",
            "a4356-42.cluster79.canvas-user-content.com",
            "inst-fs-iad-prod.inscloudgate.net",
            "cdn.inst-fs-iad-prod.inscloudgate.net",
        ]
        visits = []

        def serve(request):
            url = request.url
            if url.host == hosts[0]:
                assert request.headers["Authorization"] == "Bearer fixture"
                if url.path.endswith("/folders/by_path/Lectures"):
                    return httpx.Response(200, json=[dict(id=22, context_id=7)])
                if url.path.endswith("/folders/22/files"):
                    return httpx.Response(
                        200,
                        json=[
                            dict(
                                id=42,
                                folder_id=22,
                                updated_at="v1",
                                display_name="Lecture.pptx",
                                url="https://canvas.umn.edu/files/42/download",
                            )
                        ],
                    )
                if url.path.startswith("/api/v1/"):
                    return httpx.Response(200, json=[])
            else:
                assert "Authorization" not in request.headers
            visits.append(url.host)
            hop = hosts.index(url.host)
            if hop == 3:
                return httpx.Response(200, content=data.getvalue())
            return httpx.Response(302, headers={"Location": f"https://{hosts[hop + 1]}/file?sig=fixture"})

        client = httpx.Client
        monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(serve), **kw))
        course = dict(
            id=7, name="Algorithms", syllabus_body='<a href="/courses/7/files/folder/Lectures">Slides</a>'
        )
        offering = workspace.ensure_course(1, course)
        api = canvas.Canvas("fixture")
        report = workspace.sync_course(1, offering, course, api)
        assert not report["errors"], report["errors"]
        assert report["audit"]["files"] == dict(attempted=1, downloaded=1, indexed=1, reused=0, failed=0)
        result = main.query(offering, main.Query(question="Explain Fibonacci heaps"), 1)
        source = result["sources"][0]
        assert (source["canvas_resource_id"], source["location"], source["page"]) == ("42", "slide", 2)
        assert "lazy consolidation" in source["content"]
        repeat = workspace.sync_course(1, offering, course, api)
        assert repeat["audit"]["files"]["reused"] == 1 and repeat["audit"]["embeddings"] == 0
        assert visits == hosts

        # A remote embedding outage must leave the original slide searchable.
        with monkeypatch.context() as remote:
            for module in (models, main):
                remote.setattr(
                    module,
                    "settings",
                    replace(
                        module.settings,
                        provider="gemini",
                        embedding_model="fixture",
                        dimensions=3,
                        gemini_api_key="fixture",
                    ),
                )
            unavailable = Mock(side_effect=HTTPException(502, "Provider unavailable"))
            remote.setattr(models, "provider", unavailable)
            report = workspace.sync_course(1, offering, course, api)
            assert not report["errors"]
            assert report["audit"]["fallback_resources"] == 2
            assert report["audit"]["fallback_chunks"] == 3
            assert report["audit"]["files"]["indexed"] == 1
            with db.connection() as conn:
                stored = conn.execute("""SELECT DISTINCT embedding_model,vector_dims(embedding) AS dims
                    FROM resource_chunks JOIN course_resources USING(resource_id)""").fetchall()
            assert stored == [dict(embedding_model=models.LOCAL_MODEL_ID, dims=384)]
            result = main.query(offering, main.Query(question="Explain Fibonacci heaps"), 1)
            assert result["mode"] == "local" and result["sources"][0]["page"] == 2

            # A later successful reindex upgrades the same resources.
            remote.setattr(store, "embed", lambda texts: [[1, 0, 0] for _ in texts])
            report = workspace.sync_course(1, offering, course, api)
            assert report["audit"]["fallback_resources"] == 0 and not report["errors"]
            with db.connection() as conn:
                stored = conn.execute("""SELECT DISTINCT embedding_model,vector_dims(embedding) AS dims
                    FROM resource_chunks JOIN course_resources USING(resource_id)""").fetchall()
            assert stored == [dict(embedding_model="gemini:fixture:3", dims=3)]

        store.ingest(
            1,
            offering,
            "upload:notes.pdf",
            "Notes.pdf",
            "upload",
            [
                (1, "Amortized analysis. Amortized analysis. Review slides."),
                (2, "For amortized space, charge each copy to the update that filled the node."),
            ],
        )
        q = main.Query(question="Explain amortized analysis accounting method discussed in slides")
        with monkeypatch.context() as rejected:
            rejected.setattr(main, "settings", replace(main.settings, provider="fixture"))
            rejected.setattr(main, "generate", lambda *args: models.UNGROUNDED)
            result = main.query(offering, q, 1)
            assert [s["page"] for s in result["sources"]] == [2]
            assert "charge each copy" in result["answer"]
            assert result["mode"] == "local"
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")
