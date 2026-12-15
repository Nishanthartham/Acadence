# Canvas-managed workspace — 2026-12-07

These checks supersede the older implementation notes below.

- Java: 232 discovered, 228 passed, 4 environment-dependent tests skipped; no failures/errors. Added a real local HTTP gateway test verifying global sync/status routes without prior course membership.
- Python: 22 passed, 1 optional model HTTP fixture test skipped, inside Docker with a real pgvector database and isolated schemas. The local HTTPS Canvas fixture exercises paginated enrollment discovery, automatic memberships, syllabus/module/page/file/assignment indexing, omitted lock flags, repeated sync without duplicate IDs or timestamp churn, grade/comment updates, cached semantic and structured queries without Canvas traffic, user/job isolation, account binding, partial failures preserving prior pages, removals and inactive-enrollment denial.
- Node: 15 website/extension tests passed, including cookie restoration/CSRF, removal of manual course controls, sync without a selected course, token input clearing and the extension message boundary. JavaScript syntax and diff whitespace checks passed.
- Built and deployed backend/RAG images locally. Confirmed Flyway V6 applied and the running local provider generates 384-dimensional embeddings and evidence previews.
- `scripts/check-canvas-workspace.py` passed against the running Spring/RAG stack: temporary-user onboarding, global sync 202, validation 422, duplicate-click job reuse, owner-only status and membership checks. Temporary users/jobs were removed.
- The configured Gemini key was empty. No paid provider request succeeded or course content was sent to a model. `.env` now uses `MODEL_PROVIDER=local`, clearly labelled evidence preview. Generated tutoring answers require a configured provider/key and re-syncing for that embedding model.
- Version 0.2.0 extension ZIP rebuilt. No connected browser was available; actual Chrome interaction, visual rendering and real UMN token/scopes/CDN behavior remain unverified.
- Postman organization discovery was unavailable (`SecItemCopyMatching -50`); Orbit DNS lookup was unavailable. Provider assumptions were checked against official Canvas courses/submissions documentation. Runtime sync verification used the committed local HTTPS fixture rather than a live Canvas account or a published Postman mock.

Reproduce the full Python verification (runs fixture HTTPS on container port 443 and creates/drops only random schemas):

```sh
docker compose run --rm -T --no-deps -v "$PWD:/workspace:ro" \
  -e MODEL_PROVIDER=local -e PYTHONPATH=/workspace/rag-service rag \
  sh -c 'export ACADENCE_TEST_DATABASE_URL="$DATABASE_URL"; cd /workspace; python -m pytest rag-service/tests -q -p no:cacheprovider'
docker compose exec -T rag python < scripts/check-canvas-workspace.py
node --test chrome-extension/tests/*.test.js acadence-backend/src/test/frontend/*.cjs
```

Use only a development/test database for these checks. CI's disposable runner permits the HTTPS fixture's port 443; CI itself has not been run in this session.

---

# Verification — 2026-11-23

- Java: 223 tests discovered, 219 passed, 4 explicitly skipped, no failures/errors. Compiled and packaged into an executable JAR with Java 21. The skipped tests are full-application startup and existing PostgreSQL repository integration checks; they require a configured database/key environment.
- Python final default suite: 15 passed, 2 skipped, no failures. The optional HTTP fixture test also passed in a separate run before the fixture was stopped; the remaining skipped test requires PostgreSQL. Covers PDF/PPTX extraction, scanned/corrupt input rejection, page-aware chunking, local ranking, routing, JWT signature/audience/expiry checks, active membership checks, Canvas cross-host/lock/version rejection, invalid generated citations, and the actual HTTP model-provider client against the Postman fixture.
- The Python PostgreSQL integration test is implemented but unexecuted locally. It checks migrations, persistence, repeat ingestion, retrieval, cross-user/course isolation, account disabling and deletion. CI is configured with a disposable pgvector PostgreSQL service; CI has not been run in this session.
- JavaScript syntax and shell script syntax checks passed. Static UI HTTP response was 200. Browser discovery returned no available browser, so visual/interactive browser verification was not possible.
- Docker is not installed in this environment; the Compose build and full-stack startup have not been exercised locally.
- No live Canvas or model-provider credentials were supplied. Public API documentation and a local model fixture informed implementation. Live permission behavior, API account access, and generated-answer quality remain unverified.

Local tool workaround: downloaded isolated Java 21 and Python 3.12 runtimes under ignored `.runtime/`. The system Python had an incompatible libexpat; it was not modified. Temporary servers were stopped after verification.

# Chrome extension update — 2026-11-29

- Implemented a Manifest V3 floating panel and toolbar popup for the two explicitly allowed UMN Canvas hosts. No browser installation or Web Store publication was performed.
- Eight Node tests passed: Canvas URL validation, HTTPS/loopback backend restrictions, per-account/course mapping isolation, safe source links, credential-bearing request behavior, error handling, manifest packaging, and the trusted background-message boundary.
- Python: 18 passed, two skipped (database and optional provider HTTP fixture). New tests cover the authenticated Canvas-instance endpoint, explicit Canvas course filtering, and canonical page citations when Canvas does not supply `html_url`.
- Java: 219 passed, four database/full-stack tests skipped, no failures/errors. The gateway's new Canvas-instance route compiles with the existing authentication configuration.
- ZIP integrity and byte-for-byte agreement with the extension runtime source were checked. JavaScript syntax checks passed; the packaging script uses an explicit runtime-file allowlist.
- Browser discovery returned no available browser. Actual Chrome installation, visual interaction, Canvas iframe policy and live UMN credentials/scopes remain unverified. Installation and troubleshooting instructions are in `chrome-extension/README.md`.

## Retrieval/model mismatch repair — 2026-12-07

The running configuration expected `gemini-embedding-001:1536`, while the newly synced course resources had `local-hash-v1:384` embeddings. The previous model filter excluded their stored text. The selected course's original topic question was also missing from the overview detector. The Canvas download host allowlist was empty, independently preventing file imports.

- 23 Python tests passed, one optional model HTTP fixture test skipped, with PostgreSQL and the local HTTPS fixture. Added exact screenshot questions under a local-index/Gemini-query mismatch, credential-free preview, unmatched-query wording, preservation of vector models, and per-redirect download host checks with signed URL redaction.
- Read-only verification against existing data: the topic-list query returned passages for all seven active synced offerings with indexed content (including 14 passages for offering 4). No document text was printed, embeddings modified or provider calls made.
- The RAG image was rebuilt and activated after confirming no sync jobs were active. Provider selection was left unchanged. Live CDN completion still requires the exact blocked hostname; new sync errors expose that hostname only, not signed URLs.
