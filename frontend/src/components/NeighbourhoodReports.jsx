import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import './NeighbourhoodReports.css';
import {agoText} from '../utils/liveStatus';
import {CATEGORIES, STATUS_LABELS, compressImage, createReport, flagReport, listReports, photoUrl, supportReport} from '../utils/community';

const CAT = Object.fromEntries(CATEGORIES.map(c => [c.key, c]));
const MAX_PHOTOS = 3;

function Form({wards, defaultWard, onDone, onCancel}) {
  const [category, setCategory] = useState('');
  const [ward, setWard] = useState(defaultWard ?? '');
  const [description, setDescription] = useState('');
  const [photos, setPhotos] = useState([]);
  const [coords, setCoords] = useState(null);
  const [locating, setLocating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const fileRef = useRef(null);
  const urlsRef = useRef([]);
  useEffect(() => () => urlsRef.current.forEach(u => URL.revokeObjectURL(u)), []);

  const addFiles = async list => {
    const picked = [...list].filter(f => f.type.startsWith('image/')).slice(0, MAX_PHOTOS - photos.length);
    const prepared = await Promise.all(picked.map(async f => {
      const file = await compressImage(f);
      const url = URL.createObjectURL(file); urlsRef.current.push(url);
      return {file, url};
    }));
    setPhotos(p => [...p, ...prepared]);
  };
  const locate = () => {
    if (!navigator.geolocation) return setError('This browser cannot share a location.');
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      pos => { setCoords({lat: +pos.coords.latitude.toFixed(5), lon: +pos.coords.longitude.toFixed(5)}); setLocating(false); setError(''); },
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
      form.set('category', category); form.set('description', description.trim());
      if (ward) form.set('ward', ward);
      if (coords) { form.set('lat', coords.lat); form.set('lon', coords.lon); }
      photos.forEach(p => form.append('photos', p.file));
      onDone(await createReport(form));
    } catch (err) {
      setError(err.message === 'Failed to fetch' ? 'Could not reach the server. Your text is kept; try again.' : err.message);
    } finally { setBusy(false); }
  };

  return (
    <form className="nr-form" onSubmit={submit} aria-label="Report a problem in your neighbourhood">
      <fieldset>
        <legend>What are you seeing?</legend>
        <div className="nr-cats">
          {CATEGORIES.map(c => (
            <button key={c.key} type="button" aria-pressed={category === c.key} onClick={() => setCategory(c.key)}>
              <span aria-hidden="true">{c.icon}</span>{c.label}
            </button>
          ))}
        </div>
      </fieldset>
      <label>Ward
        <select value={ward} onChange={e => setWard(e.target.value)}>
          <option value="">Not sure / skip</option>
          {wards.map(w => <option key={w.ward_id} value={w.ward_id}>{w.ward_name ?? w.ward_id}</option>)}
        </select>
      </label>
      <label>What is happening?
        <textarea rows={3} maxLength={1000} value={description} onChange={e => setDescription(e.target.value)} placeholder="Where exactly, since when, how bad?" />
        <small className={description.trim().length < 10 ? 'nr-warn' : ''}>{description.trim().length < 10 ? `${10 - description.trim().length} more characters needed` : `${description.length}/1000`}</small>
      </label>
      <div className="nr-row">
        {photos.map((p, i) => (
          <div key={p.url} className="nr-thumb">
            <img src={p.url} alt={`Selected photo ${i + 1}`} />
            <button type="button" aria-label={`Remove photo ${i + 1}`} onClick={() => setPhotos(l => l.filter(x => x !== p))}>×</button>
          </div>
        ))}
        {photos.length < MAX_PHOTOS && <button type="button" className="nr-add" onClick={() => fileRef.current?.click()}><span aria-hidden="true">📷</span>Photo</button>}
        <input ref={fileRef} type="file" accept="image/*" multiple hidden onChange={e => { addFiles(e.target.files); e.target.value = ''; }} />
        <button type="button" className="nr-add nr-add--loc" onClick={locate} disabled={locating}><span aria-hidden="true">📍</span>{locating ? 'Finding…' : coords ? 'Added' : 'My spot'}</button>
      </div>
      <p className="nr-fine">Photos are resized and stripped of hidden location data. No name or phone number is collected.</p>
      {error && <p className="nr-error" role="alert">{error}</p>}
      <div className="nr-actions">
        <button type="submit" className="nr-primary" disabled={!valid || busy}>{busy ? 'Sending…' : 'Send report'}</button>
        <button type="button" className="nr-text" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

function Item({r, now, onSupport, onFlag, onPhoto}) {
  const c = CAT[r.category] ?? CAT.other;
  return (
    <li className="nr-item">
      {r.photos[0]
        ? <button type="button" className="nr-item__img" onClick={() => onPhoto(r.photos)} aria-label="Open photos"><img src={photoUrl(r.photos[0])} alt="" loading="lazy" />{r.photos.length > 1 && <b>+{r.photos.length - 1}</b>}</button>
        : <span className="nr-item__icon" aria-hidden="true">{c.icon}</span>}
      <div className="nr-item__main">
        <div className="nr-item__top"><b>{c.label}</b><span className={`nr-st nr-st--${r.status}`}>{STATUS_LABELS[r.status]}</span></div>
        <p>{r.description}</p>
        <div className="nr-item__meta">
          <span>{r.ward ? `Ward ${r.ward} · ` : ''}{agoText((now - Date.parse(r.created_utc)) / 3600000)}</span>
          <span><button type="button" onClick={() => onSupport(r.id)} aria-label={`Me too, ${r.support} so far`}>👍 {r.support}</button><button type="button" className="nr-text" onClick={() => onFlag(r.id)}>Report abuse</button></span>
        </div>
      </div>
    </li>
  );
}

/** Reports from local people, shown in the left panel next to the map. */
export default function NeighbourhoodReports({wards = [], selectedWard = null}) {
  const [reports, setReports] = useState(null);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const [scope, setScope] = useState('ward');      // 'ward' | 'all'
  const [expanded, setExpanded] = useState(false);
  const [photoSet, setPhotoSet] = useState(null);
  const [notice, setNotice] = useState('');
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(async () => {
    try { setReports(await listReports({limit: 40})); setError(''); }
    catch (e) { setError(e.message === 'Failed to fetch' ? 'Reports are unavailable while the backend is offline.' : e.message); setReports(p => p ?? []); }
  }, []);
  useEffect(() => {
    load();
    const id = setInterval(() => { setNow(Date.now()); if (!document.hidden) load(); }, 30000);
    return () => clearInterval(id);
  }, [load]);
  useEffect(() => {
    if (!photoSet) return undefined;
    const onKey = e => { if (e.key === 'Escape') setPhotoSet(null); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [photoSet]);

  const local = useMemo(() => (reports ?? []).filter(r => selectedWard && r.ward === selectedWard), [reports, selectedWard]);
  const useLocal = selectedWard && scope === 'ward';
  const list = useLocal ? local : (reports ?? []);
  const visible = expanded ? list : list.slice(0, 3);

  const respond = async (fn, id, text) => {
    try {
      const updated = await fn(id);
      setReports(l => (updated.status === 'rejected' ? l.filter(r => r.id !== id) : l.map(r => (r.id === id ? updated : r))));
      setNotice(text);
    } catch (e) { setNotice(e.message); }
    setTimeout(() => setNotice(''), 3500);
  };

  return (
    <section className="nr" aria-labelledby="nr-title">
      <header className="nr-head">
        <div>
          <h2 id="nr-title">Neighbourhood reports</h2>
          <p>From local people. Not verified measurements.</p>
        </div>
        {!open && <button type="button" className="nr-primary nr-primary--sm" onClick={() => setOpen(true)}>＋ Report</button>}
      </header>

      {open && <Form wards={wards} defaultWard={selectedWard ?? ''} onCancel={() => setOpen(false)}
        onDone={r => { setReports(l => [r, ...(l ?? [])]); setOpen(false); setNotice('Thank you. Your neighbours can now see this.'); setTimeout(() => setNotice(''), 5000); load(); }} />}

      {selectedWard && (
        <div className="nr-seg" role="group" aria-label="Which reports">
          <button type="button" aria-pressed={scope === 'ward'} onClick={() => setScope('ward')}>Ward {selectedWard}</button>
          <button type="button" aria-pressed={scope === 'all'} onClick={() => setScope('all')}>All Mumbai</button>
        </div>
      )}
      {notice && <p className="nr-ok" role="status">{notice}</p>}
      {error && <p className="nr-error" role="alert">{error} <button type="button" className="nr-text" onClick={load}>Retry</button></p>}

      {reports === null ? <div className="nr-skel" aria-busy="true" /> : list.length === 0 ? (
        <div className="nr-empty">
          <span aria-hidden="true">🌤️</span>
          <p>{useLocal ? `No reports yet in ward ${selectedWard}.` : 'No reports yet.'} See smoke, dust or burning? Be the first to report it.</p>
        </div>
      ) : (
        <>
          <ul className="nr-list">{visible.map(r => <Item key={r.id} r={r} now={now} onSupport={id => respond(supportReport, id, 'Thanks, your support was added.')} onFlag={id => respond(flagReport, id, 'Thanks, we will review it.')} onPhoto={setPhotoSet} />)}</ul>
          {list.length > 3 && <button type="button" className="nr-more" onClick={() => setExpanded(v => !v)}>{expanded ? 'Show fewer' : `Show all ${list.length}`}</button>}
        </>
      )}

      {photoSet && (
        <div className="nr-lightbox" role="dialog" aria-modal="true" aria-label="Report photos" onClick={() => setPhotoSet(null)}>
          <button type="button" className="nr-lightbox__x" aria-label="Close photos">×</button>
          <div onClick={e => e.stopPropagation()}>{photoSet.map(p => <img key={p} src={photoUrl(p)} alt="Community report" />)}</div>
        </div>
      )}
    </section>
  );
}