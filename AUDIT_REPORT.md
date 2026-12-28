# Shwas engineering and security audit

Reviewed 22 December 2026. Overall assessment: **Needs Improvement** for public
deployment. The verified local prototype is substantially better protected after
the fixes below. This is an engineering review, not a security certification or
proof of scientific validity.

## Scope and architecture

The audit covered repository structure and configuration, startup scripts, active
React pages and map rendering, FastAPI routes, administrative authorization,
community uploads/moderation, alert ownership, source selection and provenance,
AQI/forecast boundaries, model loading, operational records, migration structure,
maintenance/restoration scripts, dependency advisories, and existing tests.
The earlier unused-file cleanup was present at baseline and was preserved.

The active stack is React/Vite/MapLibre/Recharts, FastAPI/Python, MySQL, and local
SQLite community/alert stores. `src/main.jsx` mounts the resident/ward-office app.
`backend/app/main.py` assembles the combined API and background workers;
`app/operations_api.py` can also serve ward operations separately.

OpenAQ/CPCB observations pass through import, normalization, source reconciliation
and qualified hourly/AQI storage. Stored bulletins feed the UI independently of
inference. Weather and eligible historical inputs feed the checksum-verified model
bundle. Ward/model estimates, nearby references, retained records, and original
source measurements retain separate labels. Spatial source snapshots support
inspection context. They do not establish confirmed burning or installed sensors.

MySQL operating resources have revisions/history; plans and events retain approval,
completion and shift evidence. Administrative APIs use the existing shared desk
credential. That is a pilot access mechanism, not individual officer identity.

The file inventory and Python syntax scan covered all present tracked Python
files. Manual review focused on critical execution paths and contracts; large
historical reports/datasets were reviewed for their role and references, not every
stored value. No claim is made that every possible defect has been found.

## Confirmed findings and fixes

Locations below refer to the final implementation. Regression tests are in
`backend/tests/test_audit_security.py`, `backend/tests/test_audit_data.py`, the
frontend utility tests, and the isolated browser check noted below.

