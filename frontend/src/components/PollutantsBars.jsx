/**
 * PollutantBars.jsx
 *
 * Shows the backend's matching rolling concentrations and AQI sub-indices.
 * Latest individual hourly readings are deliberately kept separate.
 * aqi: station or spatial current_aqi record, including pollutant windows.
 */
import React from 'react';
import { CATS, getAQIColor } from '../utils/aqi';
import {aqiComponents,unitText,sourceName} from '../utils/readingTrust';
import {POLLUTANTS,ist,number} from '../utils/coreApi';
import './PollutantsBars.css';

const SCALE_MAX = 300; // bar is full at a sub-index of 300 (top of "Poor")

// Faint category colours behind each bar, same bands as the forecast chart
const TRACK_BG = (() => {
  const stops = [];
  CATS.filter(c => c.max <= SCALE_MAX).forEach((c, i, arr) => {
    const lo = i === 0 ? 0 : arr[i - 1].max;
    stops.push(`${c.color}2e ${(lo / SCALE_MAX) * 100}%`, `${c.color}2e ${(c.max / SCALE_MAX) * 100}%`);
  });
  return `linear-gradient(to right, ${stops.join(', ')})`;
})();

export default function PollutantBars({ aqi, estimated=false }) {
  const rows = aqiComponents(aqi);

  if (!rows.length) {
    return <p className="pb__empty">The matching pollutant windows for this AQI were not supplied. Its main driver cannot be verified from individual hourly readings.</p>;
  }

  return (
    <section className="pb" aria-label="AQI rolling-window constituents">
      <h3 className="pb__title">What sets this AQI</h3>
      <p className="pb__note">{estimated?'Estimated rolling concentrations':'Rolling averages of measured concentrations'} · AQI issue: {ist(aqi.issue_time_utc)} IST. These are separate from the latest individual readings.</p>
      {rows.map(r => (
        <React.Fragment key={r.parameter}><div className="pb__row">
          <span className="pb__name">
            {POLLUTANTS[r.parameter]}
            {r.setsAqi && <span className="pb__lead">Sets this AQI</span>}
          </span>
          <span className="pb__track" style={{ background: TRACK_BG }}>
            {r.display_index != null && (
              <span
                className="pb__fill"
                style={{ width: `${Math.max(0, Math.min(100, (r.display_index / SCALE_MAX) * 100))}%`, background: getAQIColor(r.display_index) }}
              />
            )}
          </span>
          <span className="pb__val">
            {number(r.concentration)}
            <small>{unitText(r.unit)}</small>
          </span>
        </div><div className="pb__window">Sub-index {r.display_index} · {r.valid_hours}/{r.window_hours} eligible hourly values · requires {r.minimum_valid_hours}.<br/>
          Window: {ist(r.window_start_utc)} – {ist(r.window_end_utc??r.issue_time_utc)} IST.<br/>
          {r.latest_valid_end_utc&&<>Latest input: {ist(r.latest_valid_end_utc)} IST. </>}
          {!!r.input_sources?.length&&<>Sources: {r.input_sources.map(sourceName).join(', ')}. </>}
          AQI window coverage describes eligible hours, not sampling completeness within each hour.
          {!!(r.input_quality_flags??r.flags)?.length&&<details><summary>Window quality notes</summary>{(r.input_quality_flags??r.flags).map(flag=><div key={flag}>{flag.replaceAll('_',' ')}</div>)}</details>}
        </div></React.Fragment>
      ))}
      <p className="pb__note">
        Bars show the backend rolling sub-indices. The highest qualified sub-index sets AQI; ties are retained. This identifies an AQI constituent, not an emission source or cause.
      </p>
    </section>
  );
}
