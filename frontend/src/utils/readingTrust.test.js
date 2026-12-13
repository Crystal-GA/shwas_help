import test from 'node:test';
import assert from 'node:assert/strict';
import {readingDetails,samplingLabel,aqiComponents,citySummary,pointReadings,matchedInput} from './readingTrust.js';

const issue='2026-12-08T10:30:00Z', now=Date.parse('2026-12-08T11:30:00Z');
const part=(parameter,index)=>({parameter,status:'available',display_index:index,concentration:5,issue_time_utc:issue});

test('forecast input provenance is attached only to the exact same value, unit and observation',()=>{
 const input={value:10,unit:'ug/m3',observed_at_utc:issue};
 const known={...input,source:'cpcb_export'};
 assert.equal(matchedInput(input,known).source,'cpcb_export');
 assert.equal(matchedInput(input,{...known,value:11}).source,undefined);
 assert.equal(matchedInput(input,{...known,observed_at_utc:'2026-11-27T10:30:00Z'}).source,undefined);
 assert.equal(matchedInput(input,{...known,unit:'ppb'}).source,undefined);
});

test('AQI driver uses matching backend rolling windows, includes CO and ties, never instantaneous values',()=>{
 const aqi={aqi:180,issue_time_utc:issue,dominant_pollutants:['co','o3'],pollutants:[part('pm25',50),part('co',180),part('o3',180)]};
 assert.deepEqual(aqiComponents(aqi).filter(p=>p.setsAqi).map(p=>p.parameter),['co','o3']);
 assert.equal(aqiComponents({...aqi,aqi:200}).some(p=>p.setsAqi),false);
 assert.equal(aqiComponents({...aqi,issue_time_utc:'2026-12-09T10:30:00Z'}).length,0);
 assert.equal(aqiComponents({aqi:100,issue_time_utc:issue}).length,0);
});

test('sampling completeness distinguishes reported coverage from unknown and quarter counts',()=>{
 assert.match(samplingLabel({}),/not supplied/i);
 assert.match(samplingLabel({sampling_completeness:{percent:0}}),/^0%/);
 assert.match(samplingLabel({sampling_completeness:{valid_samples:3,expected_samples:4}}),/^3\/4/);
 assert.doesNotMatch(samplingLabel({}),/100%/);
});

test('zero and native units are retained while freshness follows observation, not retrieval time',()=>{
 const reading={value:0,unit:'ppb',source:'openaq_provider_latest',observed_at_utc:'2026-11-27T10:30:00Z',retrieved_at_utc:issue};
 const detail=readingDetails(reading,now);
 assert.equal(reading.unit,'ppb');assert.equal(reading.value,0);
 assert.equal(detail.kind,'Recorded measurement');assert.match(detail.source,/OpenAQ/);
 assert.match(detail.period,/unverified/);assert.match(detail.freshness,/h old/);
});

test('spatial values carry model valid time and are never labelled measured',()=>{
 const rows=pointReadings({feature_origin_utc:issue,current_pollutants:{pm25:{value:0,unit:'ug/m3',model:'gnn_distance'}},evidence:{pm25:{station_ids:[1,2]}}});
 const detail=readingDetails(rows.pm25,now);
 assert.equal(detail.kind,'Estimated');assert.equal(detail.timeLabel,'Estimate valid at');
 assert.match(detail.source,/gnn_distance/);assert.match(detail.sampling,/Not applicable/);
 assert.equal(rows.pm25.observed_at_utc,undefined);
});

test('city summary preserves weighted value while naming estimated and measured ward bases',()=>{
 const summary=citySummary([],{feature_origin_utc:issue,wards:[{aqi:100,population:100,basis:'reporting_station_average'},{aqi:200,population:300,basis:'representative_point_estimate'},{aqi:400,population:100,basis:'historical_station_reference'}]});
 assert.equal(summary.value,175);assert.match(summary.kind,/estimates/);
 assert.match(summary.coverage,/2\/3 wards.*80.0%/);assert.match(summary.method,/1 modelled/);
 assert.match(summary.note,/not an official/);
});

test('station fallback and offline summaries disclose coverage, original dates and historical basis',()=>{
 const stations=[{aqi:0,is_current_aqi:true,updated_at:issue},{aqi:200,is_current_aqi:false,updated_at:'2026-11-27T10:30:00Z'},{aqi:null}];
 const current=citySummary(stations,null);assert.equal(current.value,0);assert.match(current.coverage,/1\/3/);
 const saved=citySummary(stations,null,true);assert.equal(saved.value,100);assert.equal(saved.historical,true);
 assert.equal(saved.earliest,'2026-11-27T10:30:00Z');
});
