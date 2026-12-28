import React,{useCallback,useEffect,useState,useRef} from 'react';
import {EthPage,Icon,Notice,Skeleton} from '../components/ui/ui';
import {wardBrief,wardOutlook,deskToken,DESK_KEY} from '../utils/operations';
import {deskCheck} from '../utils/features';
import {getAQIColorSmooth} from '../utils/aqi';
import {ist} from '../utils/coreApi';
import OperationsPanel from '../components/OperationsPanel';

const levels={act:0,watch:1,verify:2,routine:3};
const locality=(name,code)=>name?.replace(/,\s*ward\s+[^,]+$/i,'')??`Ward ${code}`;
function OutlookContext({outlook}){
  const wind=outlook.wind;
  const aligned=outlook.source_screening?.filter(s=>s.wind_relationship==='upwind_screen_only')??[];
  return <details className="office-section"><summary>Wind & inspection context</summary>{wind&&<p>Wind: {wind.speed_mps.toFixed(1)} m/s from {['north','north-east','east','south-east','south','south-west','west','north-west'][Math.round(wind.direction_deg/45)%8]} · {ist(wind.timestamp)} IST.</p>}{aligned.length>0?<p>{aligned.length} recent heat observation{aligned.length>1?'s lie':' lies'} in the incoming wind direction. Verify smoke and conditions on site before attributing any influence.</p>:<p>No time-matched wind and heat evidence supports a source-specific warning here. This does not establish that there is no pollution source.</p>}</details>;
}
export default function WardWorkspace({directory=[],onShowOnMap}){
  const [summary,setSummary]=useState(null),[selected,setSelected]=useState('L');
  const [detail,setDetail]=useState(null),[error,setError]=useState(''),[tab,setTab]=useState('overview');
  const [version,setVersion]=useState(0),[outlook,setOutlook]=useState(null),[forecastBusy,setForecastBusy]=useState(false);
  const [token,setToken]=useState(deskToken),[password,setPassword]=useState(''),[authError,setAuthError]=useState('');
  const wardList=useRef(null);
  useEffect(()=>{
    const c=new AbortController();
    wardBrief(null,c.signal).then(d=>{setSummary(d);setError('');}).catch(e=>{if(e.name!=='AbortError')setError(e.message);});
    return()=>c.abort();
  },[version]);
  useEffect(()=>{const timer=setInterval(()=>{if(!document.hidden)setVersion(v=>v+1);},60000);return()=>clearInterval(timer);},[]);
  useEffect(()=>{
    const c=new AbortController();setDetail(null);setOutlook(null);setForecastBusy(false);
    wardBrief(selected,c.signal).then(setDetail).catch(e=>{if(e.name!=='AbortError')setError(e.message);});
    return()=>c.abort();
  },[selected,version]);
  const rows=[...(summary?.wards??[])].sort((a,b)=>(levels[a.priority.level]-levels[b.priority.level])||((b.current.aqi??-1)-(a.current.aqi??-1)));
  const row=detail??summary?.wards.find(w=>w.ward===selected);
  const name=directory.find(w=>w.code===selected)?.name??locality(row?.name,selected);
  useEffect(()=>{
    if(window.matchMedia('(max-width: 760px)').matches){
      const list=wardList.current,active=list?.querySelector('[aria-pressed="true"]');
      if(active)list.scrollLeft=active.offsetLeft-list.offsetLeft;
    }
  },[selected,summary?.wards.length]);
  async function forecast(){
    const code=selected;setForecastBusy(true);
    try{const result=await wardOutlook(code);setOutlook({ward:code,...result});}catch(e){setOutlook({ward:code,status:'unavailable',label:e.message});}
    finally{setForecastBusy(false);}
  }
  async function unlock(e){e.preventDefault();setAuthError('');try{await deskCheck(password);try{sessionStorage.setItem(DESK_KEY,password);}catch{/* Continue with this tab's in-memory credential. */}setToken(password);setPassword('');}catch(e){setAuthError(e.status===403?'That password was not accepted.':e.message);}}
  const lock=useCallback(()=>{try{sessionStorage.removeItem(DESK_KEY);}catch{/* Storage can be unavailable in private contexts. */}setToken('');},[]);
  return <EthPage className="ward-workspace">
    <header className="office-heading"><div><span className="eth-eyebrow">Mumbai · Ward office</span><h1>Know the ward.<br/><em>Choose the next step.</em></h1><p>Current conditions, changes over time and work that needs a field check.</p></div><button className="eth-chip" onClick={()=>setVersion(v=>v+1)}><Icon name="clock" size={15}/>Refresh</button></header>
    {error&&<Notice tone="error" action={<button onClick={()=>setVersion(v=>v+1)}>Try again</button>}>{error}</Notice>}
    <div className="office-layout">
      <aside ref={wardList} className="office-wards" aria-label="Choose a ward"><div className="office-wards__head"><b>All {rows.length||24} wards</b><small>Inspection priority</small></div>
        {!summary&&<Skeleton label="Loading wards"/>}
        {rows.map(w=><button className="office-ward" key={w.ward} aria-pressed={selected===w.ward} onClick={()=>setSelected(w.ward)}><span><b>{directory.find(d=>d.code===w.ward)?.name??locality(w.name,w.ward)}</b><small>Ward {w.ward} · {w.priority.label}</small></span><strong style={{color:getAQIColorSmooth(w.current.aqi)}}>{w.current.aqi??'—'}</strong></button>)}
      </aside>
      <section className="office-content" aria-label="Selected ward">
        <header className="office-place"><div><span className="eth-eyebrow">Ward {selected}</span><h2>{name}</h2></div>{row?.current.station_ids[0]&&<button className="eth-chip" onClick={()=>onShowOnMap(row.current.station_ids[0])}><Icon name="pin" size={15}/>See monitor on map</button>}</header>
        <nav className="office-tabs" aria-label="Ward workspace"><button aria-current={tab==='overview'?'page':undefined} onClick={()=>setTab('overview')}>Conditions & actions</button><button aria-current={tab==='work'?'page':undefined} onClick={()=>setTab('work')}>Plan & track work</button></nav>
        {tab==='overview'?<>
          {!row?<Skeleton/>:<>
            <div className="office-reading"><div><small>{row.current.label}</small><strong style={{color:getAQIColorSmooth(row.current.aqi)}}>{row.current.aqi??'—'}<span>AQI</span></strong><p>{row.current.observed_at_utc?`${ist(row.current.observed_at_utc)} IST`:'Waiting for a qualified record'}</p>{!row.current.fresh&&<span className="office-tag">Older record · verify before acting</span>}{row.current.kind==='reference'&&<p>Reference: {row.current.reference_station?.name??'nearby monitor'}</p>}</div><div><span className={`office-tag office-tag--${row.priority.level}`}>{row.priority.label}</span><h3>{row.trend.label}</h3><p>{row.priority.reason}</p><p>{row.trend.sentence}</p></div></div>
            <section className="office-section"><div className="office-section__head"><h3>The coming hours</h3><button className="eth-chip" disabled={forecastBusy} onClick={forecast}>{forecastBusy?'Reading the outlook…':'Check the outlook'}</button></div>{outlook?.ward===selected?<><p>{outlook.label}{outlook.status==='available'&&` · ${outlook.first_aqi} → ${outlook.later_aqi} AQI by ${ist(outlook.through_utc)} IST`}</p>{outlook.reference_station&&<small>Forecast reference: {outlook.reference_station.name} · {outlook.reference_station.distance_km} km from the ward reference point.</small>}</>:<p>Load a forecast for this ward when you need it. Current observations stay separate.</p>}</section>
            {outlook?.ward===selected&&outlook.status==='available'&&<OutlookContext outlook={outlook}/>}
            <section className="office-section"><div className="office-section__head"><h3>Where to begin</h3><small>Recommended checks</small></div>
              {!detail?<Skeleton lines={2}/>:<div className="office-actions">{detail.actions.map((a,i)=><article className="office-action" key={a.kind}><span className="office-action__number">{String(i+1).padStart(2,'0')}</span><div><h4>{a.title}</h4><p>{a.reason}</p><strong>{a.next}</strong>{a.location&&<a href={`https://www.openstreetmap.org/?mlat=${a.location.lat}&mlon=${a.location.lon}#map=17/${a.location.lat}/${a.location.lon}`} target="_blank" rel="noreferrer">Open inspection location ↗</a>}{a.policy_url&&<a href={a.policy_url} target="_blank" rel="noreferrer">BMC dust-control guidance ↗</a>}</div></article>)}</div>}
            </section>
            {detail?.evidence?.length>0&&<details className="office-section"><summary>{detail.evidence.length} satellite observations to review</summary><p>Heat observations are dated inspection evidence. They do not confirm waste burning.</p>{detail.evidence.map((s,i)=><div className="office-evidence" key={i}><b>{s.name}</b><span>{ist(s.observed_at_utc)} IST</span><small>{s.source} · {s.lat.toFixed(4)}, {s.lon.toFixed(4)}</small></div>)}</details>}
            {detail&&!detail.evidence_available&&<p className="eth-small">Inspection evidence is refreshing; no conclusion about local fires can be drawn.</p>}
            <footer className="office-note">Progress objective: AQI 100 or below. Review the same monitors over time; record field work before comparing outcomes. Population, where used, is Census 2011.</footer>
          </>}
        </>:token?<><div className="office-session"><span>Ward desk unlocked</span><button onClick={lock}>Lock desk</button></div><OperationsPanel key={selected} ward={selected} token={token} onExpired={lock}/></>:<section className="office-unlock"><Icon name="shield" size={30}/><h3>Keep field records in one place.</h3><p>Add verified road jobs, available tankers and permitted water. Then build a route, record completed work and review the results.</p><form onSubmit={unlock}><label className="eth-field">Desk password<input type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)} required/></label><button className="eth-btn">Open ward desk <Icon name="arrow" size={16}/></button></form>{authError&&<Notice tone="error">{authError}</Notice>}</section>}
      </section>
    </div>
  </EthPage>;
}
