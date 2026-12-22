# Prototype reliability review

Reviewed against fetched `origin/main`, commit `3c60cb7`, on 20 December 2026.
The local branch already matched the latest pushed source. Existing uncommitted
collector reports and retained displays were present before this work.

## Assessment of the reported issues

| Finding | Assessment |
| --- | --- |
| Data/stations and CSV return 404 | Confirmed. `data_catalog.py` existed as an empty stub with `/api/v2/catalog` as its prefix. The frontend calls `/api/v2/data/stations` and `/api/v2/data/stations.csv`. Both are now implemented. |
| Dev-server startup is expensive | Correct mechanism: Vite serves source modules and transforms them on demand. The supplied browser timings, CPU and free-RAM measurements were not independently reproduced. The launcher now builds and serves the bundle by default; `-Dev` retains development mode. |
| Forecast is the right-panel bottleneck | Confirmed locally. A fresh endpoint request took 30.381 s before the input-loading fix; a repeat took 0.234 s with the new response cache. Profiling isolated substantial SQL loading and calibration work, rather than only model inference. |
| Best Time endpoint is always fast | The 105 ms figure can describe a warm request. Its code can call a full point forecast, which loads histories and generates donor forecasts on a cold request. Directory loading and the lazy page module also gate the frontend. This is not evidence that cold backend work is always fast. |
| Compare's missing last-year data is an error | Incorrect. Current database checks found five usable current-period days and zero last-year days for each of P/N and L, so no paired change can be calculated. The 364-day alignment and 12-hour daily completeness requirements are real. A cold comparison took 5.717 s during this review; warm timings alone understate cold SQL work. |
| Server process crashes | The available logs confirm snapshot IO failures, but do not establish an OS process crash or an out-of-memory kill. Shared model locks and long requests can appear as a disconnected server. Startup also previously exited if database initialization failed. |
| Sensor survey and waste checks are both live sensors | Incorrect. Survey candidates are derived from stored OSM public-site geometry. Waste checks contain mapped waste sites plus stored NASA FIRMS thermal observations. Neither establishes a confirmed waste-burning incident. |

## Causes found and changes made

- Implemented catalogue JSON and CSV using stored station bulletins and the existing
  maintained station registry. Unknown monitor types remain unconfirmed. A nearby
  station reference never counts as a station's own reading; measured zero survives.
- Replaced a shared `.json.tmp` filename with unique temporary files, a publication
  lock and bounded retry for Windows sharing violations. Cached results are not
  repeatedly written. The Vite watcher ignores generated displays to prevent API
  snapshot writes from triggering page reloads and additional requests.
- Added gzip and a ward response without geometry for the frontend, which already
  loads ward geometry separately. Full GeoJSON remains available by default.
- Added bounded station-response caching and shared simultaneous frontend GETs.
  Each caller receives its own parsed result and cancellation does not cancel other
  consumers. Requests have finite timeouts. Point caches have finite size.
- Map clicks fetch a current-only point estimate first. The panel requests its full
  forecast separately, so the initial estimate no longer waits for donor forecasts.
- Profiled a cold station forecast: about 19.98 s was in refresh, 15.46 s in
  concentration reading and 15.22 s in calibration feedback in that profiled run.
  The entire request decoded roughly 199,000 SQL rows. These timings overlap and
  must not be added together.
- Station forecasts now load full continuation history only for the selected
  station and the recent 73-hour window for neighbours. The selected station's
  frozen SARIMAX continuation is preserved, and loaded source rows remain in the
  input digest. Point forecasts requiring every donor's continuation still request
  full histories. Current-only spatial queries use bounded recent history.
- SARIMAX filtering stores only the required final state, reducing intermediate
  covariance memory. Existing chronological continuation tests pass.
- Rolling calibration feedback refreshes in a background thread. Until feedback is
  available, existing frozen calibrated bands are retained; no new rolling coverage
  claim is invented.
- Bulk forward validation and model retraining are opt-in for the prototype.
  Collection remains automatic. Set process environment variables
  `SHWAS_BACKGROUND_VALIDATION=1` and `SHWAS_AUTO_RETRAIN=1` to enable those jobs.
  Individual station forecasts still persist their receipts normally.
- Limited concurrent expensive HTTP requests to two. Excess forecast requests get
  a CORS-enabled 503 with `Retry-After: 3` while health and observation endpoints
  remain accessible.
- Database initialization retries in the background instead of terminating the
  HTTP server. `/ready` returns 503 until initialization succeeds. Added a five-second
  database connection timeout. SQLite connections now close after transactions.
- Fixed aware UTC serialization, which previously produced invalid dates such as
  `2026-12-20T05:17:35+00:00Z`. Also fixed frontend offset-date handling.
