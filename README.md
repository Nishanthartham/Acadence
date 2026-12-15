# Acadence

An academic workspace built on the existing Java 21 / Spring Boot backend, with a same-origin browser UI and a Python service for personal course-document retrieval. PostgreSQL + pgvector stores extracted passages, metadata and ingestion jobs. Existing users, memberships, course roles and admin APIs are preserved.

## Run locally

Requires Docker Desktop with Compose and OpenSSL. No paid model or Canvas credentials are needed for **local evidence preview**.

```sh
./scripts/setup-local.sh
docker compose up --build
```

Open **http://localhost:8080**. Wait for Spring's Flyway migrations to complete before using the assistant. Only the backend port is exposed, on loopback. The database and RAG service remain on the Compose network. Extracted document text persists in the database volume; original uploads are parsed in memory and not retained. To stop without deleting data: `docker compose down`.

1. Register and sign in with your Acadence account.
2. Set `CANVAS_BASE_URL=https://canvas.umn.edu` in `.env` (or the actual institutional origin), then recreate the RAG service.
3. Click **Sync materials** and enter your Canvas personal access token. No course creation, administrator promotion or enrollment step is needed.
4. Sync discovers your active Canvas student courses and populates the database. Watch the progress and final sync report.
5. Select a synced course and ask about lectures, assignments, grades or feedback. You can also upload your own PDF/PPTX notes.

The website stores its access token in an HttpOnly, SameSite=Lax cookie and restores the user on page reload. Cookie lifetime matches the existing 15-minute JWT expiry; this is not a sliding or renewable session. Cookie-authenticated writes require CSRF protection. Sign out clears the cookie. Set `SESSION_COOKIE_SECURE=true` in `.env` for HTTPS deployments (including TLS proxies). The Chrome extension continues to use bearer tokens in browser-session storage. Personal uploads are private even to other course members.

## Models

The default `MODEL_PROVIDER=local` uses deterministic hashed word vectors and returns matching passages as **evidence preview**. This is useful for testing the pipeline; it is not a semantic embedding model or generated tutoring answer.

For semantic embeddings and generated answers, edit the untracked `.env`:

```dotenv
MODEL_PROVIDER=openai
OPENAI_API_KEY=your-key
EMBEDDING_MODEL=text-embedding-3-small
EMBEDDING_DIMENSIONS=1536
GENERATION_MODEL=gpt-4.1-mini
```

Restart with `docker compose up -d`. The model URL is operator-controlled. Questions and retrieved excerpts are sent to the configured provider. Each resource records its embedding model and dimension; queries exclude mismatched versions. Re-upload/re-sync documents after changing models. The schema uses variable-dimension vectors and exact scoped search, so no fixed-dimension index needs rebuilding.

Gemini via its OpenAI-compatible API is also supported:

```dotenv
MODEL_PROVIDER=gemini
GEMINI_API_KEY=your-key
MODEL_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
EMBEDDING_MODEL=gemini-embedding-001
EMBEDDING_DIMENSIONS=1536
GENERATION_MODEL=gemini-3.8-flash
```

Restart with `docker compose up -d --build`. The model URL is operator-controlled. Questions and retrieved excerpts are sent to the configured provider. Each resource records its embedding model and dimension; queries exclude mismatched versions. Re-upload/re-sync documents after changing models or embedding spaces.

## Canvas

Canvas is the upstream source; the database is the source for the Acadence workspace and answers. **Sync materials** discovers active student enrollments, excluding concluded courses. It imports assignment descriptions, own submissions, grades, textual comments, syllabus/textbook references, modules, pages and accessible PDF/PPTX/TXT/Markdown/HTML/DOCX files. Textbook links are indexed without fetching arbitrary external sites. Audio/transcripts, legacy PPT conversion and OCR are not implemented.

Stable Canvas IDs and content hashes prevent duplicate course, enrollment, assignment and material records. Changed records are updated; unchanged content reuses embeddings. Unchanged file timestamps skip downloads. Complete category listings reconcile removals; partial failures retain previous snapshots and are shown in the report. Queries use owner-scoped cached evidence without resending a token. Permission changes take effect at the next successful sync. The UI shows the last complete course sync timestamp.

