// Describe existing values; no AQI calculation or unit conversion happens here.
import {ist} from './coreApi.js';

export const unitText = unit => ({'ug/m3':'µg/m³','mg/m3':'mg/m³'}[unit] ?? unit ?? 'Unit not supplied');
const sourceLabels={cpcb_export:'CPCB downloaded concentration',cpcb_export_display_only:'CPCB downloaded concentration',openaq_native_hourly:'OpenAQ native hourly concentration',openaq_reconstructed:'OpenAQ reconstructed hourly concentration',openaq_provider_latest:'OpenAQ provider snapshot'};
export const sourceName=source=>sourceLabels[source]??source??'Source attribution not supplied';

export function matchedInput(reading, known) {
  return reading&&known&&Number.isFinite(reading.value)&&reading.value===known.value&&reading.unit===known.unit&&reading.observed_at_utc&&reading.observed_at_utc===known.observed_at_utc?{...known,...reading}:reading;
}

export function samplingLabel(reading) {
  const c=reading?.sampling_completeness;
  if (Number.isFinite(c?.valid_samples)&&Number.isFinite(c?.expected_samples)) return `${c.valid_samples}/${c.expected_samples} 15-minute intervals present. ${c.basis??''}`;
  if (Number.isFinite(c?.percent)) return `${c.percent}% · ${c.basis??'Provider-reported sampling coverage'}`;
  return c?.basis?.replace(/^Sampling completeness /,'')??'Not supplied; completeness is not assumed.';
}

export function readingDetails(reading, now) {
  const estimated=reading?.measurement_kind==='estimated'||reading?.status==='estimated';
  const timestamp=estimated?reading?.valid_at_utc:reading?.observed_at_utc;
  const observed=Date.parse(timestamp);
  const age=Number.isFinite(observed)?(now-observed)/3600000:null;
  const historical=reading?.status==='historical'||reading?.status==='last_available'||(age!=null&&age>3);
  return {
    kind:estimated?'Estimated':historical?'Recorded measurement':'Measured',
    freshness:age==null?'Observation time not supplied':age<0?'Future timestamp · verify source':`${age<1?'under 1':age.toFixed(1)} h old`,
    source:reading?.source_label??sourceLabels[reading?.source]??'Source attribution not supplied',
    period:reading?.averaging_period??(reading?.source==='openaq_provider_latest'?'Provider snapshot; averaging period unverified':'Averaging period not supplied'),
    observed:Number.isFinite(observed)?`${ist(timestamp)} IST`:'Time not supplied',
    timeLabel:estimated?'Estimate valid at':'Observation',
    sampling:samplingLabel(reading),
  };
}

export function pointReadings(analysis) {
  return Object.fromEntries(Object.entries(analysis?.current_pollutants??{}).map(([p,r])=>[p,{...r,
    measurement_kind:'estimated',valid_at_utc:analysis.feature_origin_utc,
    source_label:`Shwas spatial model: ${r.model??'model not supplied'}`,
    averaging_period:'Spatial estimate at the calculation origin; no sensor measurement at this location',
    sampling_completeness:{status:'unknown',basis:'Not applicable to a local measurement. Supporting-station sampling coverage is not inferred.'},
    support:analysis.evidence?.[p],
  }]));
}

export function aqiComponents(aqi) {
  const issue=Date.parse(aqi?.issue_time_utc);
  if (!Number.isFinite(issue)) return [];
  const rows=(aqi.pollutants??[]).filter(p=>p.status==='available'&&Number.isFinite(p.display_index)&&Number.isFinite(p.concentration)&&Date.parse(p.issue_time_utc)===issue);
  const matches=Number.isFinite(aqi.aqi)&&rows.length>0&&Math.max(...rows.map(p=>p.display_index))===aqi.aqi;
  return rows.map(p=>({...p,setsAqi:matches&&(aqi.dominant_pollutants??[]).includes(p.parameter)&&p.display_index===aqi.aqi}));
}

export function citySummary(stations,exposure,offline=false) {
  const valid=s=>s.display_aqi?.kind!=='reference'&&Number.isFinite(s.aqi)&&s.aqi>=0;
  const current=offline?[]:stations.filter(s=>s.is_current_aqi!==false&&valid(s));
  const wards=offline?[]:(exposure?.wards??[]).filter(w=>w.basis!=='historical_station_reference'&&Number.isFinite(w.aqi)&&w.population>0);
  const total=(exposure?.wards??[]).reduce((n,w)=>n+(w.population>0?w.population:0),0);
  const population=wards.reduce((n,w)=>n+w.population,0);
  const weighted=population>0;
  const records=current.length?current:stations.filter(valid);
  const value=weighted?Math.round(wards.reduce((n,w)=>n+w.aqi*w.population,0)/population):records.length?Math.round(records.reduce((n,s)=>n+s.aqi,0)/records.length):null;
  const historical=!weighted&&!current.length;
  const basis=weighted?'Population-weighted ward summary':historical?'Mean of latest station records':'Mean of reporting station AQIs';
  const times=(weighted?wards.map(w=>w.recorded_at_utc??exposure.feature_origin_utc):records.map(s=>s.display_aqi?.as_of_utc??s.updated_at)).filter(t=>Number.isFinite(Date.parse(t))).sort((a,b)=>Date.parse(a)-Date.parse(b));
  const counts={measured:0,estimated:0,reference:0};
  wards.forEach(w=>{counts[w.basis==='reporting_station_average'?'measured':w.basis==='representative_point_estimate'?'estimated':'reference']++;});
  return {value,historical,basis,kind:historical?'Aggregate of dated records':weighted&&counts.estimated?'Aggregate including estimates':'Calculated aggregate',
    coverage:weighted?`${wards.length}/${exposure.wards.length} wards · ${total>0?(100*population/total).toFixed(1):'Unknown'}% of census population covered`:`${records.length}/${stations.length} stations with ${historical?'dated records':'current AQI'}`,
    method:weighted?`${counts.measured} ward station averages, ${counts.estimated} modelled ward estimates, ${counts.reference} nearby-station references. Weighted by BMC Census 2011 population.`:'Arithmetic mean of available station AQIs; missing stations are excluded.',
    earliest:times[0],latest:times.at(-1),
    note:'Shwas summary, not an official Mumbai city AQI or a measurement at every location. Records may have different observation times.'};
}
