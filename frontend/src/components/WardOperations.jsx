import React, {useEffect, useRef, useState} from 'react';
import * as maplibregl from 'maplibre-gl';
import {BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer} from 'recharts';
import './WardOperations.css';
import {planningReadiness, completionProblem} from '../utils/forecastWindow';
import ShiftMonitor from './ShiftMonitor';
import {API_BASE} from '../utils/coreApi';

const BASE = (import.meta.env.VITE_OPERATIONS_API || `${API_BASE}/api/v2/operations`).replace(/\/$/,'');
async function api(path, method='GET', body) {
  const response = await fetch(`${BASE}${path}`, {method, signal:AbortSignal.timeout(60000), headers: {'Content-Type':'application/json'}, ...(body ? {body: JSON.stringify(body)} : {})});
  const data = await response.json();
  if (!response.ok) throw new Error(response.status>=500?'Planning is temporarily unavailable. Please try again.':typeof data.detail === 'string'?data.detail:'Check the required fields and times.');
  return data;
}
const localTime = date => new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);
const nextShift = () => {const start = new Date(Date.now()+3600000);start.setMinutes(0,0,0);return [localTime(start),localTime(new Date(start.getTime()+8*3600000))];};
const format = value => new Date(value).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'});
const fields = {
  jobs: [['width_m','Treated width (m)'],['application_l_m2','Application rate (L/m²)'],['service_speed_kph','Treatment speed (km/h)'],['priority','Officer priority (1–5)']],
  vehicles: [['capacity_l','Tank capacity (litres)'],['delivery_l_min','Water delivery rate (litres/minute)']],
  water: [['available_l','Available water for this window (litres)'],['filling_l_min','Filling rate (litres/minute)']],
};
const locations = {jobs:['start','end'],vehicles:['depot'],water:['location']};

