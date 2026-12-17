# Acadence Chrome extension

Manifest V3 course companion for `https://canvas.umn.edu/*` and `https://umn.instructure.com/*`, using UMN maroon and gold.

## Run and install

1. Start Acadence with `docker compose up -d --build` from the repository root. Set `CANVAS_BASE_URL` in the untracked `.env` to your institution's HTTPS origin. Configure exact `CANVAS_DOWNLOAD_HOSTS` for any required Canvas file CDN.
2. Open `chrome://extensions`, enable Developer mode, and load this directory unpacked. Alternatively extract `dist/acadence-chrome-extension.zip` and load its directory.
3. Refresh Canvas and open **Ask Acadence**, or use the extension toolbar popup.
4. Sign in with your Acadence account. No administrator promotion, manual course creation or enrollment is needed.
5. Click **Sync materials**, enter your personal Canvas access token and start sync. It discovers all active student courses, assignments, grades, textual submission comments, pages, syllabi, module references and supported files.
6. Watch the progress and final **Sync completed** message. Expand the report for failed or skipped sources. Select a discovered course and ask a question. The current Canvas course is selected automatically when a matching synced course exists.

When updating, click **Reload** in `chrome://extensions` and refresh Canvas. Replace extracted ZIP contents first if installed from ZIP. Version 0.2.0 removes the previous Connect token/course mapping controls.

## Sync and data

The token is sent to the selected Acadence server for this sync and cleared from the input. The worker holds it in memory while processing; it is not stored in the database or extension storage. Closing the panel does not stop accepted server work. Job IDs are retained in browser session storage so reopening resumes progress checks. Service restarts mark interrupted jobs failed; start a new sync to retry.

Courses come from Canvas active student enrollments, excluding concluded courses. Stable Canvas IDs and content hashes prevent duplicate records. Unchanged file timestamps and embedding models skip downloads and embedding work. Assignment/grade/comment changes update existing owner-scoped records. Failed categories preserve their prior snapshot and appear in the report; successful complete listings reconcile removals.

Questions read your own database snapshot and do not need a Canvas token. Permission changes are reflected on the next successful sync, not on every query. Other users cannot access your personal materials, grades or feedback. Changing to a different Canvas user on the same Acadence account is rejected.

PDF, PPTX, text, HTML and DOCX files are supported for Canvas sync. VTT and SRT captions are supported. Legacy PPT, unconfigured audio, video and OCR-only PDFs are reported as skipped or failed. Textbook titles/links are indexed from syllabus/pages/modules; external textbook bodies and audio transcripts are not downloaded. Uploaded personal documents still accept PDF/PPTX.

## Security and permissions

The Canvas content script only creates a button and an extension-owned iframe; no passwords, Canvas cookies or page contents are read. There is no OAuth flow or bypass for institutional token restrictions. Acadence bearer credentials remain in `chrome.storage.session` restricted to trusted extension contexts. Only the Acadence server origin persists in local storage. Session expiry clears session credentials. Tokens are never sent in page messages.

Requests originate from the extension with explicit Chrome host permissions, omit cookies and reject redirects. Use HTTPS for remote Acadence servers; HTTP is allowed only on localhost/127.0.0.1. Canvas API bearer tokens are never forwarded to file CDN download URLs. Course source links are limited to the configured course's HTTPS Canvas origin. Model content and records are rendered as text.

## Troubleshooting

- Reload the extension and refresh Canvas after updating.
- No courses: check the sync report and whether Canvas lists an active student enrollment. Completed, unpublished or date-restricted courses are excluded.
- Canvas denied a request: check token validity, scopes and course visibility. The sync needs profile, courses, assignments, own submissions/comments, modules/items, pages and files read access.
- Partial sync: open the report. Failed categories can be retried; unsupported files, missing OCR or external textbook access are not silently claimed as indexed.
- No matching evidence: check Your materials in the workspace and sync after changing embedding providers/models. Try a topic present in indexed sources.
- Server unavailable: check the selected server URL, Chrome host permission and Docker services. Canvas embedding policy may require using the toolbar popup instead of the floating panel.

## Verify and package

```sh
node --test chrome-extension/tests/*.test.js
python3 scripts/package-extension.py
```

See [sync contract](../docs/canvas-sync-contract.md) and [verification](../docs/verification.md). Automated tests use fixtures; they do not validate your real UMN token or course data.
