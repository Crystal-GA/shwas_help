# Shwas pilot: implementation and verification

This records the earlier pilot check. The later supplied development vision removed
the Data & stations page and replaced the authority interface; its current scope and
verification are recorded in `DELIVERY_CHECKLIST.md`. Earlier protected-file and
timing statements below describe that earlier task, not the latest interface.

Date: 20 December 2026. This describes the local pilot, its real data paths,
and the limits of the checks. No internet deployment was performed.

## Algorithms and data sources

| Feature | Actual implementation | Interpretation |
| --- | --- | --- |
| Station readings | Stored OpenAQ/provider observations and imported CPCB records, with source identity, units, timestamps and quality selection retained. | Actual source records; some stations have historical rather than current records. |
| Calculated AQI | Qualified rolling pollutant concentrations, CPCB-style piecewise subindices, then the largest valid subindex. At least three qualified components, including particulate matter, are required. | Calculated station AQI, not a directly measured or newly certified official AQI. |
| Station forecast | The saved production checkpoint selects pollutant/horizon routes from LightGBM tree variants, SARIMAX, BiGRU and the defined tree/sequence blends. Existing quality and freshness gates remain. | Experimental forward estimates. Functional checks do not prove future accuracy. |
| Location estimate | Selected spatial routes use nearby qualified monitor inputs. The service reconstructs pollutant windows for a rolling spatial AQI; the response carries donor evidence. | An estimate at an unmonitored point, not a sensor measurement there. |
| Map | Station markers use API records. The smoothed heat surface uses current, verified station AQIs with distance weighting and ward clipping. Ward colours come from the backend ward response. | The smooth surface is a visual interpolation; it is not the same algorithm as the backend point model. Historical markers retain their dated-record styling. |
| Best Time | A named, reporting station reference within 10 km supplies the forecast. Monitors in the chosen ward are preferred. The algorithm ranks complete future one-hour windows by mean forecast AQI, with earlier times breaking ties, within each activity's IST hours. | A forecast-based scheduling rule. The reference station and distance are displayed; it does not measure every location in a ward or guarantee a safe activity period. |
| Compare | Hourly recorded AQIs are grouped into IST days. Station days need at least 12 hours; ward values average the reporting stations. The year comparison aligns weekdays with a 364-day shift and requires three paired days for a percentage. | With no valid last-year comparison, the page leads with the actual current-period average and trend. It never substitutes made-up historical values. |
| Data & stations | The catalogue uses stored bulletins plus the maintained station registry. JSON and CSV contain the same station identities and records. | Operator identity and confirmed monitor type remain separate. Source code for this section was left unchanged in this task. |
| Ward Priority | Existing heuristic: AQI × BMC Census 2011 population, normalised against the largest product to a 0–100 score, with the existing AQI/tier rules. | A screening priority, not measured personal exposure, a causal source diagnosis or a validated health-risk score. Section source code was left unchanged. |
| Sensor survey | Stored OSM public sites, monitor coverage gaps, ward distribution, exclusion checks and 500 m separation. | Candidate inspection locations, not installed live sensors or field-approved sites. |
| Waste checks | Mapped waste sites plus stored NASA FIRMS thermal observations from the last five days, with acquisition dates and collection status retained. | Inspection evidence, not proof that waste is burning. A missing detection is not proof of no fire. |
| Reports desk | SQLite community reports with password-checked moderation and status history. The configured password is read from process settings or the private `.env` file. | User reports are not independently verified measurements. Passwords are not embedded in frontend code. |
| Pilot WhatsApp | The selected/GPS-derived ward personalises a message with qualified area AQI and its original time when available. Pilot signup skips OTP. Without sender credentials, a WhatsApp link opens a prepared message in the user's existing WhatsApp session. | The person taps Send in WhatsApp. The app does not claim automatic delivery. A configured messaging provider can use the existing delivery path. |

## Changes in this task

- Explicitly emitted and configured MapLibre's ESM worker. Previously the worker
  URL returned the SPA HTML document because the build contained no worker asset.
- Limited the smoothed heat surface to current records with verified coordinates;
  measured zero is valid and old station records do not enter that surface.
- Fixed hotspot background snapshot calls after the `refresh()` signature change.
- Disabled automatic hotspot requests when its map layer is off. Routine calls from
  old tabs no longer launch a grid scan; explicit screening uses `refresh=true`.
- Isolated background spatial inference from the interactive model lock. The ward
  calculation rules and resulting data schema are unchanged.
- The ordinary station context panel now summarises the chart's forecast rather
  than running and discarding expensive integrated gradients or sensitivities.
  Detailed model attribution remains an explicit diagnostic endpoint.
- Changed Compare's no-baseline presentation to show the recorded period average
  and usable trend first. Missing year-on-year percentages remain absent.