function TrialReview({plan}) {
  const [report,setReport]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const [sample,setSample]=useState(()=>({job_id:plan.trips[0]?.job_id||'',area:'treated',phase:'before',observed_at:localTime(new Date()),unit:'ug/m3'}));
  useEffect(()=>{let alive=true;api(`/plans/${plan.id}/review`).then(d=>{if(alive)setReport(d);}).catch(e=>{if(alive)setError(e.message);});return()=>{alive=false;};},[plan]);
  const update=(key,value)=>setSample(s=>({...s,[key]:value}));
  async function save(e){e.preventDefault();setBusy(true);setError('');try{const body={...sample,observed_at:new Date(sample.observed_at).toISOString()};if(body.pm25==='')delete body.pm25;if(body.pm10==='')delete body.pm10;setReport(await api(`/plans/${plan.id}/observations`,'POST',body));setSample(s=>({...s,sample_id:'',pm25:'',pm10:''}));}catch(e){setError(e.message);}finally{setBusy(false);}}
  return <section className="ops-card"><h2>Work results</h2><p>Compare planned and recorded water use, distance and timing.</p>{error&&<p role="alert">{error}</p>}
    {report&&<><p>{report.completed_jobs}/{report.assigned_jobs} jobs completed. {report.approval?.officer&&`Approved by ${report.approval.officer}.`}</p>
      {!report.completed_jobs&&<p>No completion measurements recorded yet. Record completed work to compare the plan with the crew log.</p>}
      {!!report.completed_jobs&&<>
        <div className="ops-stats">{[['Water','actual_water_l','L'],['Distance','actual_distance_km','km'],['Treatment time','actual_treatment_minutes','min']].map(([label,key,unit])=><strong key={key}>{report.totals[key].toLocaleString('en-IN',{maximumFractionDigits:1})} {unit}<small>recorded {label.toLowerCase()}</small></strong>)}</div>
        <p>Comparison covers completed jobs only. Distance includes the full depot-to-depot trip; time covers road treatment only. A lower value is not automatically a saving or better performance.</p>
        <button onClick={()=>exportTrialReport(report)}>Download trial comparison</button>
        <div className="ops-table-scroll"><table><caption>Actual minus planned, for completed jobs</caption><thead><tr><th>Road / measure</th><th>Planned</th><th>Recorded</th><th>Difference</th></tr></thead><tbody>{report.actuals.flatMap(r=>[
          ['Water (L)','planned_water_l','actual_water_l','water_difference_l'],
          ['Full-trip distance (km)','planned_distance_km','actual_distance_km','distance_difference_km'],
          ['Treatment time (min)','planned_treatment_minutes','actual_treatment_minutes','treatment_difference_minutes'],
        ].map(([label,p,a,d])=><tr key={`${r.job_id}-${p}`}><th scope="row">{r.name}: {label}</th><td>{r[p].toFixed(1)}</td><td>{r[a].toFixed(1)}</td><td>{r[d]>0?'+':''}{r[d].toFixed(1)}</td></tr>))}</tbody></table></div>
        {report.actuals.map(r=><p key={r.job_id}><b>{r.name}</b>: treatment started {Math.abs(r.service_start_difference_minutes).toFixed(1)} minutes {r.service_start_difference_minutes<0?'earlier':'later'} than planned. Work record: {r.evidence_reference}.</p>)}
      </>}
      {!!report.pending_jobs?.length&&<p>Awaiting completion records: {report.pending_jobs.map(j=>j.name).join(', ')}.</p>}
      {!!report.descriptive_samples.length&&<div className="ops-table-scroll"><table><thead><tr><th>Area</th><th>Phase</th><th>Instrument</th><th>Pollutant</th><th>Samples</th><th>Mean µg/m³</th></tr></thead><tbody>{report.descriptive_samples.map((r,i)=><tr key={i}><td>{r.area}</td><td>{r.phase}</td><td>{r.instrument_id}</td><td>{r.pollutant}</td><td>{r.n}</td><td>{r.mean_ug_m3.toFixed(1)}</td></tr>)}</tbody></table></div>}{report.excluded_samples.map(r=><p key={r.sample_id}>{r.sample_id}: {r.reason}</p>)}<p>Field readings show observed conditions; other factors can affect pollution.</p></>}
    {['approved','completed'].includes(plan.status)&&<details><summary>Add a measured trial observation</summary><form onSubmit={save}><div className="ops-fields"><label>Job<select value={sample.job_id} onChange={e=>update('job_id',e.target.value)}>{plan.trips.map(t=><option key={t.job_id} value={t.job_id}>{t.job_name}</option>)}</select></label><label>Area<select value={sample.area} onChange={e=>update('area',e.target.value)}><option value="treated">Treated road</option><option value="control">Untreated comparison location</option></select></label><label>Phase<select value={sample.phase} onChange={e=>update('phase',e.target.value)}><option value="before">Before work</option><option value="after">After completed work</option></select></label>
      {[['sample_id','Unique sample ID','text'],['observed_at','Measurement time','datetime-local'],['instrument_id','Instrument ID','text'],['calibration_reference','Calibration reference','text'],['evidence_reference','Measurement log reference','text'],['conditions','Weather, traffic and site notes','text']].map(([k,label,type])=><label key={k}>{label}<input required type={type} value={sample[k]||''} onChange={e=>update(k,e.target.value)}/></label>)}
      {['latitude','longitude'].map(k=><label key={k}>Actual sample {k}<input required type="number" step="any" value={sample.location?.[k]??''} onChange={e=>update('location',{...sample.location,[k]:Number(e.target.value)})}/></label>)}
      {['pm25','pm10'].map(k=><label key={k}>{k==='pm25'?'PM2.5':'PM10'} (µg/m³)<input type="number" min="0" step="any" value={sample[k]??''} onChange={e=>update(k,e.target.value===''?'':Number(e.target.value))}/></label>)}</div><button disabled={busy}>Save reading</button></form></details>}
  </section>;
}

