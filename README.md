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
EMBEDDING_MODEL=gemini-embedding-2
EMBEDDING_DIMENSIONS=1536
GEMINI_EMBEDDING_RPM=90
GEMINI_QUERY_RESERVE=10
GENERATION_MODEL=gemini-3.8-flash
```

Restart with `docker compose up -d --build`. The model URL is operator-controlled. Questions and retrieved excerpts are sent to the configured provider. Each resource records its embedding model and dimension; queries exclude mismatched versions. Re-upload/re-sync documents after changing models or embedding spaces.

### Gemini embedding quotas

For a project with a 100 RPM limit, the defaults budget 90 embedding inputs in a rolling minute. Both sync workers share 80 of those slots and leave 10 for interactive questions. Acadence conservatively counts every input in a batch, including retries. This can make the first sync slower. The budget is in memory per RAG process. Reduce it when other clients or replicas use the same [Gemini project quota](https://ai.google.dev/gemini-api/docs/rate-limits). Token and daily limits can also trigger 429s.

A 429 pauses embedding calls across the process. The service respects Retry-After and Gemini retry hints. Sync retries once after a short cooldown, defaulting to 60 seconds without a hint. A second rejection triggers at least five minutes of cooldown. During long cooldowns, documents are indexed locally and remain available through full-text retrieval. Questions use text search immediately when embedding slots are unavailable. A later sync can promote local vectors to Gemini. Generation has separate limits.

### Temporary local semantic embeddings

To use Nomic for selected offerings, run Ollama locally and pull `nomic-embed-text:latest`. Set `NOMIC_OFFERING_IDS` in the ignored `.env` file to a comma-separated list of internal Acadence offering IDs. Docker Desktop connects to `http://host.docker.internal:11434` by default. The host Python service uses loopback. Keep Ollama available while testing.

Run `docker compose up -d --no-deps rag` after changing this setting. The override applies to document and query embeddings. Other offerings and the answer provider keep their original configuration. With Gemini generation enabled, the question and selected passages still go to Gemini. Local embedding requests use separate document and query prefixes and reject truncated inputs.

Clear `NOMIC_OFFERING_IDS` and recreate the RAG service to restore the default embedding provider. A subsequent Canvas sync rebuilds incompatible vectors. Full-text search remains available across embedding models. Changing the setting alone does not rewrite stored documents.

## Canvas

Canvas is the upstream source; the database is the source for the Acadence workspace and answers. **Sync materials** discovers active student enrollments, excluding concluded courses. It imports assignment descriptions, own submissions, grades, textual comments, syllabus/textbook references, modules, pages and accessible PDF/PPTX/TXT/Markdown/HTML/DOCX files. Textbook links are indexed without fetching arbitrary external sites. VTT and SRT captions are supported. Audio requires an optional local faster-whisper installation and model. Legacy PPT conversion and OCR are unavailable.

Stable Canvas IDs and content hashes prevent duplicate course, enrollment, assignment and material records. Changed records are updated; unchanged content reuses embeddings. Unchanged file timestamps skip downloads. Complete category listings reconcile removals; partial failures retain previous snapshots and are shown in the report. Queries use owner-scoped cached evidence without resending a token. Permission changes take effect at the next successful sync. The UI shows the last complete course sync timestamp.

The token is accepted only when starting a background sync, remains in worker memory, and is never persisted. Your Acadence account is bound to the Canvas account ID for that institution. Refreshing or closing the UI does not stop accepted sync work. Reopening resumes status polling during the browser session. A service restart marks interrupted jobs failed so they can be retried with a token.

Downloads follow HTTPS only on the configured Canvas host, the observed UMN tenant pattern `a4356-<digits>.cluster79.canvas-user-content.com` and its file storage hosts `inst-fs-iad-prod.inscloudgate.net` and `cdn.inst-fs-iad-prod.inscloudgate.net` for canvas.umn.edu, or exact hosts in `CANVAS_DOWNLOAD_HOSTS` (comma-separated). The initial same-origin Canvas file endpoint can receive credentials. Redirects and CDN URLs never receive the bearer token. OAuth onboarding/refresh is not implemented. See [sync contract](docs/canvas-sync-contract.md).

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


## Retrieval diagnostics and evaluation

See the [December audit](docs/rag-audit.md) and [question results](docs/rag-evaluation.json).
`COURSE_TIME_ZONE` defaults to `America/Chicago`. For local development only, set `RAG_DIAGNOSTICS=1` to include the question, route, embedding status, candidate passages and timing in the authenticated response. Treat these responses as private. Do not log them. For optional audio processing, install `faster-whisper` in the RAG environment and set `WHISPER_MODEL_PATH` to a local model directory. The default image includes neither the optional package nor model weights.
