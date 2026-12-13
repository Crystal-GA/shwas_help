/**
 * LocalityReport.jsx — third top-bar section: "Report of localities".
 *
 * A read-only, ward-by-ward report built from the same live data the map
 * uses (/api/v2/wards + the station catalogue). No new backend surface:
 * everything shown here is already fetched for the map.
 */
import React, { useMemo, useState } from 'react';
import { CATS, getCategory } from '../utils/aqi';
import './LocalityReport.css';

const fmtPop = n => Number.isFinite(n) && n > 0 ? n.toLocaleString('en-IN') : '—';
const fmtTime = iso => {
  if (!iso) return '—';
  try {
    return new Date(iso.endsWith('Z') ? iso : `${iso}Z`).toLocaleString('en-IN', {
      timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: true,
    });
  } catch { return '—'; }
};

const BASIS_LABEL = {
  reporting_station_average: 'Measured',
  spatial_model: 'Modelled',
  reference_station: 'Reference',
};

export default function LocalityReport({ wards = [], populationByCategory = {}, totalPopulation = 0, lastUpdated, loading }) {
  const [query, setQuery] = useState('');
  const [band, setBand] = useState('all');
  const [sort, setSort] = useState('aqi');

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = wards
      .filter(w => w.ward_name)
      .filter(w => !q || w.ward_name.toLowerCase().includes(q) || String(w.ward_id ?? '').toLowerCase().includes(q))
      .filter(w => band === 'all' || getCategory(w.aqi).label === band);
    const by = {
      aqi: (a, b) => (b.aqi ?? -1) - (a.aqi ?? -1),
      name: (a, b) => a.ward_name.localeCompare(b.ward_name),
      population: (a, b) => (b.population ?? 0) - (a.population ?? 0),
      stations: (a, b) => (b.station_count ?? 0) - (a.station_count ?? 0),
    };
    return [...list].sort(by[sort] ?? by.aqi);
  }, [wards, query, band, sort]);

  const withAqi = wards.filter(w => Number.isFinite(w.aqi));
  const hottest = withAqi.length ? [...withAqi].sort((a, b) => b.aqi - a.aqi)[0] : null;
  const cleanest = withAqi.length ? [...withAqi].sort((a, b) => a.aqi - b.aqi)[0] : null;
  const measured = wards.filter(w => w.basis === 'reporting_station_average').length;
  const totalStations = wards.reduce((s, w) => s + (w.station_count ?? 0), 0);

  // Population split across AQI bands — one stacked bar, no prose.
  const popTotal = CATS.reduce((s, c) => s + (populationByCategory[c.label] ?? 0), 0) || totalPopulation || 1;

  if (loading && !wards.length) {
    return <main className="loc-report" aria-label="Report of localities">
      <div className="loc-report__skeleton" />
    </main>;
  }

  return (
    <main className="loc-report" aria-label="Report of localities">
      <header className="loc-head">
        <div>
          <p className="loc-kicker">SHWAS · LOCALITY REPORT</p>
          <h1>Report of localities</h1>
          <p className="loc-sub">
            {wards.length} localities · {totalStations} station readings in use
            {lastUpdated ? ` · updated ${fmtTime(lastUpdated)}` : ''}
          </p>
        </div>
        <div className="loc-head__actions">
          <label className="loc-search">
            <span className="sr-only">Search locality</span>
            <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search locality…" />
          </label>
          <label className="loc-select">
            <span className="sr-only">Filter by AQI band</span>
            <select value={band} onChange={e => setBand(e.target.value)}>
              <option value="all">All bands</option>
              {CATS.map(c => <option key={c.label} value={c.label}>{c.label}</option>)}
            </select>
          </label>
          <label className="loc-select">
            <span className="sr-only">Sort by</span>
            <select value={sort} onChange={e => setSort(e.target.value)}>
              <option value="aqi">Sort: highest AQI</option>
              <option value="name">Sort: name</option>
              <option value="population">Sort: population</option>
              <option value="stations">Sort: stations</option>
            </select>
          </label>
        </div>
      </header>

      {/* ── KPI strip ── */}
      <section className="loc-kpis" aria-label="Summary">
        <div className="loc-kpi">
          <small>Localities reported</small>
          <b>{wards.length}</b>
          <span>{measured} measured · {wards.length - measured} modelled</span>
        </div>
        <div className="loc-kpi">
          <small>People covered</small>
          <b>{fmtPop(totalPopulation)}</b>
          <span>across the reported localities</span>
        </div>
        <div className="loc-kpi loc-kpi--high">
          <small>Highest</small>
          <b style={{ color: hottest ? getCategory(hottest.aqi).color : undefined }}>
            {hottest ? Math.round(hottest.aqi) : '—'}
          </b>
          <span>{hottest?.ward_name ?? 'No reading'}</span>
        </div>
        <div className="loc-kpi loc-kpi--ok">
          <small>Lowest</small>
          <b style={{ color: cleanest ? getCategory(cleanest.aqi).color : undefined }}>
            {cleanest ? Math.round(cleanest.aqi) : '—'}
          </b>
          <span>{cleanest?.ward_name ?? 'No reading'}</span>
        </div>
      </section>

      {/* ── Population by AQI band ── */}
      <section className="loc-pop" aria-label="Population by AQI band">
        <h2>People by air-quality band</h2>
        <div className="loc-pop__bar">
          {CATS.map(c => {
            const v = populationByCategory[c.label] ?? 0;
            if (!v) return null;
            const pct = (v / popTotal) * 100;
            return <span key={c.label} className="loc-pop__seg"
              style={{ width: `${pct}%`, background: c.color }}
              title={`${c.label}: ${fmtPop(v)} (${pct.toFixed(1)}%)`} />;
          })}
        </div>
        <div className="loc-pop__keys">
          {CATS.map(c => {
            const v = populationByCategory[c.label] ?? 0;
            if (!v) return null;
            return <span key={c.label} className="loc-pop__key">
              <i style={{ background: c.color }} />
              {c.label} <b>{((v / popTotal) * 100).toFixed(1)}%</b>
            </span>;
          })}
        </div>
      </section>

      {/* ── Locality table ── */}
      <section className="loc-table-wrap" aria-label="Locality list">
        <table className="loc-table">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Locality</th>
              <th scope="col">AQI</th>
              <th scope="col">Band</th>
              <th scope="col">Population</th>
              <th scope="col">Stations</th>
              <th scope="col">Basis</th>
              <th scope="col">Recorded</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((w, i) => {
              const cat = getCategory(w.aqi);
              const pct = Number.isFinite(w.aqi) ? Math.max(3, Math.min(100, (w.aqi / 500) * 100)) : 0;
              return (
                <tr key={w.ward_id ?? w.ward_name}>
                  <td className="loc-rank">{i + 1}</td>
                  <td className="loc-name">
                    <b>{w.ward_name}</b>
                    {w.is_estimated && <small>estimated · no reporting station</small>}
                  </td>
                  <td className="loc-aqi">
                    <span className="loc-aqi__val" style={{ color: cat.color }}>
                      {Number.isFinite(w.aqi) ? Math.round(w.aqi) : '—'}
                    </span>
                    <span className="loc-aqi__track">
                      <span className="loc-aqi__fill" style={{ width: `${pct}%`, background: cat.color }} />
                    </span>
                  </td>
                  <td><span className="loc-chip" style={{ background: `${cat.color}22`, color: cat.color }}>{cat.label}</span></td>
                  <td className="loc-num">{fmtPop(w.population)}</td>
                  <td className="loc-num">{w.station_count ?? 0}</td>
                  <td>
                    <span className={`loc-basis loc-basis--${w.basis === 'reporting_station_average' ? 'measured' : 'modelled'}`}>
                      {BASIS_LABEL[w.basis] ?? 'Modelled'}
                    </span>
                  </td>
                  <td className="loc-time">{fmtTime(w.recorded_at_utc)}</td>
                </tr>
              );
            })}
            {!rows.length && (
              <tr><td colSpan={8} className="loc-empty">No locality matches that filter.</td></tr>
            )}
          </tbody>
        </table>
      </section>

      <p className="loc-foot">
        Bands follow the CPCB AQI scale. Measured localities use a live reporting station;
        the rest are spatial estimates and are labelled as such.
      </p>
    </main>
  );
}
