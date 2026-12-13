import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { loadWardData } from "./wardData.js";

test("active census join uses verified BMC ward identities, totals and slum counts", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (path) => {
    const text = await readFile(
      new URL(`../../public${path}`, import.meta.url),
      "utf8",
    );
    return {
      ok: true,
      json: async () => JSON.parse(text),
      text: async () => text,
    };
  };
  try {
    const d = await loadWardData();
    assert.equal(d.geojson.features.length, 24);
    assert.equal(d.unmatched.length, 0);
    assert.equal(d.popByWard["G/N"], 599039);
    assert.equal(d.popByWard["G/S"], 377749);
    assert.equal(d.popByWard["H/E"], 557239);
    assert.equal(d.popByWard["H/W"], 307581);
    assert.equal(
      Object.values(d.popByWard).reduce((a, b) => a + b, 0),
      12442373,
    );
    assert.equal(
      Object.values(d.slumPopulationByWard).reduce((a, b) => a + b, 0),
      6534460,
    );
    assert.equal(d.populationYear, 2011);
    const source = JSON.parse(
      await readFile(
        new URL("../../public/data/geography_sources.json", import.meta.url),
        "utf8",
      ),
    );
    const slums = JSON.parse(
      await readFile(
        new URL("../../public/data/slumClusters.geojson", import.meta.url),
        "utf8",
      ),
    );
    assert.equal(slums.features.length, source.slums.feature_count);
    assert.equal(source.slums.status, "historical_digitized_footprints");
    assert.equal(source.slums.reference_year, null);
  } finally {
    globalThis.fetch = original;
  }
});
