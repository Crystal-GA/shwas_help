import React, {useEffect, useRef, useState} from 'react';

/** Operator-entered shift activity; never inferred GPS or automatic dispatch. */
export default function ShiftMonitor({plan, api, format, onPlan, onPreview}) {
  const [shift,setShift]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const [officer,setOfficer]=useState(''),[reference,setReference]=useState(''),[cause,setCause]=useState('road');
  const [proposal,setProposal]=useState(null),[checks,setChecks]=useState({});
  const seenRevision=useRef(null), notify=useRef(onPlan);
  useEffect(()=>{notify.current=onPlan;},[onPlan]);
  const root=`/plans/${plan.id}/shift`;
  useEffect(()=>{
    let alive=true;
    async function refresh(){try{const data=await api(root);if(alive){const changed=seenRevision.current!==null&&seenRevision.current!==data.revision;seenRevision.current=data.revision;setShift(data);setError('');if(changed){const updated=await api(`/plans/${plan.id}`);if(alive)notify.current(updated);}}}catch(e){if(alive)setError(e.message);}}
    refresh();const timer=setInterval(refresh,30000);
    return()=>{alive=false;clearInterval(timer);};
  },[root,api,plan]);
  async function run(work){setBusy(true);setError('');try{await work();}catch(e){setError(e.message);}finally{setBusy(false);}}
  const identified=officer.trim().length>=2&&reference.trim().length>=5;
  async function event(job,action){await run(async()=>{
    setShift(await api(`${root}/events`,'POST',{revision:shift.revision,job_id:job.job_id,action,cause,officer,reference}));
    setProposal(null);onPlan(await api(`/plans/${plan.id}`));
  });}
  const currentProposal=proposal&&shift?.revision===proposal.revision?proposal:null;
  useEffect(()=>{onPreview(currentProposal?.candidate||null);return()=>onPreview(null);},[currentProposal,onPreview]);
  return <section className="ops-card"><h2>Live shift</h2><p>Reported by the operator. Updates refresh every 30 seconds.</p>
    {error&&<p role="alert" className="ops-warning">{error}</p>}
    {!shift?<p>Loading shift activity...</p>:<>
      <div className="ops-fields"><label>Responsible officer<input value={officer} onChange={e=>setOfficer(e.target.value)}/></label><label>Activity / disruption record<input value={reference} onChange={e=>setReference(e.target.value)}/></label></div>
      <label>Disruption affects<select value={cause} onChange={e=>setCause(e.target.value)}><option value="road">Road access</option><option value="vehicle">Truck availability / breakdown</option><option value="water">Filling-point availability</option></select></label>
      <p>Enter an officer and record reference before reporting activity. Mark departure when the truck leaves; confirm depot return after the completion receipt.</p>
      {shift.jobs.map(job=><article className="ops-trip" key={job.job_id}><h3>{job.name} <span className={`ops-job-status status-${job.status}`}>{job.status}</span></h3>
        {job.incident&&<p>{job.incident.reference}</p>}
        {job.needs_departure_confirmation&&<p className="ops-warning">Departure time has passed. This trip stays protected until its activity is reconciled.</p>}
        {!job.assigned&&<p>Not on the active schedule. Clear any disruption, then replan before dispatch.</p>}
        <div className="ops-shift-actions">
          {plan.status==='approved'&&job.needs_departure_confirmation&&<button disabled={busy||!identified} onClick={()=>event(job,'not_departed')}>Confirm not departed: still at depot</button>}
          {plan.status==='approved'&&job.status==='planned'&&job.assigned&&<button disabled={busy||!identified} onClick={()=>event(job,'underway')}>Record departure</button>}
          {plan.status==='approved'&&job.status!=='completed'&&<button disabled={busy||!identified} onClick={()=>event(job,'blocked')}>Report disruption</button>}
          {plan.status==='approved'&&job.incident&&<button disabled={busy||!identified} onClick={()=>event(job,'cleared')}>Record disruption resolved</button>}
          {job.status==='completed'&&!job.returned&&<button disabled={busy||!identified} onClick={()=>event(job,'returned')}>Confirm returned to depot</button>}
          {job.returned&&<span>Depot return recorded</span>}
        </div>
      </article>)}
      {plan.status==='approved'&&<><button disabled={busy} onClick={()=>run(async()=>{setShift(await api(`${root}/weather`,'POST'));setProposal(null);})}>{busy?'Updating...':'Refresh weather checks'}</button>
        {shift.weather?<><p>Weather checked {format(shift.weather.checked_at_utc)}. Refresh before dispatch.</p>{shift.weather.jobs.map(j=><p key={j.job_id} className={j.status==='checked'?'':'ops-warning'}><b>{j.name}:</b> {j.reason}</p>)}</>:<p>No refreshed shift weather check yet. Check weather before dispatch.</p>}
        <h3>Replan unfinished work</h3><p>Started trips and possible departures stay fixed. Used trucks need a confirmed depot return. Water already committed is not made available again.</p>
        <button disabled={busy||!identified} onClick={()=>run(async()=>{const p=await api(`${root}/replan`,'POST',{revision:shift.revision,officer,reason:reference});setProposal(p);setChecks({});setShift(await api(root));})}>Prepare replacement draft</button>
      </>}
      {proposal&&!currentProposal&&<p className="ops-warning">The shift changed. Prepare a new replacement draft before approving.</p>}
      {currentProposal&&<div className="ops-replacement"><h3>Replacement draft - not dispatched</h3><p>{currentProposal.pinned.length} trips protected; {currentProposal.candidate.trips.length} replacement trips.</p>
        {currentProposal.candidate.trips.map(t=><p key={t.job_id}><b>{t.job_name}</b>: {t.vehicle_name}, {t.water_l} L, depart {format(t.depart_utc)}, return {format(t.return_utc)}.</p>)}
        {currentProposal.candidate.unserved.map(j=><p className="ops-warning" key={j.job_id}>{j.name}: {j.reason}</p>)}
        <p>The map previews the replacement draft. The existing schedule remains active until approval. Check the route, then share an approved replacement with the crew.</p>
        {[['route_and_access_checked','I checked replacement routes and tanker access.'],['weather_checked','I checked current weather and missing forecast hours.'],['water_and_fleet_confirmed','I confirmed remaining water, depot returns and truck availability.']].map(([key,label])=><label className="ops-check" key={key}><input type="checkbox" checked={!!checks[key]} onChange={e=>setChecks({...checks,[key]:e.target.checked})}/>{label}</label>)}
        <button disabled={busy||!identified||!currentProposal.candidate.trips.length||Object.values(checks).filter(Boolean).length!==3} onClick={()=>run(async()=>{const p=await api(`${root}/replan/approve`,'POST',{proposal_id:currentProposal.proposal_id,revision:shift.revision,officer,...checks});setProposal(null);onPlan(p);setShift(await api(root));})}>Approve remaining schedule</button>
        <button onClick={()=>setProposal(null)}>Discard draft</button>
      </div>}
    </>}
  </section>;
}