function exportTrialReport(report) {
  const columns=['Ward','Road','Measure','Planned','Recorded','Actual minus planned','Unit','Work reference','Officer'];
  const rows=report.actuals.flatMap(r=>[
    ['Water','planned_water_l','actual_water_l','water_difference_l','L'],
    ['Full-trip distance','planned_distance_km','actual_distance_km','distance_difference_km','km'],
    ['Treatment duration','planned_treatment_minutes','actual_treatment_minutes','treatment_difference_minutes','min'],
  ].map(([label,p,a,d,unit])=>[report.ward,r.name,label,r[p],r[a],r[d],unit,r.evidence_reference,r.officer]));
  downloadCsv(columns,rows,`Shwas-trial-${report.plan_id}.csv`);
}

function exportSheet(plan) {
  const columns=['Job','Vehicle','Refill source','Depart IST','Treat IST','Return IST','Planned litres','Distance km','Status'];
  const rows=plan.trips.map(t=>[t.job_name,t.vehicle_name,t.source_name,format(t.depart_utc),format(t.service_start_utc),format(t.return_utc),t.water_l,t.total_distance_km,plan.status]);
  plan.unserved.forEach(j=>rows.push([j.name,'','','','','','','',`Unserved: ${j.reason}`]));
  downloadCsv(columns,rows,`Shwas-${plan.ward.replaceAll('/','-')}-${plan.id}.csv`);
}

