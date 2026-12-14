import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import './CommunityReports.css';
import Donut from './charts/Donut';
import CountUp from './charts/CountUp';
import {getAQIColorSmooth} from '../utils/aqi';
import {agoText} from '../utils/liveStatus';
import {CATEGORIES, STATUS_LABELS, compressImage, createReport, flagReport, getSummary, listReports, photoUrl, supportReport} from '../utils/community';

const CAT = Object.fromEntries(CATEGORIES.map(c => [c.key, c]));
const CAT_COLORS = ['#c4483f', '#8a5a3c', '#d4a02f', '#4b6a8a', '#6b4b8a', '#3e9c78', '#87958f'];
const MAX_PHOTOS = 3;

function ReportForm({wards, onCreated}) {
  const [category, setCategory] = useState('');
  const [ward, setWard] = useState('');
  const [description, setDescription] = useState('');
  const [photos, setPhotos] = useState([]);           // [{file, url}]
  const [coords, setCoords] = useState(null);
  const [locating, setLocating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);
  const fileRef = useRef(null);

  useEffect(() => () => photos.forEach(p => URL.revokeObjectURL(p.url)), []); // eslint-disable-line react-hooks/exhaustive-deps

  const addFiles = async list => {
    const room = MAX_PHOTOS - photos.length;
    const picked = [...list].filter(f => f.type.startsWith('image/')).slice(0, room);
    const prepared = await Promise.all(picked.map(async f => { const file = await compressImage(f); return {file, url: URL.createObjectURL(file)}; }));
    setPhotos(p => [...p, ...prepared]);
  };
  const locate = () => {
    if (!navigator.geolocation) return setError('This browser cannot share a location.');
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      pos => { setCoords({lat: +pos.coords.latitude.toFixed(5), lon: +pos.coords.longitude.toFixed(5)}); setLocating(false); },
      () => { setLocating(false); setError('Location permission was denied. You can still pick a ward.'); },
      {enableHighAccuracy: true, timeout: 10000},
    );
  };
  const valid = category && description.trim().length >= 10;
  const submit = async e => {
    e.preventDefault();
    if (!valid || busy) return;
    setBusy(true); setError('');
    try {
      const form = new FormData();
      form.set('category', category);
      form.set('description', description.trim());
      if (ward) form.set('ward', ward);
      if (coords) { form.set('lat', coords.lat); form.set('lon', coords.lon); }
      photos.forEach(p => form.append('photos', p.file));
      const created = await createReport(form);
      onCreated(created);
      setDone(true);
      photos.forEach(p => URL.revokeObjectURL(p.url));
      setCategory(''); setWard(''); setDescription(''); setPhotos([]); setCoords(null);
      setTimeout(() => setDone(false), 6000);
    } catch (err) {
      setError(err.message || 'Could not send the report. Your details are kept; try again.');
    } finally { setBusy(false); }
  };

  return (
    <form className="cr-card cr-form" onSubmit={submit} aria-labelledby="cr-form-title">
      <h2 id="cr-form-title">Report a problem</h2>
      <fieldset>
        <legend>What are you seeing?</legend>
        <div className="cr-cats">
          {CATEGORIES.map(c => (
            <button key={c.key} type="button" className="cr-cat" aria-pressed={category === c.key} onClick={() => setCategory(c.key)}>
              <span aria-hidden="true">{c.icon}</span>{c.label}
            </button>
          ))}
        </div>
      </fieldset>
      <label className="cr-field">Ward
        <select value={ward} onChange={e => setWard(e.target.value)}>
          <option value="">Not sure / skip</option>
          {wards.map(w => <option key={w.ward_id} value={w.ward_id}>{w.ward_name ?? w.ward_id}</option>)}
        </select>
      </label>
      <label className="cr-field">What is happening?
        <textarea rows={4} maxLength={1000} value={description} onChange={e => setDescription(e.target.value)} placeholder="Where exactly, since when, how bad. For example: waste burning behind the market every evening after 7 PM." />
        <small className={description.trim().length < 10 ? 'cr-hint cr-hint--warn' : 'cr-hint'}>{description.trim().length < 10 ? `${10 - description.trim().length} more characters needed` : `${description.length}/1000`}</small>
      </label>
      <div className="cr-field">
        <span>Photos <small>(optional, up to {MAX_PHOTOS})</small></span>
        <div className="cr-photos">
          {photos.map((p, i) => (
            <div key={p.url} className="cr-thumb">
              <img src={p.url} alt={`Selected photo ${i + 1}`} />
              <button type="button" aria-label={`Remove photo ${i + 1}`} onClick={() => { URL.revokeObjectURL(p.url); setPhotos(list => list.filter(x => x !== p)); }}>×</button>
            </div>
          ))}
          {photos.length < MAX_PHOTOS && (
            <button type="button" className="cr-add" onClick={() => fileRef.current?.click()}
              onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); addFiles(e.dataTransfer.files); }}>
              <span aria-hidden="true">📷</span>Add photo
            </button>
          )}
          <input ref={fileRef} type="file" accept="image/*" multiple hidden onChange={e => { addFiles(e.target.files); e.target.value = ''; }} />
        </div>
        <small className="cr-hint">Photos are resized and their hidden location data is removed before they are stored.</small>
      </div>
      <div className="cr-loc">
        <button type="button" className="cr-ghost" onClick={locate} disabled={locating}>{locating ? 'Finding you…' : coords ? '📍 Location added' : '📍 Use my location'}</button>
        {coords && <><span className="cr-chip">{coords.lat}, {coords.lon}</span><button type="button" className="cr-link" onClick={() => setCoords(null)}>Remove</button></>}
      </div>
      {error && <p className="cr-error" role="alert">{error}</p>}
      {done && <p className="cr-ok" role="status">Thank you. Your report is now visible to your neighbours.</p>}
      <button type="submit" className="cr-submit" disabled={!valid || busy}>{busy ? 'Sending…' : 'Submit report'}</button>
      <p className="cr-fine">No name or phone number is collected. Reports are community observations, not verified measurements.</p>
    </form>
  );
}

