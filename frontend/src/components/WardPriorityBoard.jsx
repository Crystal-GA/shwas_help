import React, {useMemo, useState} from 'react';
import './WardPriorityBoard.css';
import {getAQIColorSmooth} from '../utils/aqi';
import {buildBoard, summarize, filterAndSort, toCsv, TIERS} from '../utils/wardPriority';

const TIER_FILTERS = [['all', 'All wards'], ['act', 'Act now'], ['watch', 'Watch'], ['routine', 'Routine']];
const SORTS = [['score', 'Exposure'], ['aqi', 'AQI'], ['population', 'Population'], ['name', 'Ward']];
const compact = n => new Intl.NumberFormat('en-IN', {notation: 'compact', maximumFractionDigits: 1}).format(n);

function download(rows) {
  const blob = new Blob([toCsv(rows)], {type: 'text/csv;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `shwas-ward-priority-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Summary({summary, lastUpdated}) {
  const cards = [
    ['Act now', summary.act, 'wards above AQI 200 or high exposure', 'act'],
    ['Watch', summary.watch, 'wards in the AQI 101–200 range', 'watch'],
    ['People above AQI 200', compact(summary.exposedAbove200), 'living in the wards marked Act now', 'info'],
    ['Measured wards', `${summary.measured}/${summary.total}`, 'the rest are modelled estimates', 'info'],
  ];
  return (
    <div className="wpb-summary" role="list">
      {cards.map(([label, value, note, kind]) => (
        <div key={label} role="listitem" className={`wpb-card wpb-card--${kind}`}>
          <small>{label}</small><strong>{value}</strong><span>{note}</span>
        </div>
      ))}
      {lastUpdated && <p className="wpb-asof">Data as of {new Date(lastUpdated).toLocaleString('en-IN', {timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'})} IST</p>}
    </div>
  );
}

function Row({row, rank, open, onToggle}) {
  const id = `wpb-detail-${String(row.id).replace(/\W/g, '_')}`;
  return (
    <>
      <tr className={`wpb-row wpb-row--${row.tier}`}>
        <td className="wpb-rank">{rank}</td>
        <th scope="row"><button type="button" className="wpb-expand" aria-expanded={open} aria-controls={id} onClick={onToggle}>{row.name}</button></th>
        <td>
          {row.aqi == null ? <span className="wpb-muted">—</span>
            : <span className="wpb-aqi" style={{background: getAQIColorSmooth(row.aqi)}}>{row.aqi}</span>}
        </td>
        <td className="wpb-num">{row.population ? compact(row.population) : '—'}</td>
        <td>
          <div className="wpb-bar" aria-label={row.score == null ? 'No score' : `Exposure score ${row.score} of 100`}>
            <i style={{width: `${row.score ?? 0}%`}} />
          </div>
          <span className="wpb-muted">{row.score ?? '—'}</span>
        </td>
        <td>{row.driver ?? <span className="wpb-muted">Not identified</span>}</td>
        <td><span className={`wpb-pill wpb-pill--${row.tier}`}>{TIERS[row.tier].label}</span></td>
      </tr>
      {open && (
        <tr id={id} className="wpb-detail">
          <td />
          <td colSpan={6}>
            <div className="wpb-detail__grid">
              <div>
                <h3>Suggested checks</h3>
                <ul>{row.actions.map(a => <li key={a}>{a}</li>)}</ul>
                <p className="wpb-muted">Prompts for an officer to verify on site. They are not confirmed pollution sources.</p>
              </div>
              <div>
                <h3>Data basis</h3>
                <p>{row.basis}{row.ageHours != null && ` · ${row.ageHours < 1 ? 'within the last hour' : `${Math.floor(row.ageHours)} h old`}`}</p>
                <p className="wpb-muted">{row.category ?? 'No category'}</p>
              </div>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

export default function WardPriorityBoard({wards = [], stations = [], lastUpdated = null, loading = false}) {
  const [tier, setTier] = useState('all');
  const [sort, setSort] = useState('score');
  const [query, setQuery] = useState('');
  const [openId, setOpenId] = useState(null);

  const board = useMemo(() => buildBoard(wards, stations), [wards, stations]);
  const summary = useMemo(() => summarize(board), [board]);
  const rows = useMemo(() => filterAndSort(board, {tier, query, sort}), [board, tier, query, sort]);

  return (
    <main className="wpb" aria-labelledby="wpb-title">
      <header className="wpb-head">
        <div>
          <h1 id="wpb-title">Ward priority</h1>
          <p>Wards ranked by how many people are exposed to how much pollution. Start at the top.</p>
        </div>
        <button type="button" className="wpb-export" disabled={!rows.length} onClick={() => download(rows)}>Download CSV</button>
      </header>

      {loading && !board.length ? <div className="wpb-skeleton" aria-busy="true" /> : (
        <>
          <Summary summary={summary} lastUpdated={lastUpdated} />
          <div className="wpb-controls">
            <div role="group" aria-label="Filter by priority" className="wpb-chips">
              {TIER_FILTERS.map(([key, label]) => (
                <button key={key} type="button" aria-pressed={tier === key} onClick={() => setTier(key)}>{label}</button>
              ))}
            </div>
            <label className="wpb-search">Search ward
              <input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="e.g. K/E" />
            </label>
            <label className="wpb-sort">Sort by
              <select value={sort} onChange={e => setSort(e.target.value)}>
                {SORTS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
              </select>
            </label>
          </div>

          {!board.length ? (
            <p className="wpb-empty">Ward data is not available yet. Check the connection banner and try again.</p>
          ) : !rows.length ? (
            <p className="wpb-empty">No wards match this filter.</p>
          ) : (
            <div className="wpb-scroll">
              <table className="wpb-table">
                <caption className="wpb-sr">Wards ranked by exposure</caption>
                <thead><tr><th>#</th><th>Ward</th><th>AQI</th><th>People</th><th>Exposure</th><th>Likely driver</th><th>Priority</th></tr></thead>
                <tbody>
                  {rows.map((r, i) => (
                    <Row key={r.id} row={r} rank={i + 1} open={openId === r.id} onToggle={() => setOpenId(openId === r.id ? null : r.id)} />
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="wpb-foot">Exposure = AQI × population, scaled so the highest ward is 100. Likely driver is the dominant pollutant of stations inside the ward.</p>
        </>
      )}
    </main>
  );
}