function downloadCsv(columns, rows, filename) {
  const safe=v=>{let s=String(v??'');if(/^[=+@-]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"';};
  const blob=new Blob(['\uFEFF'+[columns,...rows].map(row=>row.map(safe).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'});
  const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=filename;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function RouteMap({plan, picking, onPick}) {
  const [selectedJob,setSelectedJob]=useState('');
  const trips=plan?.trips||[];
  const selected=trips.find(t=>t.job_id===selectedJob);
  const element = useRef(null), instance = useRef(null), pick = useRef(onPick), mode = useRef(picking);
  useEffect(()=>{pick.current=onPick;mode.current=picking;},[onPick,picking]);
  useEffect(() => {
    const map = new maplibregl.Map({container:element.current,center:[72.89,19.08],zoom:10.5,
      style:{version:8,sources:{osm:{type:'raster',tiles:['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],tileSize:256,attribution:'© OpenStreetMap contributors'}},layers:[{id:'osm',type:'raster',source:'osm'}]}});
    instance.current=map;
    map.addControl(new maplibregl.NavigationControl());
    map.on('click', e => {if(mode.current) pick.current({latitude:Number(e.lngLat.lat.toFixed(6)),longitude:Number(e.lngLat.lng.toFixed(6))});});
    return () => {instance.current=null;map.remove();};
  }, []);
  useEffect(() => {
    const map=instance.current;if(!map)return;
    const update=()=>{
      const shown=selected?[selected]:(plan?.trips||[]);
      const data={type:'FeatureCollection',features:shown.filter(t=>t.geometry).map(t=>({type:'Feature',geometry:t.geometry,properties:{name:t.job_name}}))};
      if(map.getSource('trips'))map.getSource('trips').setData(data);
      else {map.addSource('trips',{type:'geojson',data});map.addLayer({id:'trips',type:'line',source:'trips',paint:{'line-color':'#177359','line-width':5,'line-opacity':0.85}});}
      const coords=data.features.flatMap(f=>f.geometry.coordinates);
      if(coords.length){const bounds=new maplibregl.LngLatBounds();coords.forEach(c=>bounds.extend(c));map.fitBounds(bounds,{padding:45,maxZoom:15});}
    };
    if(map.isStyleLoaded())update();else map.once('load',update);
    return ()=>map.off('load',update);
  },[plan,selected]);
  useEffect(()=>{
    const map=instance.current;if(!map||!selected)return;
    const labels=['Depot','Filling point','Road start','Road finish'];
    const markers=(selected.locations||[]).slice(0,4).map((p,i)=>{
      const node=document.createElement('span');node.className='ops-stop';node.textContent=String(i+1);node.setAttribute('aria-label',labels[i]);
      return new maplibregl.Marker({element:node}).setLngLat([p.longitude,p.latitude]).addTo(map);
    });
    return()=>markers.forEach(marker=>marker.remove());
  },[selected]);
  return <div className="ops-map-wrap">{!!trips.length&&<div className="ops-route-choice"><label>Review route<select value={selected?.job_id||''} onChange={e=>setSelectedJob(e.target.value)}><option value="">All planned trips</option>{trips.map(t=><option key={t.job_id} value={t.job_id}>{t.job_name}</option>)}</select></label>{selected&&<><p><b>{selected.vehicle_name}</b> · {selected.water_l} L · {selected.total_distance_km} km</p><ol className="ops-stops"><li>Depot — depart {format(selected.depart_utc)}</li><li>{selected.source_name} — fill {format(selected.refill_start_utc)} to {format(selected.refill_end_utc)}</li><li>Road start — treat {format(selected.service_start_utc)}</li><li>Road finish — complete {format(selected.service_end_utc)}</li><li>Return to depot — {format(selected.return_utc)}</li></ol>{!selected.geometry&&<p className="ops-warning">The saved road route is unavailable. Check the route before approval.</p>}</>}</div>}<div ref={element} className="ops-map"/><p>{picking ? `Click the map to set ${picking}.` : 'Road route preview. Confirm tanker access and local restrictions before dispatch.'}</p></div>;
}

export default function WardOperations() {
  const [clock,setClock]=useState(Date.now);
  useEffect(()=>{const timer=setInterval(()=>setClock(Date.now()),60000);return()=>clearInterval(timer);},[]);
  const [catalog,setCatalog]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const [ward,setWard]=useState(''),[tab,setTab]=useState('plan'),[kind,setKind]=useState('jobs');
  const [form,setForm]=useState({}),[editing,setEditing]=useState(null),[picking,setPicking]=useState(null);
  const [window,setWindow]=useState(nextShift),[plan,setPlan]=useState(null),[officer,setOfficer]=useState('');
  const [checks,setChecks]=useState({}),[completion,setCompletion]=useState({});
  const [cancelReason,setCancelReason]=useState('');
  const [routePreview,setRoutePreview]=useState(null);
  useEffect(()=>{setRoutePreview(null);},[ward,plan?.id]);
  const [roadOptions,setRoadOptions]=useState([]);
  const [pilot,setPilot]=useState(null),[pilotError,setPilotError]=useState(false);
  async function reload(){const c=await api('/catalog');setCatalog(c);setWard(w=>w||(c.wards.includes('L')?'L':c.wards[0])||'');}
  useEffect(()=>{reload().catch(e=>setError(e.message));},[]);
  useEffect(()=>{let alive=true;setRoadOptions([]);if(ward)api(`/roads?ward=${encodeURIComponent(ward)}`).then(d=>{if(alive)setRoadOptions(d.roads);}).catch(()=>{});return()=>{alive=false;};},[ward]);
  useEffect(()=>{let alive=true;setPilot(null);setPilotError(false);if(ward)api(`/pilot?ward=${encodeURIComponent(ward)}`).then(d=>{if(alive)setPilot(d);}).catch(()=>{if(alive)setPilotError(true);});return()=>{alive=false;};},[ward]);
  async function run(fn){setBusy(true);setError('');try{await fn();}catch(e){setError(e.message);}finally{setBusy(false);}}
  function reset(next=kind){setKind(next);setForm({window_start:window[0],window_end:window[1],verified_at:localTime(new Date()),water_type:'treated',available:true,active:true,passes:1});setEditing(null);setPicking(null);}
  function edit(record,type){setKind(type);setEditing(record);setForm({...record,...Object.fromEntries(['window_start','window_end','verified_at','swept_at'].filter(k=>record[k]).map(k=>[k,localTime(new Date(record[k]))]))});setTab('records');}
  const change=(key,value)=>setForm(f=>({...f,[key]:value}));
  async function save(e){e.preventDefault();await run(async()=>{
    const body={...form,ward};delete body.id;delete body.revision;
    ['window_start','window_end','verified_at','swept_at'].forEach(k=>{if(body[k])body[k]=new Date(body[k]).toISOString();else if(k==='swept_at')body[k]=null;});
    if(kind==='jobs'){body.priority=Number(body.priority||3);body.passes=1;}
    await api(editing?`/resources/${kind}/${editing.id}?revision=${editing.revision}`:`/resources/${kind}`,editing?'PUT':'POST',body);
    await reload();reset();
  });}
  const rows = catalog?.resources || {jobs:[],vehicles:[],water:[]};
  const readiness = planningReadiness(rows,ward,window,clock);
  const setup=readiness.filter(step=>!step.ready);
  const shiftStart=Date.parse(window[0]),shiftEnd=Date.parse(window[1]);
  const shiftValid=Number.isFinite(shiftStart)&&Number.isFinite(shiftEnd)&&shiftStart>clock&&shiftEnd>shiftStart&&shiftEnd-shiftStart<=86400000;
  const receiptProblem=completion.job_id?completionProblem(completion,clock):'';
  const completions=Object.fromEntries((plan?.events||[]).filter(e=>e.event_key.startsWith('completion:')).map(e=>[e.payload.job_id,e.payload]));
  return <main className="ward-operations">
    <div className="ops-heading"><div><h1>Ward dust-control planning</h1><p>Inspect → sweep → plan non-potable water trips → verify completion.</p></div>
      <label>Ward<select value={ward} onChange={e=>{setWard(e.target.value);setPlan(null);setCompletion({});setChecks({});setEditing(null);setPicking(null);setForm({});}}>{catalog?.wards.map(w=><option key={w}>{w}</option>)}</select></label></div>
    {error&&<div className="ops-alert" role="alert">{error}<button onClick={()=>setError('')}>Dismiss</button></div>}
    <nav className="ops-tabs" aria-label="Planning sections">{[['plan','Daily plan'],['pilot','Roads to inspect'],['records','Roads, trucks & water'],['history','Saved plans']].map(([key,label])=><button key={key} aria-pressed={tab===key} onClick={()=>{setTab(key);if(key==='records'&&!form.name)reset();}}>{label}</button>)}</nav>
    <div className="ops-layout"><section className="ops-work">
      {tab==='pilot'&&<section className="ops-card"><h2>Roads to inspect in {ward}</h2><p>Check dust conditions and tanker access before adding a road to the work plan.</p>{pilot?<>{pilot.survey_roads.map(r=><article className="ops-trip" key={r.key}><b>{r.name}</b><button onClick={()=>{reset('jobs');setForm(f=>({...f,name:r.name,start:r.start,end:r.end,evidence_reference:'',dust_confirmed:false,truck_access_confirmed:false}));setTab('records');}}>Add inspection</button></article>)}{!pilot.survey_roads.length&&<p>No suggested stretches here. Add a road in Roads, trucks &amp; water.</p>}</>:<p>{pilotError?'Roads could not be loaded. Open Roads, trucks & water to add a stretch.':'Loading roads...'}</p>}</section>}
      {tab==='plan'&&<>
        <section className="ops-card"><h2>Plan the next shift</h2><p>Choose a shift. Add inspected roads, available trucks and a permitted water supply to create a schedule.</p>
          <div className="ops-fields"><label>Start (IST)<input type="datetime-local" value={window[0]} onChange={e=>setWindow([e.target.value,window[1]])}/></label><label>Finish (IST)<input type="datetime-local" value={window[1]} onChange={e=>setWindow([window[0],e.target.value])}/></label></div>
          <p>{rows.jobs.filter(r=>r.ward===ward&&r.active).length} active road jobs · {rows.vehicles.filter(r=>r.ward===ward&&r.active).length} ward vehicles · {rows.water.filter(r=>r.active).length} recorded water sources</p>
          {setup.length>0&&<div className="ops-setup">{readiness.map(step=><article key={step.kind} className={step.ready?'ops-setup-step is-ready':'ops-setup-step'}><h3>{step.ready?'Ready: ':'Needed: '}{step.label}</h3>{!step.ready&&<><p>{step.help}</p><button onClick={()=>{reset(step.kind);setTab('records');}}>{step.action}</button></>}</article>)}</div>}
          <button className="ops-primary" disabled={busy||!catalog||setup.length>0||!shiftValid} onClick={()=>run(async()=>{const p=await api('/plans','POST',{ward,window_start:new Date(window[0]).toISOString(),window_end:new Date(window[1]).toISOString()});setPlan(p);setChecks({});await reload();})}>{busy?'Creating your plan...':'Create shift plan'}</button>
          {!shiftValid&&<p className="ops-warning">Choose a future start time and a shift of up to 24 hours.</p>}
        </section>
        {plan&&<>
          {['approved','completed'].includes(plan.status)&&<ShiftMonitor key={plan.id} plan={plan} api={api} format={format} onPreview={setRoutePreview} onPlan={p=>{setPlan(p);reload().catch(e=>setError(e.message));}}/>}
          <section className="ops-card"><h2>{plan.ward} · {plan.status}</h2><button onClick={()=>exportSheet(plan)}>Download work sheet</button><div className="ops-stats"><strong>{plan.summary.assigned_jobs}<small>jobs assigned</small></strong><strong>{plan.summary.planned_water_l.toLocaleString('en-IN')} L<small>planned water</small></strong><strong>{plan.summary.planned_distance_km} km<small>planned driving + service</small></strong></div>
            {!!plan.trips.length&&<div style={{height:160}}><ResponsiveContainer width="100%" height="100%"><BarChart data={plan.trips.map(t=>({name:t.job_name,planned:t.water_l,actual:completions[t.job_id]?.actual_water_l}))}><XAxis dataKey="name" hide/><YAxis/><Tooltip/><Bar dataKey="planned" name="Planned litres" fill="#22765a"/><Bar dataKey="actual" name="Recorded litres" fill="#e3aa3c"/></BarChart></ResponsiveContainer></div>}
            {plan.trips.map(t=><article className="ops-trip" key={t.job_id}><h3>{t.job_name}</h3><p>{t.reason}</p><p><b>{t.vehicle_name}</b> · refill at <b>{t.source_name}</b> · {t.water_l} L</p><p>{format(t.depart_utc)} depart → {format(t.service_start_utc)} treat → {format(t.return_utc)} return</p>
              <p>{t.total_distance_km} km total · {t.service_km} km to clean</p>
              {(t.model_and_weather_evidence?.weather_status==='unavailable'||!t.model_and_weather_evidence?.weather?.length)&&<p className="ops-warning">Check local weather before sending this truck.</p>}
              {completions[t.job_id]?<p>Completion recorded: {completions[t.job_id].actual_water_l} L · {completions[t.job_id].distance_km} km.</p>:plan.status==='approved'&&<button onClick={()=>setCompletion({job_id:t.job_id,actual_start:localTime(new Date()),actual_end:localTime(new Date()),officer})}>Record completed work</button>}
            </article>)}
            {plan.unserved.map(j=><p className="ops-warning" key={j.job_id}><b>{j.name}:</b> {j.reason}</p>)}
          </section>
          {plan.status==='draft'&&plan.trips.length>0&&<section className="ops-card"><h2>Officer approval</h2><label>Officer / reference<input value={officer} onChange={e=>setOfficer(e.target.value)}/></label>{[['route_and_access_checked','I checked tanker access and the road route.'],['weather_checked','I checked current weather and missing forecast hours.'],['water_and_fleet_confirmed','I confirmed water suitability, quantity and vehicle availability.']].map(([k,label])=><label className="ops-check" key={k}><input type="checkbox" checked={!!checks[k]} onChange={e=>setChecks({...checks,[k]:e.target.checked})}/>{label}</label>)}<button disabled={busy||officer.length<2||Object.values(checks).filter(Boolean).length!==3} onClick={()=>run(async()=>{setPlan(await api(`/plans/${plan.id}/approve`,'POST',{officer,...checks}));await reload();})}>Approve this work sheet</button><p>Approval saves the work sheet. Share it with the assigned team.</p></section>}
          {completion.job_id&&<form className="ops-card" onSubmit={e=>{e.preventDefault();if(completionProblem(completion,Date.now()))return;run(async()=>{setPlan(await api(`/plans/${plan.id}/complete`,'POST',{...completion,actual_start:new Date(completion.actual_start).toISOString(),actual_end:new Date(completion.actual_end).toISOString()}));setCompletion({});await reload();});}}><h2>Completed work receipt</h2><p>Use the crew log or meter readings. Record treatment start and finish, full depot-to-depot distance, and water actually applied. Planned quantities are not measurements.</p>{[['actual_start','Treatment start (IST)','datetime-local'],['actual_end','Treatment finish (IST)','datetime-local'],['actual_water_l','Actual litres','number'],['distance_km','Full depot-to-depot distance (km)','number'],['evidence_reference','GPS log / work record reference','text'],['officer','Officer','text']].map(([k,label,type])=><label key={k}>{label}<input required type={type} min={type==='number'?0:undefined} max={k==='actual_water_l'?30000:k==='distance_km'?500:undefined} step={type==='number'?'any':undefined} value={completion[k]??''} onChange={e=>setCompletion({...completion,[k]:type==='number'&&e.target.value!==''?Number(e.target.value):e.target.value})}/></label>)}{receiptProblem&&<p className="ops-warning" role="status">{receiptProblem}</p>}<button disabled={busy||!!receiptProblem}>Save completion</button><button type="button" onClick={()=>setCompletion({})}>Cancel</button></form>}
          {['draft','approved'].includes(plan.status)&&!Object.keys(completions).length&&<section className="ops-card"><h2>Cancel before work starts</h2><label>Officer<input value={officer} onChange={e=>setOfficer(e.target.value)}/></label><label>Reason<input value={cancelReason} onChange={e=>setCancelReason(e.target.value)}/></label><button disabled={busy||officer.length<2||cancelReason.length<5} onClick={()=>run(async()=>{setPlan(await api(`/plans/${plan.id}/cancel`,'POST',{officer,reason:cancelReason}));setCancelReason('');await reload();})}>Cancel and release reservations</button></section>}
          {['approved','completed'].includes(plan.status)&&<details className="ops-card"><summary>Completed work &amp; field readings</summary><TrialReview key={plan.id} plan={plan}/></details>}
        </>}
      </>}
      {tab==='records'&&<>
        <section className="ops-card"><h2>Operating records</h2><p>Keep road inspections, truck shifts and water availability up to date.</p><div className="ops-tabs">{[['jobs','Road job'],['vehicles','Vehicle'],['water','Water source']].map(([k,label])=><button key={k} aria-pressed={kind===k} onClick={()=>reset(k)}>{label}</button>)}</div>
          {kind==='jobs'&&!editing&&<label>Start from a saved public road (optional)<select defaultValue="" onChange={e=>{const road=roadOptions.find(r=>r.key===e.target.value);if(road)setForm(f=>({...f,name:road.name,start:road.start,end:road.end,evidence_reference:'',dust_confirmed:false,truck_access_confirmed:false}));}}><option value="">Choose a road or enter a stretch below</option>{roadOptions.map(r=><option key={r.key} value={r.key}>{r.name}</option>)}</select><small>Confirm the stretch and add an inspection reference.</small></label>}
          <form onSubmit={save}><div className="ops-fields"><label>Name<input required value={form.name||''} onChange={e=>change('name',e.target.value)}/></label><label>Inspection or operator reference<input required value={form.evidence_reference||''} onChange={e=>change('evidence_reference',e.target.value)}/></label><label>Verified at<input required type="datetime-local" value={form.verified_at||''} onChange={e=>change('verified_at',e.target.value)}/></label>
          {['window_start','window_end'].map(k=><label key={k}>{k==='window_start'?'Available from':'Available until'}<input required type="datetime-local" value={form[k]||''} onChange={e=>change(k,e.target.value)}/></label>)}
          {fields[kind].map(([k,label])=><label key={k}>{label}<input required type="number" min={k==='priority'?1:0.01} max={k==='priority'?5:undefined} step={k==='priority'?1:'any'} value={form[k]??''} onChange={e=>change(k,Number(e.target.value))}/></label>)}</div>
          {locations[kind].map(k=><fieldset key={k}><legend>{{location:'Filling point',start:'Road start',end:'Road finish',depot:'Truck depot'}[k]}</legend><button type="button" onClick={()=>setPicking(k)}>{picking===k?'Click map…':'Pick on map'}</button><div className="ops-fields">{['latitude','longitude'].map(axis=><label key={axis}>{axis}<input type="number" step="any" required value={form[k]?.[axis]??''} onChange={e=>change(k,{...form[k],[axis]:Number(e.target.value)})}/></label>)}</div></fieldset>)}
          {kind==='jobs'&&<><label>Completed sweeping at<input type="datetime-local" value={form.swept_at||''} onChange={e=>change('swept_at',e.target.value)}/></label><p>Application rate and speed must come from equipment specifications or a supervised trial.</p></>}
          {kind==='water'&&<label>Non-potable source type<select value={form.water_type||'treated'} onChange={e=>change('water_type',e.target.value)}><option value="treated">Treated water</option><option value="permitted_nonpotable">Other permitted non-potable source</option></select></label>}
          {[['active','Active record'],...(kind==='jobs'?[['dust_confirmed','Dust confirmed by inspection'],['truck_access_confirmed','Tanker access checked'],['sensitive_receptor','Sensitive receptor nearby (verified)']]:kind==='vehicles'?[['available','Vehicle available']]:[['suitable_for_road_washing','Water suitability and permission verified']])].map(([k,label])=><label key={k} className="ops-check"><input type="checkbox" checked={!!form[k]} onChange={e=>change(k,e.target.checked)}/>{label}</label>)}
          <button disabled={busy}>{editing?'Save changes':'Add record'}</button>{editing&&<button type="button" onClick={()=>reset()}>Cancel edit</button>}</form>
        </section>
        {Object.entries(rows).filter(([type])=>type===kind).map(([type,records])=><section className="ops-card" key={type}><h2>{{water:'Water supplies',jobs:'Road jobs',vehicles:'Trucks'}[type]}</h2>{records.filter(r=>type==='water'||r.ward===ward).map(r=><div className="ops-record" key={r.id}><span>{r.name} · {r.ward} · {r.active?'active':'inactive'}</span><button onClick={()=>{setWard(r.ward);edit(r,type);}}>Edit</button></div>)}{!records.some(r=>type==='water'||r.ward===ward)&&<p>No records for this ward yet.</p>}</section>)}
      </>}
      {tab==='history'&&<section className="ops-card"><h2>Saved plans</h2>{!catalog?.plans.some(p=>p.ward===ward)&&<p>No plans saved for this ward yet. Create one from Daily plan.</p>}{catalog?.plans.filter(p=>p.ward===ward).map(p=><div className="ops-record" key={p.id}><span>{format(p.window_start_utc+'Z')} · {p.status} · {p.summary.assigned_jobs} jobs</span><button onClick={()=>run(async()=>{setPlan(await api(`/plans/${p.id}`));setTab('plan');setCompletion({});setChecks({});})}>Open</button></div>)}</section>}
    </section><aside className="ops-route">{routePreview&&<p className="ops-warning">Replacement draft preview - not dispatched</p>}<RouteMap plan={routePreview||plan} picking={picking} onPick={p=>{change(picking,p);setPicking(null);}}/></aside></div>
  </main>;
}
