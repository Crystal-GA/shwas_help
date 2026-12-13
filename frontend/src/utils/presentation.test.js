import test from "node:test";
import assert from "node:assert/strict";
import {
  stationView,
  stationFeatures,
  observationLabel,
  category,
} from "./presentation.js";
import { forecastChange } from "./presentation.js";
import { wardStatus, wardMapSnapshot } from './presentation.js';

test('ward tooltip distinguishes pending, missing, estimated and reporting-station AQI', () => {
  assert.equal(wardStatus({aqi:null,basis:'pending_estimate'}).loading,true);
  assert.equal(wardStatus({aqi:null,basis:'unavailable',estimated:true}).detail,'No usable estimate available');
  assert.equal(wardStatus({aqi:115,basis:'representative_point_estimate'}).detail,'Estimated from nearby stations');
  assert.equal(wardStatus({aqi:0,basis:'reporting_station_average',count:1}).detail,'Mean AQI of 1 reporting station in this ward; not a ward-wide measurement');
  const snapshot=wardMapSnapshot({wards:[{ward_id:'K/W',aqi:115,station_count:0,basis:'representative_point_estimate',is_estimated:true}]});
  assert.equal(snapshot['K/W'].basis,'representative_point_estimate');
  assert.equal(snapshot['K/W'].aqi,115);
});

test("forecast change compares concentrations with matching units and preserves missing values", () => {
  assert.equal(
    forecastChange({ value: 0, unit: "ug/m3" }, { value: 12, unit: "ug/m3" }),
    12,
  );
  assert.equal(
    forecastChange({ value: 24, unit: "ug/m3" }, { value: 12, unit: "ug/m3" }),
    -12,
  );
  assert.equal(
    forecastChange(
      { value: 24, unit: "ug/m3" },
      { value: null, unit: "ug/m3" },
    ),
    null,
  );
  assert.equal(
    forecastChange({ value: 1, unit: "mg/m3" }, { value: 1000, unit: "ug/m3" }),
    null,
  );
});

test("map uses calculated AQI separately from measured concentrations and preserves zero", () => {
  const station = stationView({
    id: 1,
    name: "Test",
    latitude: 19,
    longitude: 72.8,
    coordinates_verified: true,
    aqi: { aqi: 80 },
    current_pollutants: {
      pm25: { value: 0, age_hours: 1, observed_at_utc: "2026-11-30T00:30:00Z" },
    },
  });
  assert.equal(station.aqiValue, 80);
  assert.equal(station.current_pollutants.pm25.value, 0);
  assert.equal(stationFeatures([station]).features[0].properties.label, "80");
  assert.match(observationLabel(station), /Latest reading/);
});

test("stale and missing stations remain visible without inventing AQI or coordinates", () => {
  const station = stationView({
    id: 2,
    name: "Offline",
    coordinates_verified: false,
    aqi: { aqi: null },
    current_pollutants: {
      pm25: {
        value: 12,
        age_hours: 20,
        observed_at_utc: "2026-11-29T00:30:00Z",
      },
    },
  });
  assert.equal(station.fresh, false);
  assert.match(observationLabel(station), /Last available/);
  assert.equal(category(station.aqiValue), "Unavailable");
  assert.equal(stationFeatures([station]).features.length, 0);
});
