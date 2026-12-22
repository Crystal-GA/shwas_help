import test from 'node:test';
import assert from 'node:assert/strict';
import {standardWindows} from './standardWindows.js';

test('standard ratios use rolling concentration rather than the latest snapshot', () => {
  const rows = standardWindows([{parameter:'pm10',status:'available',concentration:153.54,window_hours:24,unit:'ug/m3'}]);
  assert.equal(rows.length,1);
  assert.ok(Math.abs(rows[0].ratio-1.5354)<1e-10);
});

test('wrong units, averaging periods and unavailable windows cannot become standard ratios', () => {
  const base={parameter:'pm25',status:'available',concentration:0,window_hours:24,unit:'ug/m3'};
  assert.equal(standardWindows([base])[0].ratio,0);
  for(const change of [{unit:'ppm'},{window_hours:1},{status:'insufficient_valid_hours'},{concentration:NaN}])
    assert.deepEqual(standardWindows([{...base,...change}]),[]);
});