- Fixed desk authentication to accept the configured private-file setting.
- Added the pilot WhatsApp compose path and GPS-to-ward selection, without OTP or
  claims that an unsent message was delivered. Message examples are labelled as examples.
- Kept the notification threshold separate from the actual area reading: a threshold
  of 201 does not become a fictitious current AQI of 201.
- Best Time now avoids an expensive city-wide donor-forecast cascade on ordinary
  ward requests, identifies the nearby station reference, and excludes already-started
  activity windows from its recommendations.
- Pollutant/reference-limit bars now use qualified backend rolling averages with
  matching units and 24-hour/8-hour periods, rather than short-period snapshots.
- Retained bounded input caches for individual stations, invalidated when collection
  completes, so switching between stations does not reload unchanged history.
- Geographic snapshots are checked for changes before rebuilding spatial geometry.
  Monitor metadata still refreshes, and new snapshot versions rebuild the geometry.
- Routine chart requests now use completed calibration feedback. The costly SQL
  audit runs automatically only when background validation is explicitly enabled.

## Validation

- Backend: 279 tests and 750 subtests pass in the final full run.
- Frontend: 50 tests pass.
- The bundled frontend builds, including the separate MapLibre worker asset.
- Lint completes with existing warnings; the backend suite has a Starlette/httpx
  deprecation warning. These checks are not an assertion that no future bugs exist.
- Hash checks cover 14 protected section files. Data & stations, the Ward Priority
  component/helpers/styles, and existing operations modules match their starting
  hashes for this task.
- Independent Best Time tests check minimum eligible AQI, earlier tie selection,
  exclusion of already-started windows, rejection of invalid values, station freshness,
  and use of the labelled station-reference route.
- Concurrency tests verify that spatial background work leaves the interactive model
  lock available and routine hotspot polling does not start a grid scan.
- Pilot tests verify no OTP request, real area AQI separated from the chosen alert
  threshold, a correct WhatsApp compose URL, and no provider send in manual mode.

The browser check script is `.local/verify-pilot.cjs`; its latest result is saved in
`.local/pilot-verification.json`. It checks actual rendered station/ward features,
chart values against the forecast response, Best Time's selected minimum,
Compare's real average, both protected pages, desk login and GPS-personalised
WhatsApp preparation. It uses a fictional test phone, never clicks Send in WhatsApp,
and deletes the test subscription afterwards. Failed intermediate runs are not proof
of a passing final result; consult the latest JSON's `ok` field.

The final complete browser run passed: 18 rendered station features, 34 ward boundary
features, 24 chart hours matching the API, Best Time minimum selection, Compare's
actual AQI 142 average with zero paired historical days, 26 catalogue rows, 24 priority
rows, successful desk authentication, and GPS-personalised OTP-free WhatsApp preparation.
The cold station chart took 23.3 seconds and Best Time 18.6 seconds on this machine.
These are still material delays; the app must not be described as instant or proven
free of timeouts. That run exposed the context panel's shorter 20-second timeout;
its client budget now matches the 60-second forecast budget because it awaits the
same forecast. No automatic WhatsApp delivery was claimed or tested.

The follow-up browser check on the final build received both context and forecast
responses with HTTP 200 in 3.34 seconds using warm inputs. Its result is in
`.local/pilot-context-verification.json`.

## What the real-data checks establish

The earlier manual comparison matched 8,151 PM2.5 CSV rows across Kurla, BKC,
Borivali East, Sion and Worli against stored raw values and units, with no mismatches
or missing rows in that checked sample. Those files cover September–November.
They verify those historical imports, not every pollutant, today's observations or
forecast accuracy. The unused mock-data module was removed during repository cleanup.

The source-health check distinguishes a successful OpenAQ collection from a failed
CPCB request. The green API connection badge does not establish freshness at every
station. Original observation times and historical statuses must be read alongside it.
Collection runs while the local backend is running and depends on upstream availability.

At the final readiness check, the API reported ready, the collector was actively
collecting, and the latest observation was 20 December at 05:30 UTC (11:00 IST),
about 92 minutes behind the check. That in-progress response had no completed-run
or CPCB status yet; the earlier failed CPCB attempt must not be confused with a
successful current CPCB collection. The sensor overlay returned 25 candidate sites
from the 8 December OSM snapshot. Waste checks returned 23 inspection locations;
the latest thermal audit at 04:35 UTC reported both NOAA20/NOAA21 feeds stored.
Those are dated inspection sources, not live readings from installed sensors or
confirmed waste-burning incidents.

Some preserved Ward Priority source-basis labels group nearby references with modelled
estimates. Its scoring is verified as the existing heuristic; preserving that section
does not turn references into measurements or certify the heuristic as real exposure.
Population remains the 2011 census dataset, not a live population estimate.

The checks establish source-backed values and specified functional behaviour. They
do not establish universal station coverage, a year of missing history, clinical safety,
continuous uptime, field confirmation of incidents, or automatic WhatsApp delivery
without a configured sender.
