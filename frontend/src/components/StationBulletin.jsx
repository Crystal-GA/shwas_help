import React, {useState, useEffect} from 'react';
import {ResponsiveContainer, LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip} from 'recharts';
import {aqiDisplay, recordedSeries} from '../utils/availability';
import {ist, POLLUTANTS, number} from '../utils/coreApi';
import {getCategory} from '../utils/aqi';
import './StationBulletin.css';
import {readingDetails,unitText} from '../utils/readingTrust';

const unit = value => ({'ug/m3':'µg/m³','mg/m3':'mg/m³'}[value] ?? value ?? '');
const time = value => new Date(value).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'});

export function StationBulletin({station, referenceAqi}) {
  const record=aqiDisplay(station);
  return <section className={`station-bulletin station-bulletin--${record.kind}`} aria-label="Reading status and source">
    <div className="bulletin-kicker">SHWAS · STATION DATA BULLETIN</div>
    {station.id!=null&&<p className="bulletin-source">Station: {station.full_name??station.name}</p>}
    <div className="bulletin-status"><strong>{record.kind==='reference'?record.label:record.kind==='unavailable'?record.label:'Recorded station AQI'}</strong></div>
    {record.as_of_utc && <p className="bulletin-date">Record dated <b>{ist(record.as_of_utc)} IST</b></p>}
    {record.kind==='reference'&&<p>{record.description}</p>}
    <div className="bulletin-source">Source: {record.source_label}</div>
    {station.aqi_record?.valid_pollutants!=null&&<p className="bulletin-help">Calculated AQI coverage: {station.aqi_record.valid_pollutants}/7 implemented pollutant windows qualified. At least 3, including particulate matter, are required. AQI is derived from rolling concentrations, not directly measured by a sensor.</p>}
    {record.kind==='unavailable' && Number.isFinite(referenceAqi) && <div className="bulletin-reference"><strong>City overview reference: AQI {referenceAqi}</strong><p>{getCategory(referenceAqi).label} band across the available city overview. This is context only; it is not a measurement for {station.name}.</p></div>}
  </section>;
}

export function StationReadings({station}) {
  const [now,setNow]=useState(Date.now);
  useEffect(()=>{const timer=setInterval(()=>setNow(Date.now()),60000);return()=>clearInterval(timer);},[]);
  const readings=station.reference_pollutants ?? station.display_pollutants ?? station.current_pollutants ?? {};
  return <section className="station-bulletin" aria-label="Latest available pollutant records">
    <h3>{station.reference_pollutants?'Area reference pollutant records':station.estimated?'Estimated pollutant concentrations':'Latest available pollutant records'}</h3>
    {station.reference_pollutants&&<p className="bulletin-source">Reference station: {station.display_aqi?.source_label}</p>}
    <p className="bulletin-help">{station.estimated?'Model estimates at the displayed valid time. Support describes nearby donor stations; no sensor measurement is made at this point.':'Latest individual concentrations, separate from the rolling averages used for AQI. Each value retains its source time and unit.'}</p>
    <table className="bulletin-readings"><thead><tr><th>Pollutant</th><th>Reading and record date</th></tr></thead><tbody>
      {Object.entries(POLLUTANTS).map(([p,label])=>{
        const reading=readings[p];const available=Number.isFinite(reading?.value);
        const detail=readingDetails(reading,now);
        const window=station.aqi_record?.pollutants?.find(w=>w.parameter===p);
        return <tr key={p}><th scope="row">{label}</th><td>{available?<>
          <strong>{number(reading.value)} <small>{unitText(reading.unit)}</small></strong>
          <div className={`reading-kind reading-kind--${reading.status}`}><b>{detail.kind}</b></div>
          <time>{detail.timeLabel}: {detail.observed}</time>
          <div className="reading-source">Source: {detail.source}</div>
          <div className="reading-source">Period: {detail.period}</div>
          <div className="reading-completeness">Sampling completeness: {detail.sampling}</div>
          {window&&<div className="reading-source">Separate AQI window: {window.valid_hours}/{window.window_hours} eligible hours; requires {window.minimum_valid_hours}. Issue: {ist(window.issue_time_utc)} IST. {window.status==='available'?'Qualified for this AQI.':'Not qualified for this AQI.'}</div>}
          {reading.interval_start_utc&&reading.interval_end_utc&&<div className="reading-source">Interval: {ist(reading.interval_start_utc)} – {ist(reading.interval_end_utc)} IST</div>}
          {reading.retrieved_at_utc&&<div className="reading-source">Retrieved: {ist(reading.retrieved_at_utc)} IST (not observation time)</div>}
          {reading.unit_status&&<div className="reading-source">{reading.unit_status}</div>}
          {reading.support&&<div className="reading-source">Support: {reading.support.station_ids?.length??0} stations · nearest {number(reading.support.nearest_km)} km.</div>}
          {!!reading.quality_flags?.length&&<details className="reading-quality"><summary>Source quality notes</summary>{reading.quality_flags.map(f=><div key={f}>{f.replaceAll('_',' ')}</div>)}</details>}
        </>:<span className="reading-pending">Record not supplied<br/><small>Awaiting a verified station record</small></span>}</td></tr>;
      })}
    </tbody></table>
    <p className="bulletin-help">As-reported provider values can have unverified averaging completeness or gas-unit conversions. They are shown for reference and do not replace qualified AQI inputs.</p>
  </section>;
}

