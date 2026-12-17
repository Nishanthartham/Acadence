# Acadence retrieval audit · December 15, 2026

**The local database has no Canvas file documents for any of the seven active offerings.** In CSCI 5707 the syllabus includes a team named B+ Tree. A project roster and the schedule do not establish how an index works. A new authenticated sync is needed to recover lecture files. The running services and real student data were left untouched.

## What failed

The extension sends a selected internal offering ID through Spring's AssistantController. FastAPI checks the JWT and active membership. The normal extension sync calls workspace.sync_all and sync_course. The older canvas._sync is a separate, smaller importer. V5 stores owner-scoped resources and variable-length pgvector chunks. V6 binds an Acadence owner to an institution and Canvas account and maps Canvas courses to internal offerings. Submission scores live in canvas_assignments.data under submission.score. Canvas totals live in canvas_enrollments.grades.

The December 11 job was partial. It reported 7 courses, 45 assignments, 3 updated resources, 89 unchanged, 12 unsupported files and 114 issues. The issue totals were 102 blocked file-specific CDN hosts, 3 invalid embedding responses, 4 access denials and 5 other Canvas API failures. The previous two jobs were also partial. The old reports lacked counts for complete discovery, downloads and parsing. Some errors refer to a category or feedback request. Dividing them by the number of resources would give a misleading failure rate.

| Offering | Stored resources | Chunks | CDN errors | Embedding errors | API errors | Skips |
|---|---:|---:|---:|---:|---:|---:|
| 2 | 30 | 31 | 42 | 1 | 0 | 3 |
| 3 | 21 | 22 | 43 | 1 | 0 | 9 |
| 4 · CSCI 5707 | 8 | 14 | 17 | 1 | 1 | 0 |
| 5 | 1 | 1 | 0 | 0 | 2 | 0 |
| 6 | 3 | 3 | 0 | 0 | 2 | 0 |
| 7 | 16 | 16 | 0 | 0 | 2 | 0 |
| 8 | 16 | 16 | 0 | 0 | 2 | 0 |

Storage counts are a snapshot across sync attempts. The last job alone cannot account for every persisted row. No empty chunks or vector dimensions inconsistent with the stored model suffix were found. Both 384-dimensional local hashes and 1536-dimensional Gemini embeddings exist. The local configuration provides evidence previews. It cannot generate a tutoring answer.

Before the patch, the B+ tree replay returned six passages. A grade question returned six passages and an 18,182-character preview. The question about today's topic returned all 14 chunks. The old generator accepted an in-range citation to poetry for a claim about trees. A mocked duplicate embedding index also passed. The historical provider response bodies are unavailable, so the precise cause of the three reported embedding failures remains unverified.

## Implementation

| Files and functions under rag-service/app | Changes |
|---|---|
| canvas.py · Canvas.items, download | Resolve relative pagination links. Validate each HTTPS hop. Allow the observed UMN tenant and cluster pattern plus explicitly configured exact hosts. Send a bearer credential only on the initial trusted Canvas file download endpoint. |
| workspace.py · sync_all, sync_course | Follow nested course pages and embedded resources with cycle detection. Try direct linked resources even if a listing fails. Isolate missing files. Include announcement discussions. Validate submission identity when present. Persist assignment records separately from embedding. Index assignment descriptions without grades, answers or comments. Suppress failed versions and retry on sync. |
| documents.py · parse, chunks | Sort PDF extraction and slide shapes, include groups and tables, handle caption files and optional local speech transcription. Preserve page boundaries and the existing 2,400-character limit with 400-character overlap. |
| models.py · model_id, embed | Namespace remote vectors by provider, model and dimension. Validate response shape, count, indices, finite values and dimensions. Retry mixed-index batches one input at a time. Reject duplicates. HTTP request logging avoids signed URLs. |
| store.py · ingest, retrieve, dated, next_exam | Validate vector dimensions before comparison. Keep the six-result fusion limit and cosine cutoffs. Require lexical support for local hash matches. Filter administrative material before ranking concept questions. Match symbolic terms and numbered lectures. Use body evidence for textbooks. Distinguish schedules from explicit recaps. Carry resource, course, version, chunk and location metadata. Exclude legacy assignment JSON from semantic retrieval. |
| records.py · route, lookup, select | Use parameterized read-only SQL with active owner and course scope. Filter typed timestamps, submission state, percentages and lost points. Use Canvas's computed current totals, including zero. Preserve absent scores and dates. Cross-course requests use active same-origin enrollments. Semester queries use the selected offering's term. |
| main.py · query and models.py · generate | Bypass retrieval and generation for structured answers. Use authorized records to expand hybrid retrieval. Require a citation per claim, verify exact excerpts or request an entailment check on paired evidence, and return only used sources with contiguous numbering. Abstain if validation fails. |
| chrome-extension/panel.js and Spring static/app.js | Render actual page or slide labels only when available. The extension checks the selected Canvas course and origin before making a link clickable and shows per-course sync diagnostics. |

