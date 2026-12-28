import test from "node:test";
import assert from "node:assert/strict";
import { number, aqiColor, ist, coreApi, requestJson, modelRequest } from "./coreApi.js";
test("core display preserves a measured zero and distinguishes missing values", () => {
  assert.equal(number(0), "0.0");
  assert.equal(number(null), "Unavailable");
  assert.equal(number(NaN), "Unavailable");
  assert.notEqual(aqiColor(0), aqiColor(null));
});
test("core timestamps show the UTC to IST conversion", () => {
  const rendered = ist("2026-11-29T00:30:00Z");
  assert.match(rendered, /06:00/);
});
test("core API calls the v2 backend rather than removed legacy endpoints", async () => {
  const original = globalThis.fetch;
  let url;
  globalThis.fetch = async (value) => {
    url = value;
    return { ok: true, json: async () => ({ chart: Array(24).fill(null) }) };
  };
  try {
    const r = await coreApi("/forecast/2");
    assert.match(url, /\/api\/v2\/forecast\/2$/);
    assert.equal(r.chart.length, 24);
  } finally {
    globalThis.fetch = original;
  }
});
test("backend errors stay errors instead of becoming synthetic chart values", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: false,
    status: 503,
    json: async () => ({ detail: "Data unavailable" }),
  });
  try {
    await assert.rejects(coreApi("/stations"), /Data unavailable/);
  } finally {
    globalThis.fetch = original;
  }
});

test('duplicate reads share the network but preserve independent cancellation and data', async () => {
  const original = globalThis.fetch;
  let complete, calls = 0;
  globalThis.fetch = () => { calls++; return new Promise(resolve => { complete = resolve; }); };
  const controller = new AbortController();
  try {
    const first = requestJson('/shared', {signal: controller.signal});
    const second = requestJson('/shared');
    const third = requestJson('/shared');
    controller.abort();
    await assert.rejects(first, {name: 'AbortError'});
    complete({ok: true, json: async () => ({value: 0})});
    const [a, b] = await Promise.all([second, third]);
    assert.equal(calls, 1);
    a.value = 100;
    assert.equal(b.value, 0);
  } finally { globalThis.fetch = original; }
});

test('offset timestamps are accepted without appending a second zone', () => {
  assert.equal(ist('2026-12-20T05:00:00+00:00'), ist('2026-12-20T05:00:00Z'));
});

test('a malformed successful response remains an error instead of an empty result', async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => ({ok:true, status:200, json:async () => {throw new SyntaxError('Invalid JSON');}});
  try { await assert.rejects(requestJson('/invalid-json-audit'), /invalid JSON response/); }
  finally { globalThis.fetch = original; }
});

test('a capacity response is retried once and still returns only backend values',async()=>{
 const original=globalThis.fetch;let calls=0;
 globalThis.fetch=async()=>++calls===1?{ok:false,status:503,headers:new Headers({'Retry-After':'1'}),json:async()=>({detail:'Busy'})}:{ok:true,json:async()=>({aqi:0})};
 try{assert.deepEqual(await modelRequest('/capacity-test'),{aqi:0});assert.equal(calls,2);}finally{globalThis.fetch=original;}
});

test('cancelling during the capacity backoff prevents another network request',async()=>{
 const original=globalThis.fetch;let calls=0;
 const controller=new AbortController();
 globalThis.fetch=async()=>{calls++;return {ok:false,status:503,headers:new Headers({'Retry-After':'3'}),json:async()=>({detail:'Busy'})};};
 try{const pending=modelRequest('/capacity-cancel',{signal:controller.signal});setTimeout(()=>controller.abort(),20);await assert.rejects(pending,{name:'AbortError'});assert.equal(calls,1);}finally{globalThis.fetch=original;}
});
