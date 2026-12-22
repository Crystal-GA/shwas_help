import {coreApi} from './coreApi.js';
import {getCategory} from './aqi.js';
import {loadWardData} from '../data/wardData.js';
import {ptInFeature} from './geo.js';
import {aqiDisplay} from './availability.js';

let catalog=null;
async function displayData(path,file,signal){
 try{const live=await coreApi(path,signal?AbortSignal.any([signal,AbortSignal.timeout(20000)]):AbortSignal.timeout(20000));live.__source='live';return live;}
 catch(error){
  if(signal?.aborted)throw error;
  const response=await fetch(`/data/${file}`,{signal});
  if(!response.ok)throw error;
  const snapshot=await response.json();snapshot.__source='snapshot';return snapshot;
 }
}
function datedCatalog(data){
 for(const station of data.stations??[]){
  for(const record of [station.display_aqi,station.display_reference]){
   if(!record?.as_of_utc)continue;
   record.age_hours=(Date.now()-Date.parse(record.as_of_utc))/3600000;
   if(record.age_hours>3&&record.kind==='current'){record.kind='historical';record.current_available=false;if(station.aqi)station.aqi.status='last_available';}
  }
  for(const group of [station.current_pollutants,station.display_pollutants,station.reference_pollutants])
   for(const reading of Object.values(group??{}))if(reading?.observed_at_utc)reading.age_hours=(Date.now()-Date.parse(reading.observed_at_utc))/3600000;
 }
 return data;
}
const points=new Map();
function pointData(lat,lon,includeForecast=true){
 const key=`${lat.toFixed(5)},${lon.toFixed(5)}:${includeForecast}`;const cached=points.get(key);
 if(cached && Date.now()-cached.time<60000)return cached.promise;
 const promise=coreApi(`/point?latitude=${lat}&longitude=${lon}&include_forecast=${includeForecast}`).then(async data=>{
  if(includeForecast && data.display_reference?.reference_station?.id){
   try{data.history=await stationHistory(data.display_reference.reference_station.id);}catch{ /* Dated reference remains available. */ }
  }
  return data;
 });
 if(points.size>=24)points.delete(points.keys().next().value);
 points.set(key,{time:Date.now(),promise});promise.catch(()=>{if(points.get(key)?.promise===promise)points.delete(key);});return promise;
}
function chart(rows){return (rows||[]).map(r=>({timestamp:r.target_time_utc,aqi:r.aqi?.aqi??null,aqi_lower:r.aqi_range?.lower??null,aqi_upper:r.aqi_range?.upper??null,range_kind:r.aqi_range?.kind??null,pollutants:r.pollutants}));}
export async function checkHealth(signal){return {data:await coreApi('/health',signal),timestamp:catalog?.input_captured_at_utc};}
export async function fetchLiveStations(signal){
 catalog=datedCatalog(await displayData('/stations/latest-records','station-bulletins.json',signal));let wards=[];try{wards=(await loadWardData()).geojson.features;}catch{}
 const mapped=catalog.stations.map(s=>{let display=s.display_aqi?.value==null&&s.display_reference?s.display_reference:aqiDisplay(s);
 if(catalog.__source==='snapshot'&&display.value!=null)display={...display,kind:'historical',current_available:false,label:'Saved station record',description:'Saved source record at its original observation time. The live API did not answer.'};
 return ({
  ...s,id:s.id,lat:s.latitude,lon:s.longitude,full_name:s.name,
  name:s.name.replace(/\s*-\s*(MPCB|IITM|BMC|CPCB|SAFAR)\s*$/i,'').replace(/,\s*Mumbai\s*$/i,'').replace(/_/g,', '),
  agency:s.name.match(/-\s*(MPCB|IITM|BMC|CPCB|SAFAR)$/i)?.[1],
  ward:wards.find(f=>ptInFeature(s.longitude,s.latitude,f))?.properties.wardCode,
  aqi:display.value,aqi_record:s.aqi,display_aqi:display,
  is_current_aqi:display.kind==='current',current_aqi_value:display.kind==='current'?display.value:null,
  updated_at:display.as_of_utc??s.latest_observed_at_utc,
  ...Object.fromEntries(Object.entries(s.current_pollutants||{}).map(([p,v])=>[p,v.value])),
 });});
 mapped.source=catalog.__source;mapped.capturedAt=catalog.input_captured_at_utc;
 return mapped;
}
export function stationHistory(id){return coreApi(`/history/${id}`);}
export async function forecastStation(id){const data=await coreApi(`/forecast/${id}`);return {...data,forecast:chart(data.chart)};}
export async function forecastCoordinate(lat,lon){const data=await pointData(lat,lon);return {...data,forecast:chart(data.forecast)};}
export async function interpolate(lat,lon){
 const d=await pointData(lat,lon,false);const e=d.evidence?.pm25;
 return {...d,lat,lon,estimated_aqi:d.current_aqi?.aqi??d.display_reference?.aqi??null,model:d.display_reference?'Nearby station reference':[...new Set(Object.values(d.current_pollutants??{}).map(p=>p.model).filter(Boolean))].join(', ')||'Spatial model route not supplied',stations_used:d.display_reference?1:e?.station_ids?.length??0,nearest_station_distance_km:d.display_reference?.reference_station.distance_km??e?.nearest_km,pollutants:{...Object.fromEntries(Object.entries(d.current_pollutants||{}).map(([p,v])=>[p,v.value])),used:e?.station_ids?.length??0}};
}
export async function fetchWardExposure(signal){
 const d=await coreApi('/wards?include_geometry=false',signal);const {popByWard}=await loadWardData();
 const wards=d.features.map(f=>({ward_id:f.properties.name,ward_name:f.properties.name,aqi:f.properties.aqi,category:getCategory(f.properties.aqi).label,population:popByWard[f.properties.name]??0,is_estimated:Number.isFinite(f.properties.aqi)&&f.properties.basis!=='reporting_station_average',station_count:f.properties.station_ids?.length??0,basis:f.properties.basis,recorded_at_utc:f.properties.recorded_at_utc,reference_station:f.properties.reference_station}));
 const totals={};let population=0;
 for(const w of wards){population+=w.population;const category=w.aqi==null?'No data':w.category;totals[category]=(totals[category]||0)+w.population;}
 return {...d,wards,population_by_category:totals,total_population:population};
}
export async function getAttributionFor(ctx){
 return coreApi(`/context?latitude=${ctx.lat}&longitude=${ctx.lon}${ctx.station_id!=null?`&station_id=${ctx.station_id}`:''}`);
}
export async function getAttribution(lat,lon,name,aqi){return getAttributionFor({lat,lon,name,aqi});}
const unavailable=()=>Promise.reject(new Error('This analysis is not enabled in the current backend.'));
/** Only the widest coverage gaps are drawn on the map; see ShwasMap sensor markers. */
export const SENSOR_MARKER_LIMIT = 8;
export async function fetchSensorSites(){
 const d=await displayData('/sensor-survey-candidates','sensor-survey-candidates.json');
 const sites=(d.sites||[]).map((s,i)=>({...s,lat:s.latitude,lon:s.longitude,
  ward_name:s.screening?.ward??'Mumbai',rank:s.survey_order??i+1,
  source_time:d.source_time_utc,source:d.source,
  kind:'survey_candidate',ranking_validated:false}));
 sites.available=true;sites.source=d.__source;sites.sourceTime=d.source_time_utc;return sites;
}
export async function fetchHotspots(){
 const d=await coreApi('/hotspots?refresh=true');
 const estimated=(d.elevated_areas||[]).map(h=>({...h,lat:h.latitude,lon:h.longitude,
  estimated_aqi:h.aqi,method:'modelled_screening',source_time:d.feature_origin_utc,
  reason:h.reason,confirmed_hotspot:false}));
 // A station reading and a modelled grid cell are separate evidence types.
 const measured=(catalog?.stations||[]).filter(s=>s.coordinates_verified && s.aqi?.aqi>200 && s.aqi?.status!=='last_available'
  && Object.values(s.current_pollutants||{}).some(v=>Number.isFinite(v.age_hours)&&v.age_hours<=3))
  .map(s=>({lat:s.latitude,lon:s.longitude,estimated_aqi:s.aqi.aqi,ward_name:s.name,
   kind:'reporting_station_elevated_aqi',method:'station_reading',source_time:s.aqi.issue_time_utc,
   reason:'Rolling AQI calculated from this reporting station. Elevated AQI does not identify its cause or prove a surrounding hotspot.',confirmed_hotspot:false}));
 const result=[...measured,...estimated];result.status=d.status;return result;
}
export const fetchWasteBurning=()=>displayData('/waste-burning-checks','waste-burning-checks.json');
export const fetchApportionment=unavailable;
