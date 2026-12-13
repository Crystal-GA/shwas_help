import test from "node:test";
import assert from "node:assert/strict";
import {
  predictionSeries,
  changeFromCurrent,
  networkLayout,
} from "./predictionView.js";

const analysis = (baseline = 20, unit = "ug/m3") => ({
  current_pollutants: { pm25: { value: baseline, unit } },
  chart: [
    {
      horizon_hours: 6,
      target_time_utc: "2026-11-30T06:30:00Z",
      pollutants: {
        pm25: { value: 30, unit, interval90: { lower: 10, upper: 40 } },
      },
    },
    { horizon_hours: 7, pollutants: { pm25: { value: null, unit } } },
  ],
});

test("forecast normalization transforms concentrations and interval endpoints consistently", () => {
  const [a, b] = predictionSeries(analysis(), "pm25", true);
  assert.equal(a.value, 50);
  assert.deepEqual(a.range, [-50, 100]);
  assert.equal(a.hour, 6);
  assert.equal(b.value, null);
  assert.equal(b.range, null);
});
test("zero baseline and incorrect units never produce invented percent changes", () => {
  assert.equal(predictionSeries(analysis(0), "pm25", true)[0].value, null);
  assert.equal(predictionSeries(analysis(20, "ppm"), "pm25")[0].value, null);
  assert.equal(
    changeFromCurrent(
      { value: 1, unit: "mg/m3" },
      { value: 1000, unit: "ug/m3" },
    ),
    null,
  );
  assert.equal(
    changeFromCurrent(
      { value: 20, unit: "ug/m3" },
      { value: 15, unit: "ug/m3" },
    ),
    -5,
  );
});
test("invalid prediction bounds are omitted", () => {
  const a = analysis();
  a.chart[0].pollutants.pm25.interval90.lower = 35;
  assert.equal(predictionSeries(a, "pm25")[0].range, null);
});
test("support network uses real matched coordinates with north up", () => {
  const evidence = {
    station_ids: [1, 2, 999],
    station_names: ["North", "East", "Unknown"],
    concentrations: [20, 30, 40],
    reading_ages_hours: [1, 2, 3],
    distances_km: [1, 2, 3],
  };
  const nodes = networkLayout(
    evidence,
    [
      { id: 1, lat: 19.1, lon: 72.9 },
      { id: 2, lat: 19, lon: 73 },
    ],
    { lat: 19, lon: 72.9 },
  );
  assert.equal(nodes.length, 2);
  assert.ok(nodes[0].y < 100);
  assert.ok(nodes[1].x > 150);
  assert.equal(nodes[1].value, 30);
});
