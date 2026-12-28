# Shwas delivery against the supplied development vision

Scope: the requirements pasted on 20 December 2026. This checklist distinguishes
implemented behaviour, verified evidence and work that requires new observations,
experiments or field resources. Existing source data and model checkpoints are retained.

## Implemented changes

| Supplied requirement | Delivered behaviour | Remaining qualification |
| --- | --- | --- |
| 1. Backend/model validation | Retained the quality-selected serving pipeline; tested its contracts. Executed 13 historical model/baseline comparisons including ARIMA, SARIMA, trees, attention DNN, GRU, BiGRU, LSTM, Transformer and masked-donor GNNs. Recorded paired metrics and per-case receipts. | The new experiment is PM2.5, six-hour forecasting, four stations and a short November window. It is not all-season, all-pollutant or independent prospective certification. No new model was promoted. |
| 2. Actual readings and predictions | Keep original station observations, calculated AQI, references, point estimates and forecasts separate. Saved/offline records are never labelled current/live. Location outlooks explicitly name a nearby monitor. | A nearby monitor or spatial estimate does not establish a measurement everywhere in a ward. |
| 3. Environmental/interpolation inputs | Checked observation time, distance, coverage and missingness; compared coordinate and donor-distance ablations. Added time-matched wind/heat directional screening with an explicit non-causal status. | Verified live traffic density, active construction emissions, burning material and plume/emission-rate observations are missing. Their influence is not invented. Independent spatial holdouts remain open. |
| 4. Simple frontend | Removed Data & stations navigation, route and page. Introduced resident/ward-office views, restrained paper/green styling, collapsed technical detail and the duplicate Best Time chart, and removed redundant population/extreme-AQI cards from the resident sidebar. | The provenance API remains for audits and interoperability. |
| 5. Activity reasons | Backend supplies lowest-eligible-hour reasons, comparison with the next hour, precautions, and particle-respirator limitations. Activity cards and share text distinguish today/tomorrow in IST. | No fabricated source-specific or weather-causal explanation is attached to an AQI forecast. |
| 6. Local pollution evidence | Group overlapping map observations, show an inspection legend, retain source/time and distinguish heat observations from mapped waste sites. Ward evidence shows unconfirmed incidents; optional outlook context checks available wind alignment. | Heat is not confirmed waste burning, proximity is not causal influence, and absent detections do not prove no fire. |
| 7. Ward analysis and actions | All 24 wards have current evidence type, local observation time, qualified same-monitor history, inspection priority, conditional actions and an on-demand named-monitor outlook. Low AQI does not trigger unnecessary source-specific intervention. | A ward without its own usable observations retains a reference/coverage-check status. Identical evidence can appropriately produce the same check. |
| 8. Government measures | Researched BMC dust mitigation and environment reports. Advice supports field inspection, covered materials, appropriate sweeping/water application, burning-report investigation and emissions review. | No universal water rate, guaranteed AQI reduction, available fleet or automatic green-buffer siting is invented. Field permissions and feasibility remain necessary. |
| 9. Scheduling/routing/work tracking | Exposed the existing operational backend: verified road/tanker/water entry, mapped road candidates, shift planning, actual road-route geometry, officer approval, disruption events/replanning, completion receipts and calibrated before/after measurements/review. Operational APIs now require the configured desk credential. | Real dispatch needs real field records; the current inventory cannot be filled with demonstration vehicles or water. Routing is a bounded prototype heuristic, not a global-optimum or live-traffic claim. |
| 10. Two audiences | Resident navigation: Map, Best Time, Compare. Ward-office navigation: Ward overview, Reports desk; field work is behind desk access. | Shared pilot desk access is not a complete multi-user government identity system. |
| 11. Numerical/integration correctness | Fixed null-to-zero alert mapping, preserved measured zero and units, kept local ward observation timestamps, guarded out-of-order context/map responses, retained original offline dates and tested API/geometry/forecast contracts. | Passing tests do not establish continuous uptime or universal upstream freshness. |
| 12. Actionable system vision | The UI connects conditions, recorded trends, evidence-based checks, resource entry, routed work and review. Pilot WhatsApp remains OTP-free and area/GPS personalised. | Automatic WhatsApp requires a configured sender; confirmed causes and causal intervention benefits need further field/prospective evidence. |

