import test from 'node:test';
import assert from 'node:assert/strict';
import {ptInFeature, isLand} from './geo.js';

test('ward lookup and land checks exclude holes in polygons and multipolygons', () => {
  const outer = [[0,0],[4,0],[4,4],[0,4],[0,0]];
  const hole = [[1,1],[2,1],[2,2],[1,2],[1,1]];
  for (const geometry of [
    {type:'Polygon', coordinates:[outer,hole]},
    {type:'MultiPolygon', coordinates:[[outer,hole]]},
  ]) {
    const feature = {geometry};
    assert.equal(ptInFeature(3,3,feature), true);
    assert.equal(ptInFeature(1.5,1.5,feature), false);
    assert.equal(isLand(1.5,1.5,[feature]), false);
    assert.equal(isLand(5,5,[feature]), false);
  }
});
