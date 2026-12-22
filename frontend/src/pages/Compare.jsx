import React, {useEffect, useMemo, useState} from 'react';
import {EthPage, Icon, Rise, Brush, Skeleton, Notice} from '../components/ui/ui';
import CountUp from '../components/charts/CountUp';
import {getAQIColorSmooth} from '../utils/aqi';
import {getCompare, smoothPath, runs, changeSentence} from '../utils/features';

const COLORS = ['#1f4d3a', '#C8743A', '#3A6EA5', '#8a6a12'];
const W = 800, H = 250, PL = 40, PR = 14, PT = 14, PB = 30;
const dayLabel = iso => new Date(iso + 'T00:00:00').toLocaleDateString('en-IN', {day: 'numeric', month: 'short'});

function TrendChart({series, days}) {
  const [idx, setIdx] = useState(null);
  const n = series[0]?.points.length ?? 0;
  const vals = series.flatMap(s => s.points.map(p => p.aqi)).filter(v => v != null);
  if (!n || !vals.length) return <p className="eth-small" style={{padding: '24px 0'}}>No readings to draw for these days yet.</p>;
  const maxY = Math.max(120, Math.ceil((Math.max(...vals) + 10) / 50) * 50);
  const x = i => PL + (i * (W - PL - PR)) / Math.max(1, n - 1), y = v => PT + (1 - v / maxY) * (H - PT - PB);
  const every = Math.ceil(n / 7);
  const move = e => { const r = e.currentTarget.getBoundingClientRect(); setIdx(Math.min(n - 1, Math.max(0, Math.round((((e.clientX - r.left) / r.width) * W - PL) / ((W - PL - PR) / Math.max(1, n - 1)))))); };
  return (
    <div className="cp-chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Daily air quality over the last ${days} days`}>
        {[50, 100, 200, 300].filter(v => v < maxY).map(v => <g key={v}><line x1={PL} x2={W - PR} y1={y(v)} y2={y(v)} stroke="#1f4d3a" strokeOpacity=".08"/><text x={PL - 8} y={y(v) + 4} textAnchor="end" fontSize="11" fill="#7b8d84">{v}</text></g>)}
        {series[0].points.map((p, i) => i % every === 0 && <text key={i} x={x(i)} y={H - 8} textAnchor="middle" fontSize="11" fill="#7b8d84">{dayLabel(p.day)}</text>)}
        {series.map(s => (
          <g key={s.key}>
            {s.fill && runs(s.points).filter(r => r.length > 1).map((r, k) => { const pts = r.map(([i, v]) => [x(i), y(v)]); return <path key={k} d={`${smoothPath(pts)} L${pts[pts.length - 1][0]} ${H - PB} L${pts[0][0]} ${H - PB}Z`} fill={s.color} opacity=".1"/>; })}
            {runs(s.points).map((r, k) => r.length > 1
              ? <path key={k} className="cp-line" pathLength="1" d={smoothPath(r.map(([i, v]) => [x(i), y(v)]))} fill="none" stroke={s.color} strokeWidth={s.dashed ? 2.4 : 4} strokeDasharray={s.dashed ? '1' : undefined} strokeLinecap="round" style={s.dashed ? {strokeDasharray: '7 7', animation: 'none', strokeDashoffset: 0} : undefined} opacity={s.dashed ? .75 : 1}/>
              : <circle key={k} cx={x(r[0][0])} cy={y(r[0][1])} r="4" fill={s.color}/>)}
          </g>))}
        {idx != null && <g><line x1={x(idx)} x2={x(idx)} y1={PT} y2={H - PB} stroke="#1b2a24" strokeOpacity=".25" strokeDasharray="3 4"/>
          {series.map(s => s.points[idx].aqi != null && <circle key={s.key} cx={x(idx)} cy={y(s.points[idx].aqi)} r="6" fill="#fff" stroke={s.color} strokeWidth="3.5"/>)}</g>}
      </svg>
      {idx != null && <div className="bt-tip" style={{left: `${Math.min(84, Math.max(16, (x(idx) / W) * 100))}%`, top: -4}}>
        <div className="eth-small">{dayLabel(series[0].points[idx].day)}</div>
        {series.map(s => <div key={s.key} style={{display: 'flex', gap: 8, alignItems: 'center'}}><span className="cp-dot" style={{'--c': s.color}}/><span style={{flex: 1}}>{s.label}</span><b style={{fontSize: 16}}>{s.points[idx].aqi ?? '–'}</b></div>)}</div>}
      <div className="bt-scrub" onPointerMove={move} onPointerDown={move} onPointerLeave={() => setIdx(null)}/>
    </div>
  );
}

