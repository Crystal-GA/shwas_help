import test from 'node:test';
import assert from 'node:assert/strict';
import {deskPhoto} from './community.js';
import {API_BASE} from './coreApi.js';

test('desk photos use header credentials and never send them to a foreign host', async () => {
  const original = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async (url, options) => {
    calls++;
    assert.ok(url.startsWith(API_BASE));
    assert.doesNotMatch(url, /audit-desk-token/);
    assert.equal(options.headers['X-Admin-Token'], 'audit-desk-token');
    assert.equal(options.cache,'no-store');
    return {ok:true, blob:async () => new Blob(['photo'])};
  };
  try {
    const name = 'a'.repeat(32) + '.jpg';
    assert.ok(await deskPhoto(`/api/v2/community/photos/${name}`, 'audit-desk-token') instanceof Blob);
    await assert.rejects(deskPhoto(`https://invalid.example/api/v2/community/photos/${name}`,'audit-desk-token'), /Invalid report photo URL/);
    await assert.rejects(deskPhoto('/api/v2/community/admin/reports','audit-desk-token'), /Invalid report photo URL/);
    assert.equal(calls,1);
  } finally { globalThis.fetch = original; }
});
