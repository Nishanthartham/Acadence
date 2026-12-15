# Assistant API contract

Application routes accept the existing Acadence Bearer JWT or the website's HttpOnly session cookie. Cookie-authenticated writes require the CSRF header. Offering IDs are positive BIGINTs, not UUIDs. The internal service verifies the same RS256 signature, issuer, audience, expiry and live database membership/account status. It is not published outside the container network.

- `POST /api/v1/assistant/canvas/sync`: `{canvas_token}` → HTTP 202 `{job_id,status}`; discovers and syncs all active student courses. Duplicate clicks return the owner's active job.
- `GET /api/v1/assistant/canvas/jobs/{uuid}`: owner-scoped job status, progress, result counts, errors, skips and timestamps.
- `GET /api/v1/assistant/canvas/instance`: configured Canvas origin.
- `GET /api/v1/assistant/offerings`: the current user's active synced courses, Canvas identifiers, term name and last complete sync timestamp.
- `GET /api/v1/assistant/{offering}/resources`: owner's uploaded and synced resource metadata.
- `GET /api/v1/assistant/{offering}/records`: owner's cached assignments, grades, textual comments and last complete sync timestamp.
- `POST /api/v1/assistant/{offering}/query`: `{question}` → `{answer,sources,route,mode,evidence_status,last_synced_at}`. Uses owner-scoped DB snapshots. `mode=no_evidence` explicitly identifies a response without evidence. Legacy optional Canvas fields remain accepted; new managed courses do not use them.
- `POST /api/v1/assistant/{offering}/ingest`: `{title,filename,content_base64}`; personal PDF/PPTX up to 15 MiB.
- `DELETE /api/v1/assistant/{offering}/resources/{uuid}`: remove an owned resource and chunks; a subsequent Canvas sync can restore a removed Canvas source.
- `GET /api/v1/assistant/{offering}/jobs/{uuid}`: owned ingestion status.
- `POST /api/v1/assistant/{offering}/canvas/sync`: legacy single-course compatibility route, not used by the new UI.

See [full sync semantics](canvas-sync-contract.md). Data reflects the last sync; queries do not revalidate remote permissions. Active Acadence accounts and course access are checked against the database. Inactive synced enrollments are excluded. No unrestricted SQL is generated.

Errors: 401 invalid JWT; 403 inactive account/no membership; 404 inaccessible resource/job; 413 oversized input; 422 invalid input/document; 502 upstream/provider failure; 503 missing configuration. Asynchronous sync failures are recorded in the job with `status=failed`; category failures produce `status=partial` with details. Internal routes use the `/rag` prefix. `/health` is liveness only.

`GET /api/v1/users/me/roles` still supplies the Admin badge. Manual course/member APIs remain compatible, but creation/enrollment controls are no longer present in the UI.

Website sessions: `GET /api/v1/auth/csrf` issues a CSRF cookie and returns the masked token/header name. `POST /api/v1/auth/session` requires that CSRF header, authenticates credentials, and sets `ACADENCE_SESSION` (HttpOnly, SameSite=Lax, Path=/api, lifetime equal to JWT expiry). Its JSON contains only userId/expiresIn. `POST /api/v1/auth/logout` requires CSRF and expires the browser cookie, even when the JWT has expired. It does not revoke a copied JWT before its expiry. `POST /api/v1/auth/login` remains the bearer-token login for the extension.
