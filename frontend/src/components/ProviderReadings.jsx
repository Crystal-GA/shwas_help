import React, {useState,useEffect} from 'react';
import { ist, number } from '../utils/coreApi';
import {readingDetails,unitText} from '../utils/readingTrust';

const labels={pm25:'PM2.5',pm10:'PM10 / RSPM',no:'NO',no2:'NO₂',nox:'NOx',so2:'SO₂',co:'CO',o3:'O₃',nh3:'NH₃',temperature:'Temperature',relativehumidity:'Humidity',wind_speed:'Wind speed',wind_direction:'Wind direction'};

export default function ProviderReadings({ station }) {
  const [now,setNow]=useState(Date.now);
  useEffect(()=>{const timer=setInterval(()=>setNow(Date.now()),60000);return()=>clearInterval(timer);},[]);
  const readings=station?.provider_readings;
  if(!readings || !Object.keys(readings).length)return <section className="prediction-analysis"><h3>Source connection</h3><p className="pa-note">A verified live feed has not yet been linked to this station. Downloaded records remain separate; another station's readings are not substituted here.</p></section>;
  return <section className="prediction-analysis" aria-label="Latest provider readings">
    <h3>Provider-reported measurements</h3>
    <p className="pa-note">OpenAQ snapshots retain native units. Sampling completeness and averaging periods are unverified; these snapshots do not replace qualified AQI inputs.</p>
    <table style={{width:'100%',fontSize:12,borderSpacing:'0 8px'}}><thead><tr><th style={{textAlign:'left'}}>Parameter</th><th style={{textAlign:'right'}}>Reading</th></tr></thead>
      <tbody>{Object.entries(readings).filter(([p])=>labels[p]).map(([p,r])=><tr key={p}>
        <td>{labels[p]}<div className="pa-note">Observation: {ist(r.observed_at_utc)} IST</div><div className="pa-note">Source: {readingDetails(r,now).source}</div><div className="pa-note">Sampling completeness: {readingDetails(r,now).sampling}</div></td>
        <td style={{textAlign:'right'}}>{number(r.value)} {unitText(r.unit)}<div className="pa-note">{readingDetails(r,now).kind}</div></td>
      </tr>)}</tbody></table>
  </section>;
}
