import React, { useState, useRef, useEffect } from 'react';
import './LeftPanel.css';
import { getCategory, CATS, AQI_RAMP } from '../utils/aqi';
import './StationDetail.css';
import LivePriorities from './LivePriorities';
import NeighbourhoodReports from './NeighbourhoodReports';
import './LeftPanelPolish.css';
import {aqiDisplay} from '../utils/availability';
import {ist} from '../utils/coreApi';
import {SENSOR_MARKER_LIMIT} from '../utils/api';

// ─────────────────────────────────────────────────────────
// Search box — searches the live stations prop
// ─────────────────────────────────────────────────────────
function SearchBox({ stations, onSelect }) {
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const wrapRef = useRef(null);

  const results = q.trim()
    ? (stations ?? []).filter(s =>
      s.name.toLowerCase().includes(q.toLowerCase()) ||
      String(s.ward).toLowerCase().includes(q.toLowerCase())
    ).slice(0, 6)
    : [];

  useEffect(() => {
    const h = e => { if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false); };
    document.addEventListener('mousedown', h);
    return () => document.removeEventListener('mousedown', h);
  }, []);

  return (
    <div className="search" ref={wrapRef}>
      <div className="search__inner">
        <svg className="search__icon" width="14" height="14" viewBox="0 0 24 24"
          fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
          <circle cx="11" cy="11" r="8" /><path d="m21 21-4.35-4.35" />
        </svg>
        <input
          id="station-search" type="search" className="search__input"
          placeholder="Search stations or wards…" value={q} autoComplete="off"
          aria-label="Search stations and wards"
          onChange={e => { setQ(e.target.value); setOpen(true); }}
          onFocus={() => setOpen(true)}
        />
      </div>
      {open && q.trim() && (
        <div className="search__results" role="listbox" aria-label="Search results">
          {results.length > 0
            ? results.map(s => {
              const cat = getCategory(s.aqi);
              return (
                <button key={s.id} className="search__result" role="option"
                  onClick={() => { onSelect(s); setQ(''); setOpen(false); }}>
                  <div>
                    <div className="search__result-name">{s.name}</div>
                    <div className="search__result-ward">{[s.ward ? `Ward ${s.ward}` : null, s.agency].filter(Boolean).join(' · ')}</div>
                  </div>
                  <span className="aqi-badge" style={{ background: cat.color }}>{s.aqi ?? 'Record pending'}</span>
                </button>
              );
            })
            : <div className="search__empty">No station matches &ldquo;{q}&rdquo;</div>
          }
        </div>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────
// City AQI card — receives live cityAqi prop
// ─────────────────────────────────────────────────────────
function CityAQICard({ aqi, loading, overview }) {
  if (loading) {
    return (
      <div className="city-card city-card--loading" style={{ margin: 'var(--s2)' }}>
        <span className="skeleton" style={{ width: 120, height: 11, marginBottom: 12 }} />
        <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
          <span className="skeleton" style={{ width: 80, height: 72 }} />
          <div style={{ flex: 1, paddingTop: 8, display: 'flex', flexDirection: 'column', gap: 8 }}>
            <span className="skeleton" style={{ width: 80, height: 22 }} />
            <span className="skeleton" style={{ width: '100%', height: 14 }} />
            <span className="skeleton" style={{ width: '80%', height: 14 }} />
          </div>
        </div>
      </div>
    );
  }
  const cat = getCategory(aqi);
  return (
    <div className="city-card fade-up">
      <div className="city-card__label">Mumbai · AQI summary</div>
      <div className="city-card__method">{overview?.basis} · {overview?.kind}</div>
      <div className="city-card__body">
        <div className="city-card__number" style={{ color: cat.color }}>{aqi??'Pending'}</div>
        <div className="city-card__info">
          <span className="city-card__cat" style={{ background: cat.color }}>{cat.label}</span>
          <p className="city-card__desc">{aqi==null?'No verified records are available for this summary.':'Conditions differ by location. See observation dates in the summary details.'}</p>
        </div>
      </div>
      {aqi != null && (
        <div className="city-card__scale" role="img" aria-label={`AQI ${aqi} on a scale of 0 to 500`}>
          <div className="city-card__ramp" style={{ background: `linear-gradient(90deg, ${AQI_RAMP.map(([v, c]) => `${c} ${(v / 5)}%`).join(', ')})` }} />
          <i style={{ left: `${Math.min(100, Math.max(0, (aqi / 500) * 100))}%`, background: cat.color }} />
        </div>
      )}
      <details className="city-summary-details"><summary>How this summary is calculated</summary><p>{overview?.coverage}</p><p>{overview?.method}</p>{overview?.earliest&&<p>Record / calculation origins: {ist(overview.earliest)} – {ist(overview.latest)} IST.</p>}<p>{overview?.note}</p></details>
    </div>
  );
}

// ─────────────────────────────────────────────────────────
// Ward summary cards — live cleanest/worst
// ─────────────────────────────────────────────────────────
const LAYERS = [
  { key: 'stations', label: 'Stations' },
  { key: 'heatmap', label: 'Heatmap' },
  { key: 'boundaries', label: 'Boundaries' },
  { key: 'sensors', label: 'Sensor survey candidates' },
  { key: 'wasteBurn', label: 'Heat observations & waste sites' },
];


function LayerToggles({ layers, onChange, availability={} }) {
  return (
    <div className="layers">
      <div className="section-label layers__heading">Map layers</div>
      <div className="layers__grid">
        {LAYERS.map(({ key, label }) => {
          const on = layers[key];
          const disabled=availability[key]?.available===false;
          return (
            <label key={key} className="toggle-row" htmlFor={`toggle-${key}`}>
              <button id={`toggle-${key}`} role="switch" aria-checked={Boolean(on)&&!disabled} disabled={disabled} title={disabled?availability[key].reason:label}
                className="toggle-switch" onClick={() => onChange(key, !on)}
                aria-label={`Toggle ${label} layer`}>
                <span className="toggle-thumb" />
              </button>
              <span className="toggle-label">{label}{availability[key]?.count!=null&&<small style={{display:'block',fontSize:9,color:'var(--muted)'}}>{key==='sensors'?`Showing ${Math.min(availability.sensors.count,SENSOR_MARKER_LIMIT)} of ${availability.sensors.count} survey locations`:`${availability[key].mappedSites??0} waste sites ? ${availability[key].observations??0} heat observations`}</small>}{availability[key]?.error&&<small role="status">Refresh to retry</small>}</span>
            </label>
          );
        })}
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────
// Station list — live sorted list
// ─────────────────────────────────────────────────────────
function StationList({ stations, selectedId, onSelect, loading }) {
  const sorted = [...(stations ?? [])].sort((a,b)=>Number(b.is_current_aqi)-Number(a.is_current_aqi)||(b.aqi??-1)-(a.aqi??-1));

  if (loading) {
    return (
      <div className="station-list">
        <div className="section-label station-list__heading">Station bulletin · latest available</div>
        <div className="station-list__inner">
          {[...Array(6)].map((_, i) => (
            <div key={i} style={{
              display: 'flex', alignItems: 'center', justifyContent: 'space-between',
              padding: '9px 10px', gap: 10,
            }}>
              <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 5 }}>
                <span className="skeleton" style={{ width: '70%', height: 13 }} />
                <span className="skeleton" style={{ width: '45%', height: 11 }} />
              </div>
              <span className="skeleton" style={{ width: 40, height: 24, borderRadius: 99 }} />
            </div>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="station-list">
      <div className="section-label station-list__heading">Station bulletin · latest available</div>
      {sorted.length === 0 && <p className="station-list__empty">No stations available.</p>}
      <div className="station-list__inner">
        {sorted.map(s => {
          const cat = getCategory(s.aqi);
          const sel = s.id === selectedId;
          const record=aqiDisplay(s);
          return (
            <button key={s.id} className={`station-row${sel ? ' station-row--selected' : ''}`}
              onClick={() => onSelect(s)} aria-pressed={sel} data-station-id={s.id}
              aria-label={`${s.full_name??s.name}, ${record.label}, ${s.aqi==null?'record pending':`AQI ${s.aqi}, ${cat.label}`}`}>
              <div className="station-row__left">
                <div className="station-row__name">{s.name}</div>
                <div className="station-row__sub">{s.agency?`${s.agency} · `:''}{s.ward ? `Ward ${s.ward} · ` : ''}{record.kind==='reference'?'Bandra area reference':record.kind==='unavailable'?'Station record pending':cat.label}</div>
                {record.as_of_utc && <time className="station-record-date">{ist(record.as_of_utc)} IST</time>}
              </div>
              <span className={`aqi-badge${record.kind==='historical'?' historical-aqi-badge':''}`} style={{ background: cat.color }}>{s.aqi ?? 'Pending record'}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────
// Population exposure bar — driven by /api/wards
// ─────────────────────────────────────────────────────────
const HEALTH_TIPS = {
  'Good': 'Air quality is satisfactory. No restrictions.',
  'Satisfactory': 'Unusually sensitive people should consider reducing prolonged exertion.',
  'Moderate': 'Sensitive groups (elderly, children, respiratory/heart conditions) should reduce prolonged exertion outdoors.',
  'Poor': 'Everyone should reduce prolonged or heavy exertion. Sensitive groups avoid outdoor activity.',
  'Very Poor': 'Everyone should avoid prolonged exertion. Sensitive groups should stay indoors.',
  'Severe': 'Everyone should avoid all outdoor exertion. Sensitive groups should remain indoors and keep windows closed.',
};

export function Legend() {
  const [open, setOpen] = useState(false);

  // Close on click outside
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return;
    const handler = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [open]);

  return (
    <div ref={ref} style={{ position: 'absolute', bottom: 20, right: 16, zIndex: 100 }}>
      {/* Collapsed toggle button */}
      {!open && (
        <button
          onClick={() => setOpen(true)}
          aria-label="Show AQI scale"
          style={{
            display: 'flex', alignItems: 'center', gap: 7,
            background: 'rgba(255,255,255,0.92)',
            backdropFilter: 'blur(12px)',
            border: '1px solid var(--border)',
            borderRadius: 99,
            boxShadow: '0 2px 12px rgba(0,0,0,0.12)',
            padding: '6px 14px 6px 10px',
            cursor: 'pointer',
            fontFamily: 'Inter, sans-serif',
            fontSize: 12, fontWeight: 600, color: 'var(--text)',
            transition: 'box-shadow 0.2s',
          }}
          onMouseEnter={e => e.currentTarget.style.boxShadow = '0 4px 18px rgba(0,0,0,0.18)'}
          onMouseLeave={e => e.currentTarget.style.boxShadow = '0 2px 12px rgba(0,0,0,0.12)'}
        >
          {/* Mini colour bar */}
          <span style={{ display: 'flex', gap: 2, alignItems: 'center' }}>
            {CATS.map(c => (
              <span key={c.label} style={{
                width: 8, height: 8, borderRadius: '50%', background: c.color,
              }} />
            ))}
          </span>
          AQI Scale
        </button>
      )}

      {/* Expanded popup */}
      {open && (
        <div style={{
          background: 'rgba(255,255,255,0.96)',
          backdropFilter: 'blur(20px)',
          border: '1px solid var(--border)',
          borderRadius: 14,
          boxShadow: '0 8px 32px rgba(0,0,0,0.16)',
          padding: '14px 16px 10px',
          minWidth: 236,
          animation: 'legendPop 0.18s ease',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
            <div className="section-label" style={{ margin: 0 }}>Air Quality Index</div>
            <button onClick={() => setOpen(false)} aria-label="Close AQI legend" style={{
              background: 'none', border: 'none', cursor: 'pointer',
              color: 'var(--muted)', fontSize: 16, lineHeight: 1, padding: 2,
            }}>✕</button>
          </div>

          {CATS.map(c => (
            <div key={c.label} style={{ marginBottom: 9 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{
                  width: 10, height: 10, borderRadius: '50%',
                  background: c.color, flexShrink: 0,
                }} />
                <span style={{ flex: 1, fontSize: 12.5, fontWeight: 600, color: 'var(--text)' }}>
                  {c.label}
                </span>
                <span style={{
                  fontSize: 11, color: 'var(--muted)',
                  fontVariantNumeric: 'tabular-nums',
                }}>
                  {c.min}–{c.max > 400 ? '500+' : c.max}
                </span>
              </div>
              <div style={{
                marginLeft: 18, marginTop: 2,
                fontSize: 10.5, color: 'var(--muted)', lineHeight: 1.35,
              }}>
                {HEALTH_TIPS[c.label]}
              </div>
            </div>
          ))}

          <div style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid var(--border)', fontSize: 10, color: 'var(--muted)' }}>
            CPCB National Air Quality Index guidelines
          </div>
        </div>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────
// Main LeftPanel
// ─────────────────────────────────────────────────────────
export default function LeftPanel({
  readingChanges = new Map(),
  situation,
  backendDown = false,
  loading = false,
  layers,
  onLayerChange,
  // Live data (from App.jsx after refresh)
  cityAqi,
  overviewHistorical=false,
  overview,
  featureStatus,
  wardExposure,
  stations,
  // Selection
  selectedStation,
  onSelectStation,
  // Forecast chart (passed to estimate card only if shown here)
  // Click-to-estimate card
  onCloseEstimate,
}) {
  return (
    <aside className="panel" aria-label="Station controls">
      {/* 1 Search */}
      <SearchBox stations={stations} onSelect={onSelectStation} />

      {/* 2 City AQI card */}
      <CityAQICard aqi={cityAqi} loading={loading} historical={overviewHistorical} overview={overview}/>
      {!loading&&<LivePriorities situation={situation} stations={stations} observations={readingChanges} onSelect={onSelectStation} offline={backendDown}/>}
      {/* 3 Ward cards */}

      {/* 3b Population exposure bar */}

      {/* 3c Reports from local people */}
      <NeighbourhoodReports wards={wardExposure?.wards ?? []} selectedWard={selectedStation?.ward ? String(selectedStation.ward) : null} />
      <div className="panel__divider" />

      {/* 4 Layer toggles */}
      <LayerToggles layers={layers} onChange={onLayerChange} availability={featureStatus}/>

      <div className="panel__divider" />

      {/* 5 Station list */}
      <StationList
        stations={stations}
        selectedId={selectedStation?.id}
        onSelect={s => { onSelectStation(s); onCloseEstimate?.(); }}
        loading={loading}
      />

      {/* 6 Click-to-estimate card (only when no station selected) */}
    </aside>
  );
}
