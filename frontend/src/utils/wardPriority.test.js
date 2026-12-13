import test from 'node:test';
import assert from 'node:assert/strict';
import {buildBoard, summarize, filterAndSort, tierFor, toCsv, wardDriver} from './wardPriority.js';

const wards = [
  {ward_id: 'A', ward_name: 'A', aqi: 220, category: 'Poor', population: 100000, is_estimated: false, station_count: 2},
  {ward_id: 'B', ward_name: 'B', aqi: 120, category: 'Moderate', population: 900000, is_estimated: true, station_count: 0},
  {ward_id: 'C', ward_name: 'C', aqi: 60, category: 'Satisfactory', population: 300000, is_estimated: true},
  {ward_id: 'D', ward_name: 'D', aqi: null, population: 50000},
];
const stations = [
  {ward: 'A', pm25: 150, pm10: 120}, {ward: 'A', pm25: 140, pm10: 100}, {ward: 'B', pm10: 400, pm25: 50},
];

test('tiers: >200 act, >100 watch, missing data stays no-data', () => {
  assert.equal(tierFor(250), 'act');
  assert.equal(tierFor(160, 1), 'act');
  assert.equal(tierFor(160, 5), 'watch');
  assert.equal(tierFor(80), 'routine');
  assert.equal(tierFor(null), 'nodata');
});

test('board ranks by AQI x population and scores relative to the worst ward', () => {
  const rows = buildBoard(wards, stations);
  const top = filterAndSort(rows)[0];
  assert.equal(top.id, 'B');
  assert.equal(top.score, 100);
  assert.equal(rows.find(r => r.id === 'D').score, null);
  assert.equal(rows.find(r => r.id === 'D').tier, 'nodata');
});

test('driver comes from stations inside the ward only', () => {
  assert.equal(wardDriver(wards[0], stations), 'PM2.5');
  assert.equal(wardDriver(wards[1], stations), 'PM10');
  assert.equal(wardDriver(wards[2], stations), null);
});

test('summary counts people above 200 and measured wards', () => {
  const s = summarize(buildBoard(wards, stations));
  assert.equal(s.exposedAbove200, 100000);
  assert.equal(s.measured, 1);
  assert.equal(s.total, 4);
});

test('filter by tier and search, CSV neutralises formulas', () => {
  const rows = buildBoard(wards, stations);
  assert.deepEqual(filterAndSort(rows, {tier: 'act'}).map(r => r.id), ['A']);
  assert.deepEqual(filterAndSort(rows, {query: 'c'}).map(r => r.id), ['C']);
  const csv = toCsv([{...rows[0], name: '=cmd'}]);
  assert.ok(csv.includes('"\'=cmd"'));
});
