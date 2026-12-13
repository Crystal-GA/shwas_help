import React, {useEffect, useState} from 'react';
import {livePriorities} from '../utils/livePriorities';
import {getCategory, CATS} from '../utils/aqi';

/** Short visual tags — the panel is deliberately chart-first, no prose. */
const EXTENT = {
  widespread_signal: 'Widespread',
  localised_signal: 'Localised',
  extent_uncertain: 'Uncertain',
  insufficient_coverage: 'Low coverage',
  no_sustained_rise_detected: 'No rise',
};
const EXTENT_TONE = {
  widespread_signal: 'lp-chip--high',
  localised_signal: 'lp-chip--mid',
  extent_uncertain: 'lp-chip--mid',
  insufficient_coverage: 'lp-chip--low',
  no_sustained_rise_detected: 'lp-chip--ok',
};
const pollutantName = p => p === 'pm25' ? 'PM2.5' : 'PM10';
const time = t => new Date(t).toLocaleTimeString('en-IN', {
  timeZone:'Asia/Kolkata', hour:'2-digit', minute:'2-digit',
});

/** Shared horizontal meter used by every block below. */
function Meter({value, max, color, label, right}) {
  const pct = Math.max(3, Math.min(100, (value / max) * 100));
  return <div className="lp-row">
    <span className="lp-row__label">{label}</span>
    <span className="lp-track"><span className="lp-fill" style={{width:`${pct}%`, background:color}} /></span>
    <b className="lp-row__value" style={{color}}>{right}</b>
  </div>;
}

export default function LivePriorities({stations, observations, onSelect, offline, situation}) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60000);
    return () => clearInterval(timer);
  }, []);
  const data = livePriorities(stations, observations, now);
  const report = situation?.report;
  const persistent = situation?.status === 'available' && report
    && now - Date.parse(situation.last_checked_at_utc || report.evaluated_at_utc) < 15*60000;
  const rising = (persistent ? report.stations : []).filter(s => s.attention === 'sustained_rise').slice(0,3);
  const watch = persistent ? Object.entries(report.scope) : [];
  const scale = Math.max(200, ...data.highest.map(s => Math.round(s.aqi)), ...rising.map(s => Math.round(s.outlook?.peak?.aqi ?? 0)));

  return <details className="live-priorities">
    <summary>Live priorities <span>{offline ? 'Connection interrupted' : `${data.reporting}/${data.total} current`}</span></summary>
    {offline && <div className="lp-banner lp-banner--warn">Reconnecting · last received readings</div>}

    {!data.reporting
      ? <div className="lp-banner">No recent station AQI</div>
      : <section className="lp-block">
          <h3>Highest reported AQI</h3>
          {data.highest.map(s => {
            const cat = getCategory(s.aqi);
            return <Meter key={s.id} value={s.aqi} max={scale} color={cat.color}
              label={<button className="lp-link" onClick={() => onSelect(s)}>{s.name}</button>}
              right={`${Math.round(s.aqi)} · ${cat.label}`} />;
          })}
        </section>}

    {watch.length > 0 && <section className="lp-block">
      <h3>Continuous watch <small>to {time(report.observed_through_utc)} IST</small></h3>
      {watch.map(([p, scope]) => {
        const pct = scope.eligible_stations ? Math.round((scope.reporting_stations / scope.eligible_stations) * 100) : 0;
        return <div className="lp-watch" key={p}>
          <div className="lp-watch__top">
            <span className="lp-watch__name">{pollutantName(p)}</span>
            <span className={`lp-chip ${EXTENT_TONE[scope.classification] ?? 'lp-chip--mid'}`}>
              {EXTENT[scope.classification] ?? scope.classification}
            </span>
          </div>
          <div className="lp-track"><span className="lp-fill lp-fill--cover" style={{width:`${Math.max(3, pct)}%`}} /></div>
          <div className="lp-watch__meta">{scope.reporting_stations}/{scope.eligible_stations} monitors</div>
        </div>;
      })}
      {rising.map(s => {
        const peak = s.outlook?.peak;
        const peakCat = peak ? getCategory(peak.aqi) : null;
        const delta = (s.signals ?? []).filter(v => v.status === 'rising')
          .reduce((m, v) => Math.max(m, v.change ?? 0), 0);
        return <div className="lp-rise" key={s.station_id}>
          <div className="lp-rise__top">
            <button className="lp-link" onClick={() => {const station=stations.find(v=>v.id===s.station_id);if(station)onSelect(station);}}>{s.name}</button>
            {delta > 0 && <span className="lp-chip lp-chip--high">+{delta.toFixed(1)} µg/m³</span>}
          </div>
          <div className="lp-rise__bars">
            {Number.isFinite(peak?.aqi) && <div className="lp-mini">
              <span className="lp-mini__bar" style={{height:`${Math.max(8, (peak.aqi / scale) * 100)}%`, background:peakCat.color}} />
              <small>Peak {Math.round(peak.aqi)}</small>
            </div>}
            {Number.isFinite(peak?.range?.lower) && Number.isFinite(peak?.range?.upper) && <div className="lp-mini">
              <span className="lp-mini__bar lp-mini__bar--range"
                style={{height:`${Math.max(8, ((peak.range.upper - peak.range.lower) / scale) * 100)}%`}} />
              <small>{Math.round(peak.range.lower)}–{Math.round(peak.range.upper)}</small>
            </div>}
          </div>
        </div>;
      })}
    </section>}

    {!persistent && !!data.rising.length && <section className="lp-block">
      <h3>Rising since previous reading</h3>
      {data.rising.map(({station:s, change:c}) => {
        const cat = getCategory(s.aqi);
        return <Meter key={s.id} value={c.delta} max={Math.max(20, c.delta)} color={cat.color}
          label={<button className="lp-link" onClick={() => onSelect(s)}>{s.name}</button>}
          right={`+${Math.round(c.delta)}`} />;
      })}
    </section>}

    <div className="lp-scale" aria-hidden="true">
      {CATS.map(c => <span key={c.label}><i style={{background:c.color}} />{c.label} {c.min}</span>)}
    </div>
  </details>;
}