| ID | Severity | Location | Trigger and impact | Implemented fix / evidence |
| --- | --- | --- | --- | --- |
| A01 | High | `backend/requirements.txt`; `app/security.py:19` | Installed Starlette 1.7.0 was within the affected multipart charset-parser range. Public form endpoints exposed that parser. | Installed 1.11.2, required at least 1.11.0, and reject top-level multipart charset parameters before parsing. Small benign-header regression; no resource-exhaustion probe. |
| A02 | Critical advisory / deployment-dependent exposure | `frontend/package.json`; `package-lock.json` | Vite 8.3.1 and source-map-js 1.2.1 matched registry advisories. Vite's critical advisory concerns an exposed development server; Shwas binds locally by default. | Updated Vite to 8.3.7 and source-map-js to 1.3.0. Registry audit reports zero known frontend vulnerabilities; build/browser checks pass. |
| A03 | Critical advisory / package-dependent exposure | `backend/requirements.txt`; `constraints.txt` | Installed certificate, image, locking and telemetry/build dependencies matched published advisories. | Updated reviewed packages and recorded security floors. Scanned the installed application dependency closure; two no-fix findings remain, detailed below. |
| A04 | High | `app/security.py:11`; `Start-Shwas.ps1` | Arbitrary `X-Forwarded-For` values changed report/signup quota identity and allowed repeated votes. | Hash the ASGI peer identity; disable proxy headers in the local launcher. Tests vary the forwarding header while confirming quotas and vote uniqueness remain enforced. |
| A05 | High | `app/community.py:243`, `:408` | Voting on hidden/rejected reports returned their descriptions/photos. Known photo URLs remained public after moderation, with a seven-day cache lifetime. | Enforce public visibility on voting and photo reads. Officer access uses header-authenticated blobs; photos use `no-store`. Tests cover public-to-hidden transitions and authorized access. Previously cached copies on other clients cannot be remotely revoked. |
| A06 | Medium | `app/alerts.py:557`; `src/utils/features.js` | Subscription management tokens appeared in GET URLs and could enter access logs. | New frontend reads use `X-Subscription-Token`. Legacy query tokens remain accepted for compatibility. Protected responses use `no-store`; ownership tests reject missing/wrong tokens. |
| A07 | Medium | `app/stream.py:31` | Unauthenticated callers could trigger collection and network diagnostics; diagnostic responses also expose redacted operational logs. | Require the desk credential for sync and live-health diagnostics. Public health/readiness/source/freshness endpoints remain available. Tests use a mocked collector and never start ingestion. |
| A08 | High | `src/utils/mapMarkup.js`; `components/ShwasMap.jsx` | Station names, ward/reference descriptions and marker titles were interpolated into HTML. Upstream text could become executable markup in the app origin. | Escape text and attribute boundaries, derive colors locally, and use existing text-only popup construction where applicable. Malicious-string unit and browser DOM tests pass. |
| A09 | High | `app/security.py:19`; both API entry points | Upload length checks ran after form parsing and trusted Content-Length; chunked requests could bypass the aggregate limit. | Apply declared-length and streamed-byte limits before parsing: 26 MiB report uploads, 9 MiB resolution uploads, 1 MiB other mutations. Tests cover invalid lengths, oversized declarations and length-free streams. |
| A10 | Medium | `app/community.py:90`, `:149`, `:166`, `:357` | Pixel warnings did not enforce the documented maximum; image/SQLite work ran on async request handlers; failed DB writes could leave unattached photos. | Enforce pixel bounds and decoder allowlists, run synchronous upload handlers in FastAPI's worker pool, and clean up only new files on failed transactions. JPEG/PNG/WebP metadata stripping, unsupported formats, pixel limits and rollback cleanup are tested. |
| A11 | Medium | `app/community.py:229`, `:274`, `:357` | Retrying resolution rewrote the resolution time; reopening retained active resolution fields; rejected reports still appeared in public aggregate counts. | Make repeated status transitions idempotent, clear active resolution fields on reopening, preserve status events, and apply visibility rules to summary counts. Isolated SQLite tests verify receipts and timeline. |
| A12 | Medium | `app/time_utils.py`; bulletin/provider/forward-validation helpers | Removing timezone information without UTC conversion shifted offset timestamps. Best Time treated naive strings as the machine's local timezone. | Normalize explicit offsets to UTC before producing MySQL timestamps; treat established naive UTC inputs consistently. Offset, aware-object, zero-value and native-unit tests pass. No stored source rows were rewritten. |
| A13 | Medium | `app/services/context.py:8`; `app/main.py:307`, `:339` | An unknown requested station silently selected another monitor. Empty verified-coordinate sets crashed context lookup. Coordinate routes lacked consistent domain bounds. | Reject unknown station IDs, handle absent weather coordinates, and validate coordinate bounds before data access. Tests assert that no substitute station inference occurs. |
| A14 | Medium | `app/best_time.py:32` | Invalid timestamps failed normalization; duplicates counted as additional hours; conflicting duplicate records could select unsupported advice. | Skip invalid records, deduplicate identical hours, and leave a gap for conflicting hours. Tests preserve measured zero and normalized target times. |
| A15 | Medium | `app/trends.py:39` | Infinite AQI values passed the old NaN-only guard, could qualify a reporting day, and could crash rounding. | Require finite nonnegative values. Tests confirm invalid hours cannot meet the 12-hour day requirement. |
| A16 | Medium | `src/utils/geo.js`; `components/ShwasMap.jsx` | Frontend point-in-polygon functions ignored holes, unlike the backend; an excluded area could be assigned to a ward or accept a map query. | Use one hole-aware helper for Polygon and MultiPolygon shapes, including map click checks. Geometry regression tests cover interior, holes and outside points. |
| A17 | Medium | `src/utils/coreApi.js` | A successful HTTP response with malformed JSON became `{}`, hiding a protocol failure as empty data. | Raise an explicit response error; preserve real HTTP errors. Regression test covers malformed successful responses. |
| A18 | Medium | `src/pages/ReportsDesk.jsx` | A queue refresh completing after Lock called `setAuthed(true)` and redisplayed the desk. | Version refreshes, invalidate them on lock, and clear desk state. Browser test delays the response until after Lock and confirms the gate remains locked. |
| A19 | Medium | `src/hooks/useDialog.js`; alert/resolution dialogs | Keyboard users could Tab outside modal dialogs, and closing did not reliably return focus. | Trap forward/reverse Tab, support Escape, restore opener focus, and restore scrolling. Desktop browser checks exercise both dialogs. |
| A20 | Low | `src/utils/community.js`; ward/operations components | ImageBitmap handles were not closed; blocked session storage prevented a valid ward-desk login; an effect captured a stale expiry callback. | Close bitmap resources, retain in-memory authorization when storage is unavailable, and use a stable callback with complete effect dependencies. Existing flow tests/build remain passing. |
| A21 | Medium | `app/data_catalog.py:61` | Formula-like CSV values preceded by whitespace bypassed the export guard. | Neutralize formula prefixes after leading whitespace. Parameterized export tests cover ordinary, tab and carriage-return prefixes. |
| A22 | Medium | `src/utils/operations.js` | The documented `VITE_OPERATIONS_API` setting was ignored by the active client. | Honor the configured operations base, with the combined API as fallback. Combined-app browser checks and the production build pass. A separately deployed operations server was not started. |