- Collector completion time now updates correctly. Survey polling is less frequent,
  optional layer requests do not overlap, and failed layers are no longer always
  labelled available.
- Survey selection previously placed 13 of 25 candidates in K/W and represented
  only four wards. Selection now cycles across wards that have eligible real sites,
  retaining the coverage-gap rule and 500 m spacing. A database-backed check produced
  25 candidates spanning all 24 wards. No coordinates were fabricated.
- Waste output now includes the last thermal collection attempt and per-feed result,
  in addition to each observation's original acquisition date.

## Live-source checks

At the first source check, OpenAQ collection had completed successfully at
`2026-12-20T04:33:13Z`; the latest available observation was `03:30Z`, approximately
108 minutes before that check. CPCB's latest request status was `request_failed`.
This confirms an operating OpenAQ pipeline, not that every source or station is fresh.

The waste-layer check found 15 mapped waste sites and eight stored thermal
observations. Both configured NASA feeds had successful collection records at
`2026-12-20T04:35:03.936Z` (three and two observations returned in that collection).
The API's five-day observation window can contain detections from earlier collections.
Clustering of genuine detections should not be corrected by relocating them.

## Endpoint checks with revised code

These are local FastAPI TestClient checks against the actual database, not browser
navigation benchmarks or production latency guarantees. Payload sizes are decoded;
gzip is enabled on the wire.

| Endpoint | Observed result |
| --- | --- |
| `/data/stations` | 200; 26 stations, 17 with current AQI at check time; 3.257 s on first catalogue load |
| `/data/stations.csv` | 200; 0.045 s after loading catalogue records |
| `/stations/latest-records` | 200; 0.146 s with shared bulletin cache warm |
| `/wards?include_geometry=false` | 200; 0.188 s, approximately 10.4 KB decoded |
| `/sensor-survey-candidates` | 200; 3.602 s; all 24 wards represented |
| `/waste-burning-checks` | 200; 0.435 s; both NASA feed collection statuses stored |
| `/forecast/1`, after scoped loading | 200; 13.468 s cold, 0.100 s repeated; 12,381 input rows |
| `/context` for station 1 | 200; 0.057 s after loading that station |
| `/trends/compare?wards=P/N,L&days=7` | 200; 5.717 s cold; zero paired last-year days |

Cold forecasts remain substantial work, and a cold point forecast may still need
full donor histories. The supplied DOM/load timings, year-long upstream history,
continuous uptime and actual WhatsApp delivery were not established by these checks.
Restart the existing local services to load the revised code.

## WhatsApp prototype configuration

Area selection is explicit. Prototype signup is active without an application OTP
and attempts one area-specific welcome/test message. Without a configured messaging
provider, it reports preview mode and does not claim to send a message. Transient
connection failures no longer erase the saved subscription-management token.

Set these in the private `backend/.env` file:

```dotenv
SHWAS_ALERTS_PROTOTYPE=1
SHWAS_ALERTS_PROVIDER=twilio
TWILIO_ACCOUNT_SID=your_account_sid
TWILIO_AUTH_TOKEN=your_auth_token
TWILIO_WHATSAPP_FROM=whatsapp:+14155238886
```

For a Twilio Sandbox demo, each recipient must join that sandbox, which opens the
24-hour free-form messaging window. Outside that window an approved template is
required; the sandbox does not support custom templates. This provider requirement
is separate from the app's removed OTP step. See
[Twilio Sandbox documentation](https://www.twilio.com/docs/whatsapp/sandbox).
No real recipient was messaged during this review; delivery tests use a fake provider.
Set `SHWAS_ALERTS_PROTOTYPE=0` to restore the existing OTP flow.
The actual configured provider checked here is `preview`, with delivery disabled.
Preview sends do not consume the cooldown for later real deliveries.

## Validation and running

The full backend suite passed 265 tests and 750 subtests; the final additional
regression and affected backend tests were also checked separately. All 46 frontend
tests pass. Production build, lint and PowerShell syntax validation were also run;
lint reports existing warnings,
and the backend reports a Starlette/httpx deprecation warning.
A real database startup check transitioned from readiness 503 to 200 in 0.602 s
with ingestion and alert sending disabled for the check; health remained 200.

```powershell
.\Stop-Shwas.ps1
.\Start-Shwas.ps1
```

The launcher now builds and serves the bundled UI on port 5174. For source editing,
use `.\Start-Shwas.ps1 -Dev`. Local preview is a prototype serving mode, not an
internet deployment setup. MySQL and upstream collection still need to be available
for fresh observations; retained displays keep their original observation dates.
