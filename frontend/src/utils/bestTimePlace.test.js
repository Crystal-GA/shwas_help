import test from 'node:test';
import assert from 'node:assert/strict';
import {bestTimePlace} from './bestTimePlace.js';

test('Best Time discards the outside-Mumbai GPS location that caused repeated 422 responses',()=>{
  assert.equal(bestTimePlace({lat:19.9719,lon:73.8028}),null);
});

test('Best Time accepts a Mumbai coordinate or selected ward and strips unrelated fields',()=>{
  assert.deepEqual(bestTimePlace({lat:19.0863,lon:72.8888,extra:true}),{lat:19.0863,lon:72.8888});
  assert.deepEqual(bestTimePlace({ward:' P/N '}),{ward:'P/N'});
});

test('Best Time rejects missing, malformed and non-finite saved locations',()=>{
  for(const value of [null,undefined,'L',{}, {ward:''}, {lat:19.1}, {lat:'19.1',lon:72.9},
    {lat:NaN,lon:72.9},{lat:19.1,lon:Infinity},{lat:18,lon:72.9}]){
    assert.equal(bestTimePlace(value),null,JSON.stringify(value));
  }
});