No schema migration was required. Existing content hashes, sync status, source timestamps, job JSON and chunk IDs cover the added metadata. Remote vectors using old model identifiers remain searchable by text until resync. A failure of an entire listing preserves the prior snapshot. Permissions and data can remain outdated until another successful sync.

## Validation and limits

[Machine-readable question results](rag-evaluation.json) contain expected behavior, selected methods, IDs, chunk positions, scores, answers or redactions, citations, timing and failure fields. Snapshot excerpts, user identifiers and private records are withheld. The fixed evaluation clock is December 15 at 4 pm in Chicago.

- 30/30 behavioral checks passed, comprising 26 snapshot cases and four isolated fixtures (26 and 28–30). Seven responses were evidence previews, four were direct SQL results and 19 returned missing evidence, empty selections or clarification. This includes all four real hybrid cases. Their unsupported study recommendations were withheld.
- Six annotated retrieval cases (1, 2, 3, 10, 13, 28) had mean precision and recall at the returned depth of 1.00 and MRR of 1.00. All 15 displayed references resolved to stored evidence and all 14 references in annotated cases were relevant. The first run failed case 13 because three unrelated chunks accompanied the correct exam entry. Date selection removed those extra references. Overlapping passages and shared syllabus cases limit generalization.
- The textbook matched syllabus chunk 0. The syllabus schedules Data Privacy on December 15. Delivery remains unconfirmed. The next exam's coverage appeared in chunk 3. No indexed lecture evidence supported cases 4–9. An independent fixture distinguished an indexing slide on page 2 of a deck from a plain B-tree document. A separate generated hybrid fixture selected only the supporting file and preserved its Canvas ID and canonical URL.
- Seven structured checks passed. The snapshot had 45 assignment rows, 37 populated submission scores and 25 due dates. All active enrollments had current totals, but none had a last complete sync timestamp. Independent SQL checked semester and course totals, lowest percentage and date-filtered selections. Fixtures cover nonempty date windows, missing scores and dates, percentage versus points lost, removal and account isolation. No real grades or submissions were modified.
- Mean local query function time was 10.51 ms and mean measured retrieval time was 5.33 ms. These exclude browser, gateway and external generation latency. The controlled failure fixture processed 3/4 resources, with two file downloads, three parsed resources, three chunks and three embeddings. Its 25% failure rate is intentional. The HTTPS fixture separately verified nine successful resources and zero re-embeddings on an unchanged sync.
- Python had 39 passes and one optional model test skipped in Docker, then 38 passes and two PostgreSQL tests skipped with the local HTTP provider fixture. All 40 distinct tests ran across those two environments. Java had 228 passes and four skipped environment-dependent tests. Node had 16 passes including extension DOM simulation. The extension ZIP was rebuilt.
- Live UMN synchronization, a live model, actual speech inference and an installed Chrome session were unavailable. No Canvas credential was persisted and the provider key was empty. The audio test uses a stub. Provider-backed paraphrase verification is probabilistic. Generated factual accuracy, completeness, claim faithfulness and live end-to-end latency remain unmeasured. A preview with valid references is not a validated generated answer.

## Repeat the checks

From the repository root with the existing local development Compose database and RAG image, run the following command. The fixture creates and drops only its own randomly named schema. The replay expects the inspected CSCI 5707 snapshot. Recheck annotations after refreshing it.

```sh
docker compose run --rm --no-deps -T \
  -e MODEL_PROVIDER=local -e OPENAI_API_KEY= -e GEMINI_API_KEY= \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$PWD/rag-service:/work/rag-service:ro" \
  -v "$PWD/acadence-backend/src/main/resources/db/migration:/work/acadence-backend/src/main/resources/db/migration:ro" \
  -w /work/rag-service rag python evaluate.py > /tmp/acadence-evaluation.json
node --test chrome-extension/tests/*.js acadence-backend/src/test/frontend/*.cjs
```

## Priorities

1. Rebuild the RAG and backend services, reload the extension and run Sync materials with an authorized Canvas session. Inspect result.audit per course and verify file counts and actual lecture passages. Investigate remaining 403s with the course owner. Avoid broad download wildcards.
2. Configure the intended provider before the next full embedding run. Re-evaluate with annotated lecture passages and independent human review of generated claims. Benchmark the extra verification request and singleton retries.
3. Prefer explicit dated lecture records over inferred schedule entries. Date parsing currently recognizes ISO lecture dates and limited term-qualified month/day schedules. Ambiguous or absent dates need clarification. Consider OCR and further coverage of large or image-only course resources.
