import React, { useEffect, useState } from 'react';
import { coreApi, ist, number } from '../utils/coreApi';

export default function LocationEvidence({ latitude, longitude }) {
  const [state, setState] = useState(null);
  useEffect(() => {
    setState(null);
    if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return;
    const controller = new AbortController();
    coreApi(`/geography/point?latitude=${latitude}&longitude=${longitude}`, controller.signal)
      .then(value => { if (!controller.signal.aborted) setState(value); })
      .catch(() => { if (!controller.signal.aborted) setState({ error: true }); });
    return () => controller.abort();
  }, [latitude, longitude]);
  if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return null;
  return <section className="prediction-analysis" aria-label="Location evidence">
    <h3>About this location</h3>
    {!state ? <p className="pa-note">Checking mapped evidence…</p>
      : state.error ? <p className="pa-note">Location evidence could not be loaded.</p>
      : <>
        <p className="pa-note">{state.explanation}</p>
        {state.nearest_existing?.[0] && <p className="pa-note">Nearest mapped monitor: {state.nearest_existing[0].name}, {number(state.nearest_existing[0].distance_m / 1000)} km away. Its location alone does not establish current operation.</p>}
        {!!state.restrictions?.length && <p className="pa-notice">Mapped installation restrictions: {state.restrictions.join(', ')}.</p>}
        {!!state.proposed_restrictions?.length && <p className="pa-note">Proposed restrictions requiring review: {state.proposed_restrictions.join(', ')}.</p>}
        <p className="pa-note">{state.analysis_allowed ? 'Pollution analysis is allowed by the mapped land screen.' : 'Outside the mapped analysis land area; do not use this point as a land-based recommendation.'} No sensor installation is approved by this check.</p>
        {!!state.incomplete_layers?.length && <p className="pa-note">Coverage still requires review: {state.incomplete_layers.join(', ')}.</p>}
        <details><summary>Source dates and remaining checks</summary>
          {(state.sources || []).map(source => <p className="pa-note" key={source.snapshot_id}>{source.layer}: downloaded {ist(source.source_retrieved_at_utc)} IST; {source.source_time_utc ? `source snapshot ${ist(source.source_time_utc)} IST` : 'source observation date not supplied'}.</p>)}
          <p className="pa-note">OpenStreetMap contributors, ODbL. Mapped receptor points and polygons may overlap; counts are not unique facilities. Planned and unlocated monitors, ownership, airflow, inlet height and road setbacks still need verification.</p>
        </details>
      </>}
  </section>;
}