## Reliability work

- Optional sensor, waste and hotspot layers load when selected. Layer changes no
  longer tear down the server-sent-events connection or reset the polling timer.
- Waste refresh reads only needed landfill features and thermal records, avoiding a
  rebuild of every geographic layer. A fresh endpoint check returned 23 entries in
  0.287 seconds with source dates retained.
- Added a station/time index for recent model inputs. EXPLAIN changed from a station
  scan estimated at 220,936 entries to a time-range scan estimated at 14,930 entries.
  These are optimiser estimates, not a claim of a proportional application speedup.
- Map point forecasts no longer launch a full donor-station forecast cascade. The
  current estimate and explicitly labelled nearby-monitor outlook remain separate.
- An explicit short `Retry-After` capacity response gets one cancellable client retry.
  Genuine unavailability remains an error; missing chart values are not fabricated.

## Verification

- Backend full suite: 289 tests and 750 subtests passed before the final additive
  index registration; that index initializer was then executed and its plan verified.
- Frontend suite: 56 tests passed, including capacity retry/cancellation, original
  offline dates, measured zero, and today/tomorrow labels across UTC/IST midnight.
- Production build passed. Lint completed with warnings; chunk-size and the existing
  Starlette/httpx deprecation warnings remain.
- `.local/verify-vision.cjs` performs the live browser integration check. Its latest
  outcome, including failures, is recorded in `.local/vision-verification.json`.
  It uses a fictional phone and never sends WhatsApp messages or creates real field
  inventory. It generates screenshots at `.local/vision-*.png`; old screenshots
  were removed during repository cleanup.

The complete integration run passed (`ok: true`, checked 20 December at 11:06 UTC):
actual map features, 24 forecast chart hours matching the API, collapsed duplicate
detail, all 24 ward summaries, correct selected-ward AQI, available ward outlook,
protected operations, shared desk login, GPS ward selection without OTP, prepared
WhatsApp text without sending, 390-pixel mobile layout, and truthful offline labels.
It also confirmed that unused layers were not fetched and enabling a layer did not
replace the live stream. The chart took 21.9 seconds in that run: cold latency remains
a material limitation, and earlier failed runs are retained rather than called passes.

All three field forms (road jobs, tankers and water supplies) were exercised in a
separate browser with writes intercepted. Their captured payloads passed the real
backend Pydantic schemas and Mumbai/ward-location checks. No fictional inventory was
saved. The final mobile polish also passed a focused check: no page overflow, correct
locality name and the selected ward visible in the horizontal selector.

## Live source and scientific limits

The configured CPCB feed also timed out in an independent read-only request; this is
not repaired by relabelling another source as CPCB. OpenAQ remains the primary live
collection path. Source timestamps, collection status and station coverage must be
checked together; a green connection badge does not guarantee every station is fresh.

A final source check at 11:15 UTC returned readiness in 0.200 seconds, waste checks
in 0.353 seconds (23 entries), and sensor candidates in 0.452 seconds (25 candidates,
OSM source date 8 December). OpenAQ collection was completed at 10:46 UTC, with latest
observations at 09:30 UTC. Both configured NASA NOAA20/NOAA21 thermal feeds were
refetched successfully; the thermal audit was updated at 11:14 UTC. Acquisition dates
were retained and no observation was promoted to a confirmed burning incident.

The thermal source already has a background four-hour refresh check after air-quality
collection. Sensor candidates are dated survey suggestions, not installed live sensors.

The production checkpoint was retained. `MODEL_REVIEW.md` and
`backend/reports/architecture_review.json` record the actual model experiment and
its limits. Full independent spatial/seasonal/prospective validation, verified source
inventories and causal evidence of intervention benefits remain additional work.

No missing history, field inspection, equipment inventory, traffic density, construction
activity, causal attribution, model experiment or automatic alert delivery may be
invented to make a feature appear complete.
