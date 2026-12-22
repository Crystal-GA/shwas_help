import React, {useEffect, useMemo, useRef, useState} from 'react';
import {EthPage, Icon, Rise, Brush, Skeleton, Notice} from '../components/ui/ui';
import {getAQIColorSmooth} from '../utils/aqi';
import {getBestTime, headline, smoothPath, windowText, dayWord, hourLabel, istHour, greeting, VERDICTS, store} from '../utils/features';
import {bestTimePlace} from '../utils/bestTimePlace';
import {loadWardData} from '../data/wardData';
import {ptInFeature} from '../utils/geo';

const ACTS = [['walk', 'walk', 'Walk', 'An easy stroll or the walk to the shop'], ['exercise', 'run', 'Exercise', 'Running, cycling, a workout outdoors'], ['school', 'ball', 'School sports', 'PE, practice and matches for children']];
const W = 1000, H = 280, PL = 46, PR = 18, PT = 30, PB = 38;

function Ribbon({timeline, activity, spec}) {
  const [idx, setIdx] = useState(null);
  const ref = useRef(null);
  const n = timeline.length;
  const maxY = Math.max(150, Math.ceil((Math.max(...timeline.map(p => p.upper)) + 15) / 50) * 50);
  const x = i => PL + (i * (W - PL - PR)) / Math.max(1, n - 1);
  const y = v => PT + (1 - v / maxY) * (H - PT - PB);
  const pts = timeline.map((p, i) => [x(i), y(p.aqi)]);
  const line = smoothPath(pts), area = `${line} L${x(n - 1)} ${H - PB} L${x(0)} ${H - PB} Z`;
  const step = (W - PL - PR) / Math.max(1, n - 1);
  const bestIdx = activity?.best ? timeline.findIndex(p => p.time_utc === activity.best.end_utc) : -1;
  const th = spec?.thresholds;
  const bands = th ? [[0, th.ideal, VERDICTS.great.color, 'great'], [th.ideal, th.fine, VERDICTS.fine.color, 'fine'], [th.fine, th.limit, VERDICTS.easy.color, 'go easy'], [th.limit, maxY, VERDICTS.skip.color, 'skip']] : [];
  const move = e => {
    const r = ref.current.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    setIdx(Math.min(n - 1, Math.max(0, Math.round((px - PL) / step))));
  };
  const key = e => {
    if (e.key === 'ArrowRight') { e.preventDefault(); setIdx(i => Math.min(n - 1, (i ?? -1) + 1)); }
    if (e.key === 'ArrowLeft') { e.preventDefault(); setIdx(i => Math.max(0, (i ?? 1) - 1)); }
    if (e.key === 'Escape') setIdx(null);
  };
  const p = idx != null ? timeline[idx] : null;
  const tipLeft = p ? Math.min(86, Math.max(14, (x(idx) / W) * 100)) : 0;
  return (
    <div className="bt-svgwrap">
      <svg className="bt-svg" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Hourly air quality forecast for the next ${n} hours`}>
        <defs>
          <linearGradient id="btStroke" x1="0" x2="1" y1="0" y2="0">{timeline.map((p, i) => <stop key={i} offset={i / Math.max(1, n - 1)} stopColor={getAQIColorSmooth(p.aqi)}/>)}</linearGradient>
          <linearGradient id="btFade" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="#fff" stopOpacity=".95"/><stop offset="1" stopColor="#fff" stopOpacity="0"/></linearGradient>
          <mask id="btMask"><rect x="0" y="0" width={W} height={H} fill="url(#btFade)"/></mask>
          <linearGradient id="btGold" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="#f3d27a" stopOpacity=".75"/><stop offset="1" stopColor="#f3d27a" stopOpacity=".12"/></linearGradient>
        </defs>
        {bands.map(([a, b, c, label]) => <g key={label}><rect x={PL} y={y(Math.min(b, maxY))} width={W - PL - PR} height={Math.max(0, y(a) - y(Math.min(b, maxY)))} fill={c} opacity=".07"/>
          <text x={W - PR - 4} y={y(Math.min(b, maxY)) + 14} textAnchor="end" fontSize="11" fill={c} opacity=".85">{label}</text></g>)}
        {timeline.map((pt, i) => { const h = istHour(pt.time_utc); return (h < 6 || h >= 19) ? <rect key={i} x={x(i) - step / 2} y={PT} width={step} height={H - PT - PB} fill="#1f4d3a" opacity=".05"/> : null; })}
        {bestIdx >= 0 && <rect className="bt-best" x={x(bestIdx) - step / 2} y={PT - 6} width={step} height={H - PT - PB + 6} rx="10" fill="url(#btGold)"/>}
        <path d={area} fill="url(#btStroke)" opacity=".28" mask="url(#btMask)"/>
        <path className="bt-line" pathLength="1" d={line} fill="none" stroke="url(#btStroke)" strokeWidth="5" strokeLinecap="round"/>
        {timeline.map((pt, i) => i % 3 === 0 && <text key={i} x={x(i)} y={H - 12} textAnchor="middle" fontSize="12" fill="#7b8d84">{hourLabel(pt.time_utc)}</text>)}
        {[0, 50, 100, 150, 200, 300].filter(v => v <= maxY).map(v => <text key={v} x={PL - 10} y={y(v) + 4} textAnchor="end" fontSize="11" fill="#7b8d84">{v}</text>)}
        {p && <g><line x1={x(idx)} x2={x(idx)} y1={PT} y2={H - PB} stroke="#1b2a24" strokeOpacity=".25" strokeDasharray="3 4"/><circle cx={x(idx)} cy={y(p.aqi)} r="9" fill="#fff" stroke={getAQIColorSmooth(p.aqi)} strokeWidth="5"/></g>}
      </svg>
      {bestIdx >= 0 && !p && <div className="bt-note" style={{left: `${(x(bestIdx) / W) * 100}%`, top: '6%'}}>your best hour
        <svg width="34" height="26" viewBox="0 0 34 26" fill="none" stroke="#8a6a12" strokeWidth="1.8" strokeLinecap="round"><path d="M17 2c-8 2-10 10-3 18m0 0l-5-4m5 4l4-5"/></svg></div>}
      {p && <div className="bt-tip" style={{left: `${tipLeft}%`}}><div className="eth-small">{hourLabel(p.time_utc)}</div><b style={{color: getAQIColorSmooth(p.aqi)}}>{p.aqi}</b> <span className="eth-small">{p.category}</span>
        <i>{ACTS.map(([k,, l]) => <span key={k} style={{'--c': VERDICTS[p.verdicts[k]].color}}>{l}</span>)}</i></div>}
      <div ref={ref} className="bt-scrub" tabIndex={0} role="slider" aria-label="Scrub through the hours" aria-valuemin={0} aria-valuemax={n - 1} aria-valuenow={idx ?? 0}
        aria-valuetext={p ? `${hourLabel(p.time_utc)}: AQI ${p.aqi}, ${p.category}` : 'No hour selected'} onPointerMove={move} onPointerDown={move} onPointerLeave={() => setIdx(null)} onKeyDown={key}/>
    </div>
  );
}

export default function BestTime({directory = [], onOpenAlerts}) {
  const [place, setPlace] = useState(() => bestTimePlace(store('shwas_place')));
  const [act, setAct] = useState('walk');
  const [state, setState] = useState({data: null, loading: true, error: null});
  const [geoMsg, setGeoMsg] = useState(()=>store('shwas_place')&&!bestTimePlace(store('shwas_place'))?'Your saved location is outside Mumbai. Choose a Mumbai ward below.':'');
  const [copied, setCopied] = useState(false);
  const [tries, setTries] = useState(0);

  const fallback = useMemo(() => [...directory].filter(w => w.station_ids?.length).sort((a, b) => (b.population ?? 0) - (a.population ?? 0))[0]?.code, [directory]);
  const selected = place ?? (fallback ? {ward: fallback} : null);
  const sel = JSON.stringify(selected);

  useEffect(()=>{
    const saved=store('shwas_place');
    if(saved&&!bestTimePlace(saved))store('shwas_place',null);
  },[]);

  useEffect(() => {
    if (!selected) return undefined;
    const ctl = new AbortController();
    setState({data: null, loading: true, error: null});
    const params = selected.ward ? {ward: selected.ward} : {latitude: selected.lat, longitude: selected.lon};
    getBestTime(params, ctl.signal).then(data => {if(!ctl.signal.aborted)setState({data, loading: false, error: null});})
      .catch(e => {
        if(ctl.signal.aborted||e.name==='AbortError')return;
        if(!selected.ward&&e.status===422){
          setPlace(null);store('shwas_place',null);
          setGeoMsg('Choose a location inside the mapped Mumbai wards, or select a ward below.');
          return;
        }
        setState({data: null, loading: false, error: e.message});
      });
    return () => ctl.abort();
  }, [sel, tries]); // eslint-disable-line react-hooks/exhaustive-deps

  const choose = value => { const p = value.startsWith('@') ? null : {ward: value}; if (p) { setPlace(p); store('shwas_place', p); } };
  const locate = () => {
    if (!navigator.geolocation) return setGeoMsg('Your browser cannot share a location.');
    setGeoMsg('Finding you…');
    navigator.geolocation.getCurrentPosition(
      async pos => {
        const p=bestTimePlace({lat:pos.coords.latitude,lon:pos.coords.longitude});
        if(!p){setGeoMsg('Your location is outside Mumbai. Please choose a Mumbai ward.');return;}
        try{
          const {geojson}=await loadWardData();
          if(!geojson.features.some(f=>ptInFeature(p.lon,p.lat,f))){setGeoMsg('Choose a location inside the mapped Mumbai wards.');return;}
          setPlace(p);store('shwas_place',p);setGeoMsg('');
        }catch{setGeoMsg('We could not check your area. Please choose a ward instead.');}
      },
      () => setGeoMsg('We could not get your location. You can pick a ward instead.'), {timeout: 10000});
  };

  const {data} = state;
  const activity = data?.activities[act];
  const h = headline(activity);
  const nowTile = data?.timeline[0];
  const v = VERDICTS[activity?.verdict ?? 'unknown'];
  const placeName = data?.place?.name ?? 'your area';
  const shareText = activity?.best ? `${activity.label} outlook in ${placeName}: ${windowText(activity.best.start_utc, activity.best.end_utc)} ${dayWord(activity.best.start_utc)} (forecast AQI about ${activity.best.aqi}). Via Shwas` : '';
  const copy = async () => { try { await navigator.clipboard.writeText(shareText); setCopied(true); setTimeout(() => setCopied(false), 2200); } catch { /* ignore */ } };

  return (
    <EthPage>
      <Rise className="bt-place">
        <span className="eth-eyebrow">{greeting()}</span>
        <select aria-label="Choose a ward" value={selected?.ward ?? '@'} onChange={e => choose(e.target.value)}>
          {selected && !selected.ward && <option value="@">Near your location</option>}
          {directory.map(w => <option key={w.code} value={w.code}>{w.display_name ?? w.code}</option>)}
        </select>
        <button type="button" className="eth-chip" onClick={locate}><Icon name="pin" size={15}/>Use my location</button>
        {geoMsg && <span className="eth-small" role="status">{geoMsg}</span>}
        {data?.place?.reference_station && <span className="eth-small">Forecast from {data.place.reference_station.name} · {data.place.reference_station.distance_km} km from the selected area point</span>}
      </Rise>

      <div className="bt-hero">
        <Rise i={1}>
          {state.loading && !data ? <><h1 className="eth-h1">Finding a better hour…</h1><Skeleton lines={3} label="Loading the forecast"/></> : state.error ? <>
            <h1 className="eth-h1">The local outlook is taking a moment.</h1><Notice tone="error" action={<button className="eth-btn eth-btn--sm" onClick={() => setTries(t => t + 1)}>Try again</button>}>{state.error}</Notice></> : <>
            {data?.status==='unavailable'?<><h1 className="eth-h1">The local outlook is updating.</h1><p className="eth-lead">{data.notice}</p><button className="eth-chip" onClick={()=>setTries(t=>t+1)}>Check again</button></>:<>
            <h1 className="eth-h1" aria-live="polite">{h.before}<em><Brush>{h.em}</Brush></em>{h.after}</h1>
            <p className="eth-lead">{activity?.best ? <>Around then the air should be <b style={{color: getAQIColorSmooth(activity.best.aqi)}}>AQI {activity.best.aqi}</b>, {activity.best.category.toLowerCase()}{activity.best.upper_aqi > activity.best.aqi ? `, and could reach ${activity.best.upper_aqi}` : ''}. </> : null}
              {nowTile ? <>Next hour is forecast at {nowTile.aqi}, {nowTile.category.toLowerCase()}.</> : null}</p>
            {activity?.reasons?.length>0 && <div className="bt-reasons"><h2>Why this time?</h2><ul>{activity.reasons.map(reason=><li key={reason}>{reason}</li>)}</ul><h2>Before you head out</h2><ul>{activity.precautions?.map(tip=><li key={tip}>{tip}</li>)}</ul></div>}
            <div className="bt-actions">
              <button className="eth-btn" onClick={() => onOpenAlerts?.({ward: data?.place?.ward ?? selected?.ward})}><Icon name="bell" size={17}/>Tell me when it turns bad</button>
              {shareText && <a className="eth-btn eth-btn--ghost" href={`https://wa.me/?text=${encodeURIComponent(shareText)}`} target="_blank" rel="noreferrer"><Icon name="chat" size={17}/>Send to family</a>}
              {shareText && <button className="eth-btn eth-btn--ghost" onClick={copy}><Icon name={copied ? 'check' : 'share'} size={17}/>{copied ? 'Copied' : 'Copy'}</button>}
            </div></>}</>}
        </Rise>
        {data?.status!=='unavailable'&&<Rise i={2} className="bt-acts" role="group" aria-label="Choose an activity">
          {ACTS.map(([k, icon, label, sub]) => { const a = data?.activities[k]; const vv = VERDICTS[a?.verdict ?? 'unknown'];
            return (
              <button key={k} className="bt-act" style={{'--vc': vv.color}} aria-pressed={act === k} onClick={() => setAct(k)}>
                <span className="bt-act__ico"><Icon name={icon} size={24}/></span>
                <span><b>{label}</b><small>{sub}</small></span>
                <span className="bt-act__v">{vv.word}<span>{a?.best ? `${windowText(a.best.start_utc, a.best.end_utc)} ${dayWord(a.best.start_utc)}` : '—'}</span></span>
              </button>); })}
        </Rise>}
      </div>

      {data?.timeline?.length>0&&<details className="eth-card bt-ribbon">
        <summary>See the hourly activity outlook</summary>
        <div className="bt-ribbon__head"><div><h2 className="eth-h2">The next {data?.hours_covered ?? 24} hours</h2><span className="eth-small">Slide across the line to see each hour. Shaded columns are night.</span></div>
          {activity && <span className="eth-small" style={{color: v.color, fontWeight: 700}}>{activity.label}: {v.hint}</span>}</div>
        {data ? <Ribbon key={`${act}-${data.generated_at_utc}`} timeline={data.timeline} activity={activity} spec={activity}/> : <Skeleton lines={5} label="Loading the chart"/>}
        {activity?.also?.length > 0 && <div className="bt-also">Also good: {activity.also.map(w => <span className="eth-chip" key={w.start_utc}>{windowText(w.start_utc, w.end_utc)} · AQI {w.aqi}</span>)}</div>}
      </details>}
      <p className="eth-small" style={{marginTop: 18, maxWidth: '56em'}}>A forecast can change. Choose a quieter route and avoid visible smoke or dust.</p>
    </EthPage>
  );
}
