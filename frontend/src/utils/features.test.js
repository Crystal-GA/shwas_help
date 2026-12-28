import test from 'node:test';
import assert from 'node:assert/strict';
import {changeSentence,dayWord,alertRead} from './features.js';

test('activity day labels use the Indian date when UTC crosses midnight differently',()=>{
  const now=Date.parse('2026-12-20T18:00:00Z'); // 11:30 pm IST.
  assert.equal(dayWord('2026-12-20T18:15:00Z',now),'today');
  assert.equal(dayWord('2026-12-20T20:00:00Z',now),'tomorrow');
});

test('compare leads with recorded AQI when last-year pairs are absent', () => {
  const sentence = changeSentence({mean:142, days_with_data:5, change_pct:null},7);
  assert.equal(sentence.big,'AQI 142');
  assert.match(sentence.text,/5 reporting days/);
  assert.doesNotMatch(JSON.stringify(sentence),/not enough data/i);
});

test('compare keeps a measured zero and does not invent a missing average', () => {
  assert.equal(changeSentence({mean:0,days_with_data:3,change_pct:null},7).big,'AQI 0');
  assert.equal(changeSentence({mean:null,days_with_data:0,change_pct:null},7).big,'Latest recorded trend');
});

test('subscription management credentials are sent in a header, never the URL', async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    assert.match(url, /\/alerts\/subscriptions\/123$/);
    assert.doesNotMatch(url, /audit-management-token|token=/);
    assert.equal(options.headers['X-Subscription-Token'], 'audit-management-token');
    return {ok:true, json:async () => ({id:123})};
  };
  try { assert.deepEqual(await alertRead(123,'audit-management-token'), {id:123}); }
  finally { globalThis.fetch = original; }
});
