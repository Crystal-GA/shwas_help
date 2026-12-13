import test from "node:test";
import assert from "node:assert/strict";
import { number, aqiColor, ist, coreApi } from "./coreApi.js";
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