The token is accepted only when starting a background sync, remains in worker memory, and is never persisted. Your Acadence account is bound to the Canvas account ID for that institution. Refreshing or closing the UI does not stop accepted sync work. Reopening resumes status polling during the browser session. A service restart marks interrupted jobs failed so they can be retried with a token.

Downloads follow HTTPS only on the configured Canvas host or exact hosts in `CANVAS_DOWNLOAD_HOSTS` (comma-separated). Credentials are never forwarded to CDN/download URLs. OAuth onboarding/refresh is not implemented. See [sync contract](docs/canvas-sync-contract.md).

## Development and tests

The normal local prerequisites are Java 21, Python 3.12+, and PostgreSQL with pgvector. Configure `DB_URL`, `DB_USERNAME`, `DB_PASSWORD`, `JWT_PRIVATE_KEY_PATH`, `JWT_PUBLIC_KEY_PATH` for Spring; `DATABASE_URL`, `JWT_PUBLIC_KEY_PATH` and the model/Canvas variables for Python. Start Spring first to apply migrations.

```sh
cd acadence-backend
./mvnw test
./mvnw spring-boot:run
# Another terminal, repository root:
python3 -m venv .venv
.venv/bin/pip install -r rag-service/requirements.lock
PYTHONPATH=rag-service .venv/bin/uvicorn app.main:app --port 8000 --no-access-log
PYTHONPATH=rag-service .venv/bin/python -m pytest rag-service/tests -q
```

`AcadenceApplicationTests` requires `ACADENCE_FULL_STACK_TEST=true` plus the real test database and JWT environment. Existing Java PostgreSQL tests use `ACADENCE_TEST_DATABASE_URL=jdbc:postgresql://...`, username and password. The Python PostgreSQL test uses `ACADENCE_TEST_DATABASE_URL=postgresql://...` against a **dedicated test database**; it creates a random schema and cleans it afterward. Do not use a production database. Without these settings the integration tests are explicitly skipped. CI supplies a disposable pgvector database.

API contract: [assistant routes](docs/assistant-api.md), [internal OpenAPI](docs/rag.openapi.json). Model-provider fixtures and optional HTTP simulation are under `postman/`; these validate caller behavior, not a live provider account.

## Implementation boundaries

Live institution permissions, CDN hosts and model answer quality still require validation with your own account. Background sync uses an in-process worker and database job status; it is not a distributed durable queue. Restarted jobs require retry. No OCR, audio transcription, OAuth refresh, conversation memory or learned reranker is included. The UI sends each question independently. Legacy manual course APIs remain for compatibility, but their controls are removed from the workspace.

Before public deployment, configure HTTPS, request size/rate limits, database least-privilege accounts, monitoring and data retention appropriate to your institution. `CREATE EXTENSION vector` in migration V5 needs the extension installed and a migration role authorized to enable it. The Compose database owner is intended for local development only.

Provider references: [Canvas files](https://developerdocs.instructure.com/services/canvas/resources/files), [Canvas assignments](https://developerdocs.instructure.com/services/canvas/resources/assignments), [OpenAI embeddings](https://developers.openai.com/api/reference/resources/embeddings/methods/create), [chat completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create).

Optional model HTTP fixture:

```sh
postman simulation run postman/simulations/models.sim.yaml --port 4010 --no-history
# Another terminal:
MODEL_FIXTURE_URL=http://127.0.0.1:4010/model PYTHONPATH=rag-service \
  .venv/bin/python -m pytest rag-service/tests/test_provider_http.py -q
```

## Chrome extension on UMN Canvas

The [Acadence Chrome extension](chrome-extension/README.md) adds a floating chat panel on UMN Canvas. It detects the current Canvas course, remembers a per-account offering mapping, and uses the existing authenticated backend for Canvas synchronization and answers. Load `chrome-extension/` using **Load unpacked** at `chrome://extensions`. Configure `CANVAS_BASE_URL` for your actual Canvas origin and start the backend first. Run `python3 scripts/package-extension.py` to create a portable ZIP under `dist/`.