No AQI breakpoints, averaging/completeness policies, station exclusions, model
routes, trained weights, or scientific thresholds were changed. All fixes concern
request/data boundaries, presentation, authorization, resource handling or tooling.
Subscription ownership also rejects non-ASCII invalid tokens normally, without
the string-comparison exception that previously produced an internal error.

## Dependency evidence

| Package | Before | Verified after |
| --- | --- | --- |
| Starlette | 1.7.0 | 1.11.2 |
| Vite | 8.3.1 | 8.3.7 |
| source-map-js | 1.2.1 | 1.3.0 |
| Pillow | 12.3.0 | 13.0.0 |
| certifi | 2026.7.22 | 2026.11.20 |
| filelock | 4.0.9 | 4.7.0 |
| opentelemetry-api | 1.45.0 | 1.46.2 |
| setuptools | 84.0.0 | 84.2.1 |

Pillow's major-version change is specifically justified by its security fixes;
tests verify all three supported upload formats, metadata removal, rejection and
moderated retrieval. Python updates were installed in the project virtual
environment; inherited system packages were not uninstalled or changed.

Current advisory sources:

- [Starlette multipart charset advisory](https://github.com/Kludex/starlette/security/advisories/GHSA-g2cf-gvmv-xqv6).
- [Vite development-server advisory](https://github.com/advisories/GHSA-p4f5-76q4-ffq7) and [source-map-js advisory](https://github.com/advisories/GHSA-68fv-2mgg-jv7q).
- [certifi advisory](https://github.com/advisories/GHSA-6q48-6c7w-9gw2).
- The Python dependency scan queried the [OSV API](https://osv.dev/docs/) for 50 installed application/transitive packages. Missing packages: zero. These results cover published advisories, not unknown vulnerabilities or all unrelated packages inherited from system Python.

### Remaining dependency findings

1. **LightGBM 4.7.0 — High advisory:** [GHSA-fhjh-xqqj-cjf5](https://github.com/advisories/GHSA-fhjh-xqqj-cjf5) has no published patched version at review time. Its trigger requires a crafted model and SHAP prediction. Shwas loads a local checksum-verified production artifact and exposes no model-upload endpoint. This limits the reviewed remote input path; it does not make untrusted model files safe. Keep the model directory and checksum under trusted filesystem control and monitor the upstream fix.
2. **Pillow 13.0.0 — Moderate advisory:** [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) has no published patched version at review time. It concerns ImageMath integer division/modulo. Shwas does not use ImageMath, and uploads are restricted to JPEG/PNG/WebP decoding followed by JPEG encoding. No reviewed route reaches the described operation. Keep monitoring upstream; the package scan remains flagged.

## Air-quality and model integrity

Source timestamps and native gas units are preserved by the regression tests.
Measured zero remains distinct from missing values. Historical references, retained
records and estimates keep separate identities. Forecast gaps and unsupported
ranges remain unavailable rather than fabricated.

The code's rolling windows and minimum-pollutant/particulate gates were reviewed
against the existing implementation and tests. The government-hosted
[CPCB calculation overview](https://www.airquality.cpcb.gov.in/ccr_docs/How_AQI_Calculated.pdf)
describes 24-hour and CO/O3 eight-hour averaging and minimum pollutant coverage.
The direct PDF fetch was unavailable during this audit; search-index text and
project evidence are not a fresh independent certification of every formula.
High-ozone method limitations and omitted Pb remain explicit project limitations.

The production checkpoint checksum remains
`93ef396073e7d09050410ce21100ae3d4685e3fdc6d59f50e9877f5e7f95ded9`.
No training, promotion, model replacement, live forecast registration or rewrite
of source observations was performed. Existing historical model scores were not
reinterpreted as current prospective or spatial validation.
The checkpoint was also loaded successfully with database access blocked in a
smoke check; its checksum and seven retained candidate identifiers were verified.

A separate read-only runtime diagnostic succeeded: 26 station records, 26 station
reviews and reconciled inputs are present. At the database clock
`2026-12-22T18:24:04.694Z`, the most recent stored OpenAQ observation was
`2026-12-20T17:30:00Z` (about 49 hours old); the latest successful stored attempt
completed at `2026-12-20T19:02:33.618Z`. These are historical ingestion receipts,
not evidence of fresh observations or of a current upstream outage. No collection
was triggered. The UI must continue to disclose original dates while records age.

## Performance and maintainability

Heavy image work now runs in worker threads rather than the event loop. Bitmap
resources are explicitly released. Duplicate frontend geometry implementations
were replaced with one tested helper. The unused comparison index and an effect
dependency warning were corrected. There was no broad application rewrite.

The final build still contains substantial map and chart bundles: approximately
1.12 MB minified MapLibre/map code and 757 KB in the main JavaScript chunk, before
compression. These remain profiling/splitting candidates. No live database latency,
cold forecast throughput, memory reduction or production p95 improvement was
measured, so no such performance improvement is claimed.

## Verification

Baseline: 296 backend tests plus 750 subtests, 54 frontend tests, and production
build passed. Baseline lint produced warnings.

Final checks:

| Check | Command / method | Result |
| --- | --- | --- |
| Backend | From `backend`: `.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider` | 324 tests and 750 subtests passed; no failures. |
| Frontend | From `frontend`: `npm test` | 60 tests passed; no failures. |
| Lint | `npm run lint` | Exit 0; 12 remaining warnings concerning effect/state synchronization and Fast Refresh exports. |
| Build | `npm run build` | Passed with Vite 8.3.7; large-chunk warning remains. |
| Browser | `node .local/audit-browser.cjs` | Passed desktop/mobile fixture checks; zero uncaught page errors. |
| Frontend advisories | `npm audit --json` | Zero known vulnerabilities in the updated lockfile. |
| Python advisories | Installed application closure queried through OSV | 50 packages checked, none missing; two remaining no-fix advisory findings described above. |
| Dependency consistency | `python -m pip --isolated install --dry-run --no-index --disable-pip-version-check -r backend/requirements.txt` using the project interpreter | Requirements and security constraints resolve from installed packages. |
| Model integrity | Checksum comparison and `SelectedService.artifact()` with DB connections blocked | Successful load; checksum unchanged; seven retained candidates. |
| Read-only runtime | `app.services.runtime.readiness()` and source-attempt metadata queries inside read-only MySQL transactions | Model/database setup checks passed: 26 stations, 26 reviews, inputs present. Newest stored OpenAQ observation was about 49 hours old; this is not a freshness pass. |
| PowerShell | Parser checks for Setup/Start/Stop scripts | Zero syntax errors. |
| Source/diff | Python syntax scan, relative-import/static-data checks, `git diff --check` | Passed. |

Two dependency deprecation warnings remain in backend tests: FastAPI's use of
OpenTelemetry's old logs module, and the Starlette/httpx test-client interface.
No application failure was suppressed to obtain passing checks. An intermediate
new security test failed because its collector mock lacked status metadata; the
fixture was corrected and the complete suite rerun successfully.

Tests use temporary SQLite stores and mocked collection/messaging; the browser
uses intercepted API fixtures and a fixture basemap. These checks never write to
the live database or send WhatsApp messages.

The isolated browser check is `.local/audit-browser.cjs`, with results in
`.local/audit-browser-results.json`. It checks resident map overlays, unavailable
Best Time/compare states, all 24 wards, desktop/moderation flows, authenticated
hidden photos, the delayed-refresh lock race, modal keyboard behavior, and four
non-map pages at 390px. Screenshots were inspected. This does not verify real map
tiles, live upstream freshness, or actual field operations.

Changed production files are grouped by purpose in the findings table: API
boundaries/security, timestamp/data helpers, frontend map and desk/modal handling,
startup proxy configuration, dependency requirements/constraints and lockfile.
New regression files cover those changes. `README.md` and `RUNNING.txt` document
the access/configuration changes; this report records their limits. Earlier
cleanup deletions and its two documentation edits were preserved separately.

## Remaining work and deployment limits

| Priority | Work | Reason / limitation |
| --- | --- | --- |
| High | Resolve/monitor the two no-fix dependency advisories above. | Their described triggers are constrained in the reviewed app, but the dependency scan is not clean. |
| High | Design individual accounts, officer roles, credential rotation and administrative attempt limits before public deployment. | The current desk credential is shared; there is no complete identity/audit attribution system or distributed authentication rate limit. |
| High | Establish consent/ownership verification and delivery controls for a real messaging service. | The explicitly retained pilot flow skips OTP. No actual provider delivery was tested or enabled by this audit. |
| High | Exercise schema migrations, restoration and operations against a separate test database. | Read-only database availability was verified; no live MySQL writes or migration execution were performed. Unit tests do not replace write/concurrency/integration evidence. |
| Medium | Use a reproducible isolated Python environment and a deployment lock/CI process. | Setup currently inherits system packages, and requirements are ranges rather than a complete platform lock. `requirements-dev.txt` now explicitly supplies pytest for fresh test environments. |
| Medium | Configure HTTPS, trusted proxy peers, production serving, request/concurrency limits and monitoring for the actual hosting environment. | The current launcher is a local pilot, with per-process worker limits. No deployment was performed. |
| Medium | Validate current upstream behavior and model quality independently. | Stored OpenAQ observations were about 49 hours old at the read-only check. No live OpenAQ/CPCB/weather/FIRMS collection was triggered. Historical reports do not prove today's freshness, prospective accuracy, independent spatial validity or treatment effects. |
| Medium | Profile map/chart bundles and remaining effect warnings with representative workloads. | Build size warnings remain; no production benchmark or long-running load test was performed. |
| Low | Complete translation and accessibility review beyond the tested dialogs/layouts. | Several active pages contain English strings; browser checks are not a complete screen-reader, contrast or device matrix. |
| Low | Retire legacy query-token compatibility in a versioned API change. | New clients use headers, but old clients can still place management tokens in URLs. |

Configuration files and live data were preserved. No credentials were included in
the report. A tracked-source literal scan found no credential candidates under
its tested pattern; that limited scan is not a complete secret-history audit.

## Health assessment

| Dimension | Assessment | Evidence |
| --- | --- | --- |
| Functional correctness | Good within verified scope | Broad existing regressions, new data/security tests, isolated browser flows and read-only MySQL setup checks. Write workflows and fresh upstream integration remain unverified here. |
| Security | Needs Improvement for public use | Confirmed boundary issues fixed and available dependency fixes installed; two upstream findings and pilot identity controls remain. |
| Data trustworthiness | Good engineering safeguards; scientific limits remain | Separate source/reference/estimate semantics, timestamp/unit/zero tests and unchanged model/calculation policies. No new predictive validity claim. |
| Deployment readiness | Needs Improvement | Local environment, shared credential, remaining advisories, untested fresh migration/restore and no production load/delivery verification. |
