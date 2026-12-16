import React, {useCallback, useEffect, useRef, useState} from 'react';
import './LiveHealthCard.css';
import {fetchHealth, requestSync} from '../utils/liveHealth';
import {agoText} from '../utils/liveStatus';

const ICON = {ok: '✓', warn: '!', fail: '✕'};

/**
 * Shows when the live feed is not updating, says why in plain words, and lets a person
 * force a refresh. When everything is fine it collapses to one quiet line.
 */
export default function LiveHealthCard({currentCount, total, offline, onRefreshed}) {
  const [health, setHealth] = useState(null);
  const [unreachable, setUnreachable] = useState(false);
  const [busy, setBusy] = useState('');          // '' | 'sync' | 'check'
  const [message, setMessage] = useState('');
  const [showChecks, setShowChecks] = useState(false);
  const watchRef = useRef(null);
  const lastSyncRef = useRef(null);

  const load = useCallback(async (deep = false) => {
    try {
      const h = await fetchHealth(deep);
      setHealth(h); setUnreachable(false);
      return h;
    } catch { setUnreachable(true); return null; }
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(() => { if (!document.hidden) load(); }, 60000);
    return () => { clearInterval(id); clearInterval(watchRef.current); };
  }, [load]);
  useEffect(() => { lastSyncRef.current = health?.last_sync_utc ?? null; }, [health]);

  const refresh = async () => {
    setBusy('sync'); setMessage('');
    try {
      await requestSync();
      setMessage('Refresh started. This usually takes one to three minutes.');
      const before = lastSyncRef.current;
      let tries = 0;
      clearInterval(watchRef.current);
      watchRef.current = setInterval(async () => {
        tries += 1;
        const h = await load();
        if (h && h.last_sync_utc && h.last_sync_utc !== before) {
          clearInterval(watchRef.current); setBusy(''); setMessage('Updated. Loading the new readings…'); onRefreshed?.();
        } else if (tries >= 18) { clearInterval(watchRef.current); setBusy(''); setMessage('Still working. Open the full check to see what is wrong.'); setShowChecks(true); load(true); }
      }, 10000);
    } catch (e) { setBusy(''); setMessage(e.message); }
  };
  const fullCheck = async () => { setBusy('check'); setShowChecks(true); await load(true); setBusy(''); };

  const stale = health ? !health.ok || (currentCount === 0 && total > 0) : false;
  if (unreachable || offline) {
    return (
      <div className="lh lh--fail" role="alert">
        <strong>Cannot reach the Shwas backend</strong>
        <p>Make sure it is running (Start-Shwas.ps1), then reload this page. Showing the last saved readings meanwhile.</p>
      </div>
    );
  }
  if (!health) return null;
  if (!stale) {
    return <p className="lh-ok" title="Source stations report about once an hour.">● Live feed healthy{health.age_hours != null && ` · synced ${agoText(health.age_hours)}`}</p>;
  }
  return (
    <section className={`lh ${health.ok ? 'lh--warn' : 'lh--fail'}`} aria-label="Live data status">
      <header>
        <strong>{health.ok ? 'Waiting for fresh readings' : 'Live data is not updating'}</strong>
        {health.age_hours != null && <span>last sync {agoText(health.age_hours)}</span>}
      </header>
      <p>{health.ok ? 'The collector is healthy, but the stations have not reported recently. Older records are shown and labelled.' : health.headline}</p>
      <div className="lh__actions">
        <button type="button" onClick={refresh} disabled={busy === 'sync'}>{busy === 'sync' ? 'Refreshing…' : 'Refresh now'}</button>
        <button type="button" className="lh__ghost" onClick={fullCheck} disabled={busy === 'check'}>{busy === 'check' ? 'Checking…' : 'Run full check'}</button>
      </div>
      {message && <p className="lh__msg" role="status">{message}</p>}
      {showChecks && (
        <div className="lh__checks">
          <ul>
            {health.checks.map(c => (
              <li key={c.key} className={`lh__c lh__c--${c.status}`}>
                <span aria-hidden="true">{ICON[c.status]}</span>
                <div><b>{c.label}</b> <span>{c.detail}</span>{c.fix && c.status !== 'ok' && <em>{c.fix}</em>}</div>
              </li>
            ))}
          </ul>
          {health.log_tail?.length > 0 && <details><summary>Latest collector log</summary><pre>{health.log_tail.join('\n')}</pre></details>}
        </div>
      )}
    </section>
  );
}