export function RecordedHistory({history, notice, initialParameter='aqi'}) {
  const [parameter,setParameter]=useState(initialParameter);
  const rows=recordedSeries(history,parameter);
  const actual=rows.filter(r=>Number.isFinite(r.value));
  const last=actual.at(-1);
  return <section className="station-bulletin recorded-history" aria-label="Recorded station history">
    <div className="bulletin-kicker">RECORDED DATA · ORIGINAL DATES</div>
    <h3>Recorded {parameter==='aqi'?'AQI':POLLUTANTS[parameter]} history</h3>
    {notice && <p className="bulletin-notice">{notice}</p>}
    <label className="history-choice">View recorded series<select value={parameter} onChange={e=>setParameter(e.target.value)}><option value="aqi">AQI</option>{Object.entries(POLLUTANTS).map(([p,label])=><option key={p} value={p}>{label}</option>)}</select></label>
    {actual.length ? <>
      <p className="bulletin-date">Latest recorded value: <strong>{number(last.value)} {parameter==='aqi'?'AQI':unit(last.unit)}</strong><br/>{time(last.timestamp)} IST · {last.source}</p>
      <div role="img" aria-label={`${actual.length} dated ${parameter} observations`}>
        <ResponsiveContainer width="100%" height={185}><LineChart data={rows} margin={{left:-22,right:12,top:10,bottom:4}}>
          <CartesianGrid strokeDasharray="3 3" stroke="#dce7df"/>
          <XAxis dataKey="timestamp" type="number" domain={['dataMin','dataMax']} tickFormatter={v=>time(v)} tick={{fontSize:9}} tickCount={3}/>
          <YAxis tick={{fontSize:10}} domain={[0,'auto']}/>
          <Tooltip labelFormatter={v=>`${time(v)} IST`} formatter={v=>[number(v),parameter==='aqi'?'Recorded AQI':`${POLLUTANTS[parameter]} (${unit(last.unit)})`]}/>
          <Line type="linear" dataKey="value" stroke="#9a7021" strokeWidth={2} dot={actual.length<8} connectNulls={false} isAnimationActive={false}/>
        </LineChart></ResponsiveContainer>
      </div>
      <p className="bulletin-help">{actual.length} recorded observations at the dates shown. Gaps are retained.</p>
    </>:<div className="bulletin-notice">{history?'This series was not reported in the station records. Choose another series above; the latest available readings and source details are listed below.':'Loading the station’s recorded history. The dated bulletin and retained readings remain available below.'}</div>}
  </section>;
}
