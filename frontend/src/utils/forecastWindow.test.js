import test from 'node:test';
import assert from 'node:assert/strict';
import {upcomingHours, planningReadiness, completionProblem} from './forecastWindow.js';

const now=Date.parse('2026-12-03T11:30:00Z');
const hour=3600000;
const iso=t=>new Date(t).toISOString();

test('completion requires finished work and measured quantities, preserving a recorded zero',()=>{
  const receipt={actual_start:iso(now-hour),actual_end:iso(now-1000),actual_water_l:0,distance_km:0,evidence_reference:'Crew log 12',officer:'AB'};
  assert.equal(completionProblem(receipt,now),'');
  for(const patch of [{actual_end:iso(now+hour)},{actual_end:receipt.actual_start},{actual_water_l:''},{actual_water_l:-1},{distance_km:501},{evidence_reference:'no'}])
    assert.notEqual(completionProblem({...receipt,...patch},now),'');
});

test('future charts exclude elapsed and out-of-window targets, preserve missing hours and zero',()=>{
  const rows=[
    {timestamp:iso(now-hour),aqi:200},
    {timestamp:iso(now),aqi:150},
    {timestamp:iso(now+2*hour),aqi:null},
    {timestamp:iso(now+hour),aqi:0},
    {timestamp:iso(now+25*hour),aqi:90},
    {timestamp:'invalid',aqi:80},
  ];
  const result=upcomingHours(rows,now);
  assert.deepEqual(result.map(r=>r.aqi),[0,null]);
  assert.equal(rows.length,6);
});

test('both chart response shapes use real target times and avoid duplicate target hours',()=>{
  const time=iso(now+hour);
  const result=upcomingHours([{target_time_utc:time,value:1},{time:iso(now+2*hour),value:2},{timestamp:time,value:3}],now);
  assert.deepEqual(result.map(r=>r.value),[3,2]);
});

function inventory(){
  const base={ward:'L',active:true,verified_at:iso(now-hour),window_start:iso(now),window_end:iso(now+10*hour)};
  return {jobs:[{...base,dust_confirmed:true,truck_access_confirmed:true,swept_at:iso(now-hour)}],
    vehicles:[{...base,available:true,capacity_l:5000,delivery_l_min:30}],
    water:[{...base,suitable_for_road_washing:true,available_l:5000,filling_l_min:100}]};
}
const shift=[iso(now+hour),iso(now+8*hour)];

test('planning setup checks usable shift resources, not merely record counts',()=>{
  const records=inventory();
  assert.ok(planningReadiness(records,'L',shift,now).every(s=>s.ready));
  records.vehicles[0].available=false;
  assert.equal(planningReadiness(records,'L',shift,now)[1].ready,false);
  records.vehicles[0].available=true;
  delete records.vehicles[0].delivery_l_min;
  assert.equal(planningReadiness(records,'L',shift,now)[1].ready,false);
  records.water[0].suitable_for_road_washing=false;
  assert.equal(planningReadiness(records,'L',shift,now)[2].ready,false);
});

test('stale inspections, expired availability and wrong ward do not count as ready',()=>{
  const records=inventory();
  records.jobs[0].swept_at=iso(now-25*hour);
  records.vehicles[0].window_end=iso(now);
  records.water[0].verified_at=iso(now-8*24*hour);
  assert.ok(planningReadiness(records,'L',shift,now).every(s=>!s.ready));
  assert.equal(planningReadiness(inventory(),'A',shift,now)[0].ready,false);
});