function ReportCard({report, aqi, now, onSupport, onFlag, onOpenPhoto}) {
  const c = CAT[report.category] ?? CAT.other;
  const hours = (now - Date.parse(report.created_utc)) / 3600000;
  return (
    <article className="cr-card cr-item">
      {report.photos[0] && (
        <button type="button" className="cr-item__photo" onClick={() => onOpenPhoto(report.photos)} aria-label={`Open ${report.photos.length} photo${report.photos.length > 1 ? 's' : ''}`}>
          <img src={photoUrl(report.photos[0])} alt="" loading="lazy" />
          {report.photos.length > 1 && <span>+{report.photos.length - 1}</span>}
        </button>
      )}
      <div className="cr-item__body">
        <header>
          <span className="cr-pill">{c.icon} {c.label}</span>
          <span className={`cr-status cr-status--${report.status}`}>{STATUS_LABELS[report.status]}</span>
        </header>
        <p>{report.description}</p>
        <footer>
          <span>{report.ward ? `Ward ${report.ward}` : 'Ward not given'}{Number.isFinite(aqi) && <b className="cr-aqi" style={{background: getAQIColorSmooth(aqi)}} title="Current ward AQI">AQI {Math.round(aqi)}</b>}</span>
          <span>{agoText(hours)}</span>
        </footer>
        <div className="cr-actions">
          <button type="button" onClick={() => onSupport(report.id)}>👍 Me too · {report.support}</button>
          <button type="button" className="cr-link" onClick={() => onFlag(report.id)}>Report abuse</button>
        </div>
      </div>
    </article>
  );
}

