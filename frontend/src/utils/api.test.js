import test from 'node:test';
import assert from 'node:assert/strict';
import {fetchLiveStations,fetchSensorSites,fetchHotspots,fetchWasteBurning,interpolate,forecastCoordinate} from './api.js';
import {subIndex} from './aqi.js';

test('map clicks request current estimates before loading the full point forecast', async()=>{
 const original=globalThis.fetch, requests=[];
 globalThis.fetch=async url=>{requests.push(String(url));return {ok:true,json:async()=>({current_aqi:{aqi:100},current_pollutants:{},evidence:{},forecast:[]})};};
 try{
  await interpolate(19.12345,72.87654);
  assert.equal(requests.length,1);
  assert.match(requests[0],/include_forecast=false$/);
  await forecastCoordinate(19.12345,72.87654);
  assert.equal(requests.length,2);
  assert.match(requests[1],/include_forecast=true$/);
 }finally{globalThis.fetch=original;}
});

test('original UI adapter keeps distinct operators and stations without AQI',async()=>{
  const original=globalThis.fetch;
  const row=(id,name,aqi)=>({id,name,latitude:19.1,longitude:72.9,aqi:{aqi},current_pollutants:{pm25:{value:0}},latest_observed_at_utc:'2026-11-26T15:30:00Z'});
  globalThis.fetch=async url=>({ok:true,json:async()=>String(url).includes('/stations')?{stations:[row(1,'BKC - MPCB',100),row(2,'BKC - IITM',120),row(3,'Bandra - MPCB',null)]}:{type:'FeatureCollection',features:[]},text:async()=> 'Ward_Alphabet,TOT_P\n'});
  try{
    const stations=await fetchLiveStations();
    assert.equal(stations.length,3);
    assert.equal(stations[2].aqi,null);
    assert.equal(stations[0].pm25,0);
    assert.equal(stations[0].updated_at,'2026-11-26T15:30:00Z');
  }finally{globalThis.fetch=original;}
});

test('original pollutant bar converter remains continuous at decimal boundaries',()=>{
  assert.equal(subIndex('PM2.5',30),50);
  assert.ok(subIndex('PM2.5',30.5)>50 && subIndex('PM2.5',30.5)<52);
  assert.equal(subIndex('PM2.5',null),null);
  assert.equal(subIndex('PM2.5',0),0);
});

test('historical station AQI is displayed without being classified as current',async()=>{
 const original=globalThis.fetch;
 globalThis.fetch=async url=>({ok:true,json:async()=>String(url).includes('/stations')?{stations:[{id:18,name:'Deonar - IITM',aqi:{aqi:123,status:'last_available',issue_time_utc:'2026-11-27T10:30:00Z'},current_pollutants:{},latest_observed_at_utc:'2026-12-08T10:30:00Z'}]}:{type:'FeatureCollection',features:[]},text:async()=> 'Ward_Alphabet,TOT_P\n'});
 try{
  const [station]=await fetchLiveStations();
  assert.equal(station.aqi,123);
  assert.equal(station.is_current_aqi,false);
  assert.equal(station.current_aqi_value,null);
  assert.equal(station.updated_at,'2026-11-27T10:30:00Z');
 }finally{globalThis.fetch=original;}
});

test('planning adapter loads all survey sites and excludes stale stations from elevated screening',async()=>{
 const original=globalThis.fetch;
 const station=(id,status)=>({id,name:'Station '+id,latitude:19.1,longitude:72.9,coordinates_verified:true,
   aqi:{aqi:230,status},current_pollutants:{pm25:{value:30,age_hours:status==='last_available'?100:1}}});
 const plan={source_time_utc:'2026-12-01T14:00:00Z',source:'OpenStreetMap contributors',
   sites:Array.from({length:25},(_,i)=>({latitude:19.1,longitude:72.9,name:'Site '+i,screening:{ward:'L'},survey_order:i+1}))};
 globalThis.fetch=async url=>({ok:true,json:async()=>String(url).includes('/stations')?{stations:[station(1,'last_available'),station(2,'calculated')]}:plan});
 try{
  await fetchLiveStations();
  const sites=await fetchSensorSites();
  assert.equal(sites.length,25);
  assert.equal(sites[0].lat,19.1);
  assert.equal(sites[0].ranking_validated,false);
  const elevated=await fetchHotspots();
  assert.equal(elevated.length,1);
  assert.equal(elevated[0].ward_name,'Station 2');
  assert.equal(elevated[0].method,'station_reading');
  assert.equal(elevated[0].confirmed_hotspot,false);
 }finally{globalThis.fetch=original;}
});

test('Bandra reference retains donor identity and never becomes a current station reading',async()=>{
 const original=globalThis.fetch;
 globalThis.fetch=async()=>({ok:true,json:async()=>({stations:[{id:37,name:'Bandra, Mumbai - MPCB',aqi:{aqi:null},display_aqi:{value:null},display_reference:{value:175,kind:'reference',source_label:'Kherwadi_Bandra East, Mumbai - MPCB',reference_station_id:30,as_of_utc:'2026-12-08T10:30:00Z'}}]})});
 try{const [station]=await fetchLiveStations();assert.equal(station.aqi,175);assert.equal(station.aqi_record.aqi,null);assert.equal(station.display_aqi.reference_station_id,30);assert.equal(station.is_current_aqi,false);assert.equal(station.lat,undefined);}finally{globalThis.fetch=original;}
});

test('waste checks load real source records without simulated incidents',async()=>{
 const original=globalThis.fetch;let request;
 globalThis.fetch=async url=>{request=url;return {ok:true,json:async()=>({sites:[{kind:'thermal_observation',confirmed_incident:false}]})};};
 try{const data=await fetchWasteBurning();assert.match(request,/waste-burning-checks$/);assert.equal(data.sites[0].confirmed_incident,false);}finally{globalThis.fetch=original;}
});

test('a busy API falls back to saved records with original dates and ages recalculated',async()=>{
 const original=globalThis.fetch;
 const time='2026-11-27T10:30:00Z';
 globalThis.fetch=async url=>{
  if(String(url).includes('/api/v2/'))throw Error('Busy');
  return {ok:true,json:async()=>({stations:[{id:18,name:'Deonar',aqi:{aqi:123},display_aqi:{value:123,kind:'current',as_of_utc:time},current_pollutants:{}}]})};
 };
 try{const [station]=await fetchLiveStations();assert.equal(station.aqi,123);assert.equal(station.updated_at,time);assert.equal(station.is_current_aqi,false);assert.equal(station.display_aqi.kind,'historical');assert.ok(station.display_aqi.age_hours>3);}finally{globalThis.fetch=original;}
});

test('even a recent saved copy is not labelled as a current live station response',async()=>{
 const original=globalThis.fetch,time=new Date(Date.now()-1800000).toISOString();
 globalThis.fetch=async url=>{
  if(String(url).includes('/api/v2/'))throw Error('Disconnected');
  return {ok:true,json:async()=>({stations:[{id:1,name:'Kurla',aqi:{aqi:0},display_aqi:{value:0,kind:'current',as_of_utc:time},current_pollutants:{}}]})};
 };
 try{const [station]=await fetchLiveStations();assert.equal(station.aqi,0);assert.equal(station.updated_at,time);assert.equal(station.is_current_aqi,false);assert.equal(station.display_aqi.label,'Saved station record');}finally{globalThis.fetch=original;}
});
