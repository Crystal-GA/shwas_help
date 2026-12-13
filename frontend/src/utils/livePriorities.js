/** Compare source observations, not repeated browser refreshes. No causal claims. */
export function trackReadingChanges(previous, stations) {
  const next=new Map();
  for(const station of stations||[]) {
    const record=station.aqi_record||{};
    const time=Date.parse(record.issue_time_utc||station.updated_at);
    const value=station.aqi;
    const basis=JSON.stringify([record.status,record.basis,record.method,record.source]);
    if(!Number.isFinite(time)||!Number.isFinite(value)||value<0||record.status==='last_available') continue;
    const old=previous.get(station.id);
    let change=null;
    if(old&&old.basis===basis) {
      if(time>old.time) change={delta:value-old.value,from:old.time,to:time,hours:(time-old.time)/3600000};
      else if(time===old.time) change=old.change?{...old.change,delta:value-old.value+old.change.delta}:null;
      else {next.set(station.id,old);continue;}
    }
    next.set(station.id,{time,value,basis,change});
  }
  return next;
}

export function livePriorities(stations, observations, now=Date.now()) {
  const fresh=(stations||[]).filter(s=>{
    const record=s.aqi_record||{};
    const time=Date.parse(record.issue_time_utc||s.updated_at);
    return Number.isFinite(s.aqi)&&s.aqi>=0&&record.status!=='last_available'
      &&Number.isFinite(time)&&time<=now&&now-time<=3*3600000;
  });
  const highest=[...fresh].sort((a,b)=>b.aqi-a.aqi||String(a.id).localeCompare(String(b.id))).slice(0,2);
  const rising=fresh.map(s=>({station:s,change:observations.get(s.id)?.change}))
    .filter(r=>r.change&&r.change.delta>0&&r.change.hours<=3&&r.change.to===Date.parse(r.station.aqi_record?.issue_time_utc||r.station.updated_at))
    .sort((a,b)=>b.change.delta-a.change.delta).slice(0,2);
  return {reporting:fresh.length,total:(stations||[]).length,highest,rising};
}
