import React, {useEffect, useMemo, useState} from 'react';
import {EthPage, Icon, Rise, Brush, Skeleton, Notice} from '../components/ui/ui';
import CountUp from '../components/charts/CountUp';
import {getAQIColorSmooth} from '../utils/aqi';
import {getDataStations, STATIONS_CSV_URL, fmtAge} from '../utils/features';

const FRESH = {live: 'Reporting now', recent: 'Within a day', stale: 'Old reading', none: 'No reading'};
const PL = {pm25: 'PM2.5', pm10: 'PM10', no2: 'NO₂', so2: 'SO₂', co: 'CO', o3: 'O₃', nh3: 'NH₃'};
const when = iso => iso ? new Date(iso).toLocaleString('en-IN', {day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata'}) : '—';

export default function DataStations({onShowOnMap}) {
  const [state, setState] = useState({data: null, loading: true, error: null});
  const [tries, setTries] = useState(0);
  const [q, setQ] = useState('');
  const [agency, setAgency] = useState('all');
  const [tier, setTier] = useState('all');
  const [open, setOpen] = useState(null);

  useEffect(() => {
    const ctl = new AbortController();
    setState(s => ({...s, loading: true, error: null}));
    getDataStations(ctl.signal).then(data => setState({data, loading: false, error: null})).catch(e => e.name !== 'AbortError' && setState({data: null, loading: false, error: e.message}));
    return () => ctl.abort();
  }, [tries]);

  const {data} = state;
  const rows = useMemo(() => (data?.stations ?? []).filter(s => (agency === 'all' || s.agency === agency) && (tier === 'all' || s.tier === tier)
    && (!q.trim() || `${s.name} ${s.ward ?? ''} ${s.agency ?? ''}`.toLowerCase().includes(q.trim().toLowerCase()))), [data, q, agency, tier]);
  const sum = data?.summary;

  return (
    <EthPage>
      <Rise><span className="eth-eyebrow">Trust</span>
        <h1 className="eth-h1">Where every number <em><Brush>comes from</Brush></em></h1>
        <p className="eth-lead">Every station behind the map, who runs it, what it last told us, and how much to trust it. Nothing here is hidden, and you can take all of it with you.</p>
        <div className="bt-actions"><a className="eth-btn" href={STATIONS_CSV_URL} download><Icon name="download" size={17}/>Download all as CSV</a>
          <a className="eth-btn eth-btn--ghost" href="#how-its-made" onClick={e => { e.preventDefault(); document.getElementById('how-its-made')?.scrollIntoView({behavior: 'smooth'}); }}>How it’s made</a></div></Rise>

      {state.error ? <div style={{marginTop: 24}}><Notice tone="error" action={<button className="eth-btn eth-btn--sm" onClick={() => setTries(t => t + 1)}>Try again</button>}>{state.error}</Notice></div>
        : state.loading && !data ? <div className="eth-card" style={{marginTop: 24}}><Skeleton lines={6} label="Loading stations"/></div> : <>
        <Rise i={1} className="ds-tiles">
          {[[sum.total, 'stations in the catalogue'], [sum.with_current_reading, 'reporting in the last 3 hours'], [sum.by_tier.official, 'official government monitors'], [sum.by_tier.unconfirmed + sum.by_tier.low_cost, 'low-cost or still to be confirmed']].map(([v, l]) =>
            <div key={l} className="eth-card ds-tile"><b><CountUp value={v}/></b><span>{l}</span></div>)}
        </Rise>
        <Rise i={2} className="ds-bar">
          <div className="ds-search eth-field"><Icon name="search" size={17}/><input type="search" placeholder="Search a station or ward" value={q} onChange={e => setQ(e.target.value)} aria-label="Search stations"/></div>
          <div className="eth-seg" role="group" aria-label="Agency">{['all', ...sum.by_agency.map(a => a.agency)].map(a => <button key={a} aria-pressed={agency === a} onClick={() => setAgency(a)}>{a === 'all' ? 'All agencies' : a}</button>)}</div>
          <div className="eth-seg" role="group" aria-label="Type">{[['all', 'Any type'], ['official', 'Official'], ['unconfirmed', 'To confirm'], ['low_cost', 'Low-cost']].map(([k, l]) => <button key={k} aria-pressed={tier === k} onClick={() => setTier(k)}>{l}</button>)}</div>
        </Rise>
        <div className="ds-list" aria-live="polite">
          {rows.length === 0 && <Notice>No station matches that. Try clearing a filter.</Notice>}
          {rows.map(s => { const a = s.last_reading; const isOpen = open === s.id; return (
            <Rise key={s.id} className="ds-row" data-open={isOpen}>
              <button className="ds-head" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : s.id)}>
                <span className="ds-name"><b>{s.name}</b><small>{s.agency_name ?? 'Operator not recorded'}{s.ward ? ` · ward ${s.ward}` : ''}</small></span>
                <span className={`ds-pill ds-pill--${s.tier}`}>{s.tier_label}</span>
                <span className="ds-aqi">{a.aqi != null ? <><i style={{'--c': getAQIColorSmooth(a.aqi)}}/><span><b>{Math.round(a.aqi)}</b><small>{a.category}{a.kind === 'historical' ? ' · old' : ''}</small></span></> : <span className="eth-small">No AQI</span>}</span>
                <span className={`ds-fresh ds-fresh--${s.freshness}`}><i/>{FRESH[s.freshness]}</span>
                <Icon name="arrow" size={16} className="ds-chev"/>
              </button>
              <div className="ds-more"><div><div className="ds-in">
                <p className="eth-small" style={{margin: 0}}><b>Why “{s.tier_label}”?</b> {s.tier_basis} <i>({s.tier_source})</i></p>
                <div className="ds-pol">{Object.entries(s.pollutants).length ? Object.entries(s.pollutants).map(([p, r]) => <div key={p}>{PL[p] ?? p}<b>{r.value} <em>{r.unit}</em></b>{when(r.observed_at_utc)}{r.age_hours != null && ` · ${fmtAge(r.age_hours)} ago`}</div>) : <span className="eth-small">No pollutant readings stored for this station yet.</span>}</div>
                <p className="eth-small" style={{margin: 0}}>{a.source ? `AQI source: ${a.source}. ` : ''}{s.coordinates_verified ? 'Location verified.' : 'Location not verified, so this station is not placed on the map or in a ward.'}</p>
                <div className="as-row">{s.coordinates_verified && onShowOnMap && <button className="eth-btn eth-btn--sm" onClick={() => onShowOnMap(s.id)}><Icon name="pin" size={15}/>Show on map</button>}</div>
              </div></div></div>
            </Rise>); })}
        </div>
        <section className="ds-method" id="how-its-made"><span className="eth-eyebrow">Method</span><h2 className="eth-h1" style={{fontSize: 34}}>{data.method.title}</h2>
          {data.method.sections.map((sec, i) => <details key={sec.id} open={i === 0}><summary>{sec.heading}</summary>{sec.body.map((t, k) => <p key={k}>{t}</p>)}</details>)}
          <p className="eth-small" style={{marginTop: 16}}>Table generated {when(data.generated_at_utc)} IST.</p></section>
      </>}
    </EthPage>
  );
}