export default function Compare({directory = []}) {
  const withStations = useMemo(() => directory.filter(w => w.station_ids?.length).sort((a, b) => (b.population ?? 0) - (a.population ?? 0)), [directory]);
  const [codes, setCodes] = useState([]);
  const [days, setDays] = useState(7);
  const [focus, setFocus] = useState(0);
  const [state, setState] = useState({data: null, loading: true, error: null});
  const [tries, setTries] = useState(0);
  const chosen = codes.length ? codes : withStations.slice(0, 2).map(w => w.code);
  const key = chosen.join(',');
  const nameOf = c => directory.find(w => w.code === c)?.name ?? c;

  useEffect(() => {
    if (!key) return undefined;
    const ctl = new AbortController();
    setState(s => ({...s, loading: true, error: null}));
    getCompare(key.split(','), days, ctl.signal).then(data => setState({data, loading: false, error: null})).catch(e => e.name !== 'AbortError' && setState({data: null, loading: false, error: e.message}));
    return () => ctl.abort();
  }, [key, days, tries]);

  const toggle = c => setCodes(prev => { const cur = prev.length ? prev : chosen; return cur.includes(c) ? (cur.length > 1 ? cur.filter(x => x !== c) : cur) : cur.length < 4 ? [...cur, c] : cur; });
  const {data} = state;
  const f = data?.wards[Math.min(focus, (data?.wards.length ?? 1) - 1)];
  const sentence = changeSentence(f?.summary, days);
  const wardSeries = data?.wards.filter(w => w.has_stations).map((w, i) => ({key: w.code, label: nameOf(w.code), color: COLORS[chosen.indexOf(w.code) % 4], points: w.this}));
  const race = data?.wards.filter(w => w.summary.mean != null).sort((a, b) => b.summary.mean - a.summary.mean);
  const maxMean = Math.max(100, ...(race ?? []).flatMap(w => [w.summary.mean, w.summary.last_year_mean ?? 0]));

  return (
    <EthPage>
      <Rise><span className="eth-eyebrow">History</span>
        <h1 className="eth-h1">How does the air <em><Brush>compare</Brush></em>?</h1>
        <p className="eth-lead">Explore recent readings and compare neighbouring wards. Last-year comparisons appear when matching records are available.</p></Rise>

      <Rise i={1} className="cp-ctrl">
        {chosen.map((c, i) => <button key={c} className="eth-chip" aria-pressed="true" style={{background: COLORS[i % 4], borderColor: COLORS[i % 4]}} onClick={() => toggle(c)} title="Remove from comparison">{nameOf(c)} <Icon name="close" size={13}/></button>)}
        {chosen.length < 4 && <select className="eth-chip" aria-label="Add a ward" value="" onChange={e => e.target.value && toggle(e.target.value)} style={{paddingRight: 8}}>
          <option value="">+ Add a ward</option>{directory.filter(w => !chosen.includes(w.code)).map(w => <option key={w.code} value={w.code}>{w.name ?? w.code}{w.station_ids?.length ? '' : ' (no station)'}</option>)}</select>}
        <span style={{flex: 1}}/>
        <div className="eth-seg" role="group" aria-label="Time span">{[7, 14, 30].map(d => <button key={d} aria-pressed={days === d} onClick={() => setDays(d)}>{d} days</button>)}</div>
      </Rise>

      {state.error ? <Notice tone="error" action={<button className="eth-btn eth-btn--sm" onClick={() => setTries(t => t + 1)}>Try again</button>}>{state.error}</Notice>
        : state.loading && !data ? <div className="eth-card"><Skeleton lines={5} label="Loading history"/></div> : data && (
        <div className="cp-grid">
          <Rise i={2} className="eth-card">
            <div style={{display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 6}}>
              {data.wards.map((w, i) => <button key={w.code} className="eth-chip" aria-pressed={focus === i} onClick={() => setFocus(i)}><span className="cp-dot" style={{'--c': COLORS[i % 4]}}/>{nameOf(w.code)}</button>)}</div>
            <span className="eth-small">{dayLabel(data.period.start)} – {dayLabel(data.period.end)}{f?.summary.change_pct != null && <> compared with {dayLabel(data.last_year_period.start)} – {dayLabel(data.last_year_period.end)} last year</>}</span>
            {f?.has_stations ? <>
              <div className="cp-big" style={{color: f.summary.change_pct == null ? undefined : f.summary.change_pct < 0 ? '#2d7d5b' : '#b5532a'}}>
                {f.summary.change_pct != null && Math.abs(f.summary.change_pct) >= 3 ? <><CountUp value={Math.round(Math.abs(f.summary.change_pct))}/>% {f.summary.change_pct < 0 ? 'cleaner' : 'higher'}</> : sentence.big}</div>
              <p className="eth-lead" style={{fontSize: 15}}>{sentence.text}{f.summary.change_pct != null && f.summary.mean != null && <> This period averaged <b style={{color: getAQIColorSmooth(f.summary.mean)}}>AQI {f.summary.mean}</b>{f.summary.last_year_mean != null && <>, against {f.summary.last_year_mean} then</>}.</>}</p>
              <TrendChart days={days} series={[...(f.summary.last_year_days_with_data ? [{key: 'ly', label: 'Last year', color: '#87958F', dashed: true, points: f.last_year}] : []), {key: 'ty', label: 'This period', color: COLORS[focus % 4], fill: true, points: f.this}]}/>
              <div className="cp-legend">{f.summary.last_year_days_with_data > 0 && <span><i className="d" style={{'--c': '#87958F'}}/>Same days last year</span>}<span><i style={{'--c': COLORS[focus % 4]}}/>These days</span>
                {f.summary.worst_day && <span>Worst day: AQI {f.summary.worst_day.aqi} on {dayLabel(f.summary.worst_day.day)}</span>}</div>
              {f.summary.change_pct == null && <p className="eth-small" style={{marginTop: 10}}>Showing available readings. A year-on-year percentage appears once three matching days are recorded in both periods.</p>}
            </> : <Notice tone="warm">{f?.note}</Notice>}
          </Rise>

          {wardSeries?.length > 1 && <Rise i={3} className="eth-card"><h2 className="eth-h2">Ward by ward</h2><span className="eth-small">The same days, side by side. The grey dashed line is every station in the city.</span>
            <TrendChart days={days} series={[...wardSeries, {key: 'city', label: 'City average', color: '#87958F', dashed: true, points: data.city.this}]}/>
            <div className="cp-legend">{wardSeries.map(s => <span key={s.key}><i style={{'--c': s.color}}/>{s.label}</span>)}</div></Rise>}

          <Rise i={4} className="eth-card"><h2 className="eth-h2">The ward race</h2><span className="eth-small">Average AQI over these days, highest first. The dark tick marks last year.</span>
            <div className="cp-race">{race?.map(w => (
              <div className="cp-bar" key={w.code}><div><b>{nameOf(w.code)}</b><small>{w.summary.days_above_100} of {w.summary.days_with_data} days above 100</small></div>
                <div className="cp-bar__t"><span className="cp-bar__f" style={{'--w': `${(w.summary.mean / maxMean) * 100}%`, '--c': getAQIColorSmooth(w.summary.mean)}}/>{w.summary.last_year_mean != null && <span className="cp-bar__y" style={{'--y': `${(w.summary.last_year_mean / maxMean) * 100}%`}} title={`Last year ${w.summary.last_year_mean}`}/>}</div>
                <b style={{fontFamily: 'var(--serif)', fontSize: 20}}>{w.summary.mean}</b></div>))}
              {data.wards.filter(w => !w.has_stations).map(w => <p key={w.code} className="eth-small">{nameOf(w.code)}: {w.note}</p>)}</div></Rise>
          <p className="eth-small" style={{maxWidth: '56em'}}>{data.method}</p>
        </div>)}
    </EthPage>
  );
}