export default function CommunityReports({wards = []}) {
  const [reports, setReports] = useState(null);
  const [summary, setSummary] = useState(null);
  const [filter, setFilter] = useState('all');
  const [error, setError] = useState('');
  const [photoSet, setPhotoSet] = useState(null);
  const [notice, setNotice] = useState('');
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(async () => {
    try {
      const [r, s] = await Promise.all([listReports({limit: 60}), getSummary()]);
      setReports(r); setSummary(s); setError('');
    } catch (e) {
      setError(e.message === 'Failed to fetch' ? 'The report service is not reachable. Check that the backend is running.' : e.message);
      setReports(prev => prev ?? []);
    }
  }, []);
  useEffect(() => {
    load();
    const timer = setInterval(() => { setNow(Date.now()); if (!document.hidden) load(); }, 30000);
    return () => clearInterval(timer);
  }, [load]);
  useEffect(() => {
    if (!photoSet) return undefined;
    const onKey = e => { if (e.key === 'Escape') setPhotoSet(null); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [photoSet]);

  const respond = async (fn, id, message) => {
    try {
      const updated = await fn(id);
      setReports(list => (updated.status === 'rejected' ? list.filter(r => r.id !== id) : list.map(r => (r.id === id ? updated : r))));
      setNotice(message);
    } catch (e) { setNotice(e.message); }
    setTimeout(() => setNotice(''), 3500);
  };

  const aqiByWard = useMemo(() => Object.fromEntries(wards.map(w => [w.ward_id, w.aqi])), [wards]);
  const shown = (reports ?? []).filter(r => filter === 'all' || r.category === filter);
  const slices = (summary?.by_category ?? []).map((c, i) => ({label: c.label, value: c.count, color: CAT_COLORS[i % CAT_COLORS.length]}));
  const maxDay = Math.max(1, ...(summary?.by_day ?? []).map(d => d.count));

  return (
    <main className="cr" aria-labelledby="cr-title">
      <section className="cr-hero">
        <div>
          <p className="cr-kicker">SHWAS · COMMUNITY</p>
          <h1 id="cr-title">Your street, your air</h1>
          <p>Spot burning, dust or smoke? Add a photo and tell your neighbours and the ward office. The more people report, the faster it gets noticed.</p>
        </div>
        {summary && (
          <div className="cr-stats">
            <div><strong><CountUp value={summary.total_7d} /></strong><span>reports this week</span></div>
            <div><strong><CountUp value={summary.by_status.resolved} /></strong><span>resolved</span></div>
            <div><strong><CountUp value={summary.by_status.acknowledged} /></strong><span>acknowledged</span></div>
          </div>
        )}
      </section>

      <div className="cr-grid">
        <div className="cr-side">
          <ReportForm wards={wards} onCreated={r => { setReports(list => [r, ...(list ?? [])]); load(); }} />
          {summary && summary.total_7d > 0 && (
            <section className="cr-card" aria-label="Reports this week">
              <h2>This week</h2>
              <div className="cr-charts">
                <Donut slices={slices} centre={summary.total_7d} sub="reports" />
                <ul className="cr-legend">{slices.filter(s => s.value).map(s => <li key={s.label}><i style={{background: s.color}} />{s.label} <b>{s.value}</b></li>)}</ul>
              </div>
              <div className="cr-days" role="img" aria-label="Reports per day, last 7 days">
                {summary.by_day.map(d => (
                  <div key={d.day} title={`${d.day}: ${d.count}`}><i style={{height: `${Math.max(4, (d.count / maxDay) * 100)}%`}} /><small>{new Date(d.day).toLocaleDateString('en-IN', {weekday: 'narrow', timeZone: 'UTC'})}</small></div>
                ))}
              </div>
            </section>
          )}
        </div>

        <section className="cr-feed" aria-label="Recent reports">
          <div className="cr-chips" role="group" aria-label="Filter by type">
            <button type="button" aria-pressed={filter === 'all'} onClick={() => setFilter('all')}>All</button>
            {CATEGORIES.map(c => <button key={c.key} type="button" aria-pressed={filter === c.key} onClick={() => setFilter(c.key)}>{c.icon} {c.label}</button>)}
          </div>
          {error && <p className="cr-error" role="alert">{error} <button type="button" className="cr-link" onClick={load}>Try again</button></p>}
          {notice && <p className="cr-ok" role="status">{notice}</p>}
          {reports === null ? <div className="cr-skel" aria-busy="true" /> : shown.length === 0 ? (
            <div className="cr-empty"><span aria-hidden="true">🌤️</span><p>{filter === 'all' ? 'No reports yet. Be the first to speak up for your street.' : 'Nothing reported in this category.'}</p></div>
          ) : shown.map(r => (
            <ReportCard key={r.id} report={r} aqi={aqiByWard[r.ward]} now={now}
              onSupport={id => respond(supportReport, id, 'Thanks, your support was added.')}
              onFlag={id => respond(flagReport, id, 'Thanks, we will review this report.')}
              onOpenPhoto={setPhotoSet} />
          ))}
        </section>
      </div>

      {photoSet && (
        <div className="cr-lightbox" role="dialog" aria-modal="true" aria-label="Report photos" onClick={() => setPhotoSet(null)}>
          <button type="button" className="cr-lightbox__x" aria-label="Close photos">×</button>
          <div className="cr-lightbox__row" onClick={e => e.stopPropagation()}>
            {photoSet.map(p => <img key={p} src={photoUrl(p)} alt="Community report" />)}
          </div>
        </div>
      )}
    </main>
  );
}