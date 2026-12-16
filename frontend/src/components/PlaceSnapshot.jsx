import React, {useEffect, useState} from 'react';
import Gauge from './charts/Gauge';
import ForecastGraph from './ForecastGraph';
import {freshness} from '../utils/liveStatus';
import {advice, STANDARDS} from '../utils/advice';
import {getAQIColorSmooth} from '../utils/aqi';
import './PlaceSnapshot.css';

const compass = deg => ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][Math.round((((deg % 360) + 360) % 360) / 45) % 8];

function PollutantBars({values}) {
  const rows = Object.entries(STANDARDS).map(([key, s]) => ({key, ...s, value: values?.[key]})).filter(r => Number.isFinite(r.value));
  if (!rows.length) return null;
  return (
    <section className="ps-card" aria-label="Pollutants compared with the Indian standard">
      <h3>Pollutants vs Indian standard</h3>
      {rows.map(r => {
        const ratio = r.value / r.limit;
        return (
          <div className="ps-pol" key={r.key}>
            <span className="ps-pol__name">{r.label}</span>
            <div className="ps-pol__track" title={`${Math.round(r.value)} µg/m³; limit ${r.limit} (${r.note})`}>
              <i style={{width: `${Math.min(100, (ratio / 3) * 100)}%`, background: getAQIColorSmooth(Math.min(500, ratio * 100))}} />
              <b style={{left: `${100 / 3}%`}} aria-hidden="true" />
            </div>
            <span className="ps-pol__val">{ratio >= 10 ? Math.round(ratio) : ratio.toFixed(1)}×</span>
          </div>
        );
      })}
      <p className="ps-muted">The tick marks the safe limit. Bars past it are above the standard.</p>
    </section>
  );
}

/**
 * Visual-first summary for the right panel: gauge, one graph for the next 24 hours,
 * pollutant bars, wind and what-to-do chips. Detailed provenance stays in the
 * "Technical details" section below it.
 */
export default function PlaceSnapshot({name, aqi, asOf, estimated = false, forecast, history, analysis, pollutants, wind, fires, loadingForecast}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), 30000); return () => clearInterval(id); }, []);
  const fresh = freshness(asOf, now);
  const tips = advice(aqi);

  return (
    <div className="ps">
      <div className="ps-status">
        {estimated
          ? <span className="ps-pill ps-pill--estimate">Estimated for this spot</span>
          : <span className={`ps-pill ps-pill--${fresh.kind}`}><i aria-hidden="true" />{fresh.label}</span>}
        {fresh.kind === 'history' && !estimated && <span className="ps-note">Live feed has no newer reading, so the last record is shown.</span>}
      </div>

      <Gauge value={aqi} caption={name} />

      <ForecastGraph forecast={forecast} history={history} analysis={analysis} loading={loadingForecast} />

      <PollutantBars values={pollutants} />

      {(wind || fires?.length > 0) && (
        <section className="ps-facts" aria-label="Local conditions">
          {wind && Number.isFinite(wind.speed_mps) && (
            <div className="ps-fact">
              <svg viewBox="0 0 24 24" width="26" height="26" aria-hidden="true" style={{transform: `rotate(${(wind.direction_deg ?? 0) + 180}deg)`}}><path d="M12 3v18M12 3l-5 7M12 3l5 7" fill="none" stroke="#17634b" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" /></svg>
              <div><b>{wind.speed_mps.toFixed(1)} m/s</b><small>wind from {Number.isFinite(wind.direction_deg) ? compass(wind.direction_deg) : '—'}</small></div>
            </div>
          )}
          {fires?.length > 0 && (
            <div className="ps-fact"><span className="ps-fact__icon" aria-hidden="true">🔥</span><div><b>{fires.length}</b><small>heat detection{fires.length > 1 ? 's' : ''} nearby</small></div></div>
          )}
        </section>
      )}

      {tips.length > 0 && (
        <section className="ps-card" aria-label="What to do">
          <h3>What to do</h3>
          <ul className="ps-tips">{tips.map(t => <li key={t.text} className={`ps-tip ps-tip--${t.tone}`}><span aria-hidden="true">{t.icon}</span>{t.text}</li>)}</ul>
        </section>
      )}
    </div>
  );
}