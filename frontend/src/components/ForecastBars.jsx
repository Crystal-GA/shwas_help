/**
 * ForecastBars.jsx — companion bar chart for the right panel.
 *
 * Deliberately separate from ForecastChart24: the line chart is left exactly
 * as it is, this adds a second, bar-based view of the same live forecast so
 * each hour's magnitude can be compared at a glance.
 *
 * Props:
 *   forecast [{ timestamp, aqi }] | null
 *   loading  boolean
 *   nowAqi   current AQI of the selected place
 */
import React, { useEffect, useState } from 'react';
import { getCategory } from '../utils/aqi';
import { upcomingHours } from '../utils/forecastWindow';
import './ForecastBars.css';

const hourLabel = ts => {
  try {
    return new Date(ts)
      .toLocaleTimeString('en-IN', { hour: 'numeric', hour12: true, timeZone: 'Asia/Kolkata' })
      .toUpperCase();
  } catch { return ''; }
};

export default function ForecastBars({ forecast, loading, nowAqi }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60000);
    return () => clearInterval(timer);
  }, []);

  const rows = upcomingHours(forecast, now)
    .filter(f => Number.isFinite(f.aqi) && f.aqi >= 0)
    .map(f => ({ ts: f.timestamp, aqi: f.aqi }));

  if (loading) {
    return (
      <section className="fbars" aria-label="Hourly AQI bars">
        <div className="fbars__head"><h3 className="fbars__title">Hourly AQI</h3></div>
        <span className="skeleton" style={{ display: 'block', height: 96, borderRadius: 8 }} />
      </section>
    );
  }

  if (!rows.length) {
    return (
      <section className="fbars" aria-label="Hourly AQI bars">
        <div className="fbars__head"><h3 className="fbars__title">Hourly AQI</h3></div>
        <p className="fbars__empty">No hourly values are available for this place right now.</p>
      </section>
    );
  }

  const hasNow = Number.isFinite(nowAqi) && nowAqi >= 0;
  const bars = [
    ...(hasNow ? [{ ts: null, aqi: nowAqi, isNow: true }] : []),
    ...rows.map(r => ({ ...r, isNow: false })),
  ];

  const top = Math.max(...bars.map(b => b.aqi), 100);
  const yMax = Math.min(500, Math.ceil((top * 1.1) / 50) * 50);
  const peak = bars.filter(b => !b.isNow).reduce((a, b) => (b.aqi > a.aqi ? b : a), bars[0]);
  const peakCat = getCategory(peak.aqi);
  const avg = Math.round(bars.reduce((s, b) => s + b.aqi, 0) / bars.length);

  // One tick every 6 bars keeps the axis readable at panel width.
  const tickEvery = Math.max(4, Math.ceil(bars.length / 5));

  return (
    <section className="fbars" aria-label="Hourly AQI bars">
      <div className="fbars__head">
        <h3 className="fbars__title">Hourly AQI</h3>
        <div className="fbars__stats">
          <span className="fbars__stat">
            <small>Peak</small>
            <b style={{ color: peakCat.color }}>{Math.round(peak.aqi)}</b>
          </span>
          <span className="fbars__stat">
            <small>Average</small>
            <b>{avg}</b>
          </span>
        </div>
      </div>

      <div className="fbars__plot" role="img"
        aria-label={`Hourly AQI bars. Peak ${Math.round(peak.aqi)} at ${peak.isNow ? 'now' : hourLabel(peak.ts)}. Average ${avg}.`}>
        <div className="fbars__grid" aria-hidden="true">
          {[yMax, Math.round(yMax / 2), 0].map(v => (
            <div key={v} className="fbars__gridline" style={{ bottom: `${(v / yMax) * 100}%` }}>
              <span>{v}</span>
            </div>
          ))}
        </div>

        <div className="fbars__bars">
          {bars.map((b, i) => {
            const cat = getCategory(b.aqi);
            const pct = Math.max(2, (Math.min(b.aqi, yMax) / yMax) * 100);
            const label = b.isNow ? 'Now' : hourLabel(b.ts);
            const isPeak = !b.isNow && b.ts === peak.ts;
            return (
              <div key={b.ts ?? 'now'} className="fbars__col">
                <div
                  className={`fbars__bar${b.isNow ? ' fbars__bar--now' : ''}${isPeak ? ' fbars__bar--peak' : ''}`}
                  style={{ height: `${pct}%`, background: cat.color }}
                  title={`${label} · AQI ${Math.round(b.aqi)} · ${cat.label}`}
                >
                  <span className="fbars__value">{Math.round(b.aqi)}</span>
                </div>
                <span className={`fbars__tick${i % tickEvery === 0 ? '' : ' fbars__tick--hidden'}`}>
                  {label}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      <div className="fbars__legend" aria-hidden="true">
        {['Good', 'Satisfactory', 'Moderate', 'Poor', 'Very Poor'].map(l => {
          const c = getCategory({ Good: 40, Satisfactory: 80, Moderate: 150, Poor: 250, 'Very Poor': 350 }[l]);
          return (
            <span key={l} className="fbars__key">
              <i style={{ background: c.color }} />{l}
            </span>
          );
        })}
      </div>
      <p className="fbars__note">Estimated future AQI from the Shwas model, not measured values.</p>
    </section>
  );
}
