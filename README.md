# Shwas

Mumbai air-quality information for residents, with a separate ward-office workspace
for evidence review, verified field records and dust-control deployment planning.

## Run locally

Use `Setup-Shwas.ps1` for the existing local database/model setup, then
`Start-Shwas.ps1 -NoBrowser`. Open http://127.0.0.1:5174. The launcher builds the
frontend and serves the bundled application; `-Dev` enables development mode.
`Stop-Shwas.ps1` stops only the launcher-managed service trees.

Private source credentials, database credentials and the pilot desk password belong
in `backend/.env`. Operational endpoints require the same desk credential as the
Reports desk through `X-Admin-Token`. A shared pilot password is not multi-user
government identity management.

## What people can do

- Residents: explore the map, inspect dated readings, choose a comparatively better
  activity hour, compare available ward history, report smoke/dust and prepare an
  area-personalised WhatsApp update. Pilot signup does not require OTP.
- Ward officers: review all 24 wards, distinguish observations/estimates/references,
  compare completed reporting days, load a named-monitor outlook, review inspection
  evidence and add real road jobs, tankers and permitted water supplies. Draft routing,
  officer approval, shift disruption/replanning, completion receipts and before/after
  field measurement review use the existing operations backend.

The Data & stations frontend page has been removed. Station provenance APIs remain
available for interoperability, tests and audits.

## Data and interpretation

OpenAQ collection runs while the backend runs. Upstream availability determines when
new observations arrive; a connected application cannot make an unavailable feed
fresh. Original timestamps and unavailable statuses remain visible.

Source observations, calculated rolling AQI, spatial estimates and future forecasts
are different outputs. Map shading is an interpolation. A map location's future
outlook is explicitly a nearby monitor reference; it does not silently become a
location-specific measurement. Satellite heat observations are unconfirmed inspection
evidence over the last five days; mapped waste sites do not establish burning.

Ward history compares the same monitors in two completed three-day blocks. Each
station day needs 12 recorded hours and each block needs two qualified days.
Priority labels are inspection screens, not clinical risk scores. Source causation,
field conditions and pollution reduction are not inferred without evidence.

## Verification and research

- `PILOT_VERIFICATION.md`: earlier pipeline/CSV and browser verification, with limits.
- `DELIVERY_CHECKLIST.md`: delivery against the supplied development vision.
- `MODEL_REVIEW.md`: saved-model evidence and the new bounded architecture experiment.
- `backend/reports/architecture_review.json`: actual scores, frozen split description,
  input/code receipts and matched test predictions from 13 candidates/baselines.

From `backend`, run `.venv/Scripts/python -B -m pytest -q`.
For a fresh test environment, install `backend/requirements-dev.txt` with the
project virtual environment's Python. Production requirements include security
constraints for existing transitive dependencies in `backend/constraints.txt`.
From `frontend`, run `npm test`, `npm run lint`, and `npm run build`.
Run `backend/scripts/review_architectures.py` from the backend directory to reproduce
the bounded historical comparison. It never changes the production checkpoint.

`AUDIT_REPORT.md` records the 22 December 2026 engineering/security review,
implemented fixes, verification evidence and remaining deployment limitations.

Collection controls (`POST /api/v2/sync-now`) and diagnostic logs
(`GET /api/v2/live-health`, including deep checks) require `X-Admin-Token`.
Public health, readiness and source/freshness summaries remain available.
Subscription settings reads use `X-Subscription-Token`; older query-token clients
remain compatible. The frontend keeps management tokens out of request URLs.
Moderated photos require officer authorization and are served without caching.

The local launcher disables proxy-header trust. A reverse-proxy deployment needs
an explicit trusted-peer configuration and sanitized forwarding headers; public
callers cannot supply their own rate-limit identity.

## Guidance sources

Operational advice is grounded in BMC's [Mumbai dust mitigation plan](https://portal.mcgm.gov.in/irj/go/km/docs/documents/MCGM%20Department%20List/IT%20Department/Docs/Mumbai%20dust%20mitigation%20plan.pdf)
and [Environment Status Report 2025–26](https://www.mcgm.gov.in/irj/go/km/docs/documents/MCGM%20Department%20List/Environment/Docs/BMC%20ENGLISH%20ESR%202025-26.pdf).
These support dust-control inspection and appropriate mitigation; they do not prove
that a particular mapped road needs treatment or that a tanker is available.

The heat layer follows [NASA FIRMS interpretation limits](https://firms.modaps.eosdis.nasa.gov/alerts/notes.php).
Particle-respirator guidance follows [CDC/NIOSH](https://www.cdc.gov/niosh/ppe/php/community-respirators-masks/):
fit matters and particulate filters do not remove gases. Activity thresholds are
prototype guidance, not individual medical clearance.
