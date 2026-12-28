import test from 'node:test';
import assert from 'node:assert/strict';
import {stationTooltipHtml, wardTooltipHtml} from './mapMarkup.js';

test('station popup treats source text as text and ignores source-provided CSS', () => {
  const attack = '<img src=x onerror="alert(1)">';
  const html = stationTooltipHtml({name:attack, agency:attack, ward:attack, aqi:0,
    pm25:attack, reading_basis:attack, reading_date:attack, color:'red; background:url(https://invalid.example)'});
  assert.doesNotMatch(html, /<img|background:url/);
  assert.match(html, /&lt;img src=x onerror=&quot;alert\(1\)&quot;&gt;/);
  assert.match(html, />0<\/span>/);
});

test('ward popup escapes attributes, names and nearby reference descriptions', () => {
  const attack = '"><img src=x onerror="alert(1)">';
  const html = wardTooltipHtml({wardCode:attack}, {
    ward_name:attack, basis:'nearby_station_reference', reference_station:{name:attack}, aqi:null,
  });
  assert.doesNotMatch(html, /<img/);
  assert.match(html, /data-ward="&quot;&gt;&lt;img/);
  assert.match(html, /Nearby station reference/);
});
