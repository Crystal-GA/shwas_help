import test from 'node:test';
import assert from 'node:assert/strict';
import {aqiDisplay, recordedSeries, retainedHistory, forecastNotice} from './availability.js';

test('a dated historical AQI remains visible and is explicitly historical',()=>{
  const display=aqiDisplay({aqi_record:{aqi:0,status:'last_available',issue_time_utc:'2026-11-27T10:30:00Z'}});
  assert.equal(display.value,0);
  assert.equal(display.kind,'historical');
  assert.equal(display.as_of_utc,'2026-11-27T10:30:00Z');
});

test('retained records keep original dates and native units during a history-service outage',()=>{
  const station={display_aqi:{value:123,kind:'historical',as_of_utc:'2026-11-27T10:30:00Z',source_label:'Downloaded AQI'},display_pollutants:{no2:{value:14,unit:'ppb',basis:'provider_snapshot',observed_at_utc:'2026-12-08T10:30:00Z'}}};
  const records=retainedHistory(station);
  assert.equal(records.aqi[0].time,station.display_aqi.as_of_utc);
  assert.equal(records.pollutants.no2[0].unit,'ppb');
  assert.equal(records.pollutants.no2[0].value,14);
  assert.equal(records.pollutants.no2[0].source,'OpenAQ as-reported snapshot');
});

test('historical chart gaps are visible and are never filled with made-up values',()=>{
  const rows=recordedSeries({aqi:[{time:'2026-11-27T10:30:00Z',value:0},{time:'2026-12-08T10:30:00Z',value:123}]});
  assert.deepEqual(rows.filter(r=>r.value!==null).map(r=>r.value),[0,123]);
  assert.equal(rows[1].value,null);
  assert.equal(rows[0].timestamp,Date.parse('2026-11-27T10:30:00Z'));
});

test('forecast notice explains stale inputs instead of falsely blaming training history',()=>{
  assert.match(forecastNotice({chart:[{pollutants:{pm25:{status:'stale_or_missing_inputs'}}}]}),/freshness limit/);
});
