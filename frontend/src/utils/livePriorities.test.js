import test from 'node:test';
import assert from 'node:assert/strict';
import {trackReadingChanges,livePriorities} from './livePriorities.js';
const now=Date.parse('2026-12-03T12:00:00Z');
const station=(id,value,offset=0)=>({id,name:id,aqi:value,aqi_record:{issue_time_utc:new Date(now+offset*3600000).toISOString(),status:'current'}});
test('live changes compare different source hours, not polling, and retain measured zero',()=>{
  const first=trackReadingChanges(new Map(),[station('A',0,-1)]);
  const second=trackReadingChanges(first,[station('A',20)]);
  assert.equal(second.get('A').change.delta,20);
  assert.equal(second.get('A').change.hours,1);
  assert.equal(trackReadingChanges(second,[station('A',20)]).get('A').change.delta,20);
  assert.equal(trackReadingChanges(second,[station('A',25)]).get('A').change.delta,25);
  assert.equal(trackReadingChanges(second,[station('A',99,-1)]).get('A').value,20);
});
test('live priorities exclude stale, future and missing readings and mismatched source semantics',()=>{
  const rows=[station('A',100),station('old',400,-4),station('future',500,1),station('zero',0),station('missing',null)];
  const first=trackReadingChanges(new Map(),[station('A',80,-1)]);
  const tracked=trackReadingChanges(first,rows);
  const result=livePriorities(rows,tracked,now);
  assert.equal(result.reporting,2);
  assert.equal(result.highest[0].id,'A');
  assert.equal(result.rising[0].change.delta,20);
  const altered={...rows[0],aqi_record:{...rows[0].aqi_record,source:'different'}};
  assert.equal(trackReadingChanges(tracked,[altered]).get('A').change,null);
});
