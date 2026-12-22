import test from 'node:test';
import assert from 'node:assert/strict';
import {evidenceGroups} from './mapEvidence.js';
test('overlapping observations cluster without merging heat detections with mapped sites',()=>{
  const sites=[{lat:1,lon:1,kind:'thermal_observation'},{lat:1.01,lon:1.01,kind:'thermal_observation'},{lat:1,lon:1,kind:'mapped_waste_site'},{lat:NaN,lon:1,kind:'thermal_observation'}];
  const groups=evidenceGroups(sites,([x,y])=>({x:x*100,y:y*100}));
  assert.equal(groups.length,2);assert.equal(groups[0].sites.length,2);assert.equal(groups[1].sites.length,1);
});
test('zooming apart restores separate observation markers',()=>{
  const sites=[{lat:1,lon:1,kind:'thermal_observation'},{lat:1.01,lon:1.01,kind:'thermal_observation'}];
  assert.equal(evidenceGroups(sites,([x,y])=>({x:x*10000,y:y*10000})).length,2);
});
