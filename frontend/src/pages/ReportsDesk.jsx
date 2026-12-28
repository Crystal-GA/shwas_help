import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {EthPage, Icon, Rise, Brush, Skeleton, Notice} from '../components/ui/ui';
import {deskCheck, deskList, deskAct, responseStats, fmtAge, ageBand} from '../utils/features';
import {photoUrl, compressImage, deskPhoto} from '../utils/community';
import {useDialog} from '../hooks/useDialog';

const TOKEN_KEY = 'shwas_desk_token';
const TARGET = {open: 24, acknowledged: 72}; // display targets in hours, not backend rules
const TABS = [['todo', 'Needs attention'], ['open', 'New'], ['acknowledged', 'Acknowledged'], ['resolved', 'Fixed'], ['rejected', 'Rejected']];
const BAND = {calm: '#3E9C78', warm: '#D9A21F', late: '#C4483F'};

function AgeRing({r}) {
  const done = r.status === 'resolved' || r.status === 'rejected';
  const target = TARGET[r.status] ?? 72, hours = r.age_hours;
  const band = done ? 'calm' : ageBand(hours, target);
  const C = 2 * Math.PI * 29;
  return (
    <div className="rd-age" title={done ? '' : `Target: ${r.status === 'open' ? 'acknowledge' : 'fix'} within ${target} hours`}>
      <div className="rd-ring"><svg width="70" height="70" viewBox="0 0 70 70"><circle className="t" cx="35" cy="35" r="29"/>
        <circle className="f" cx="35" cy="35" r="29" stroke={BAND[band]} strokeDasharray={C} strokeDashoffset={done ? 0 : C * (1 - Math.min(1, hours / target))}/></svg>
        <b>{done ? <Icon name="check" size={22}/> : fmtAge(hours)}</b></div>
      <span>{r.status === 'resolved' ? `fixed in ${fmtAge(r.hours_to_resolve)}` : r.status === 'rejected' ? 'closed' : r.status === 'open' ? 'waiting for a reply' : 'being fixed'}</span>
    </div>
  );
}

function DeskPhoto({src, token, alt, ...props}) {
  const [image, setImage] = useState(null);
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl;
    deskPhoto(src, token, controller.signal).then(blob => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setImage({src, token, url: objectUrl});
    }).catch(() => {});
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [src, token]);
  return <img {...props} src={image?.src === src && image.token === token ? image.url : undefined} alt={alt}/>;
}

function BeforeAfter({before, after, token}) {
  const [p, setP] = useState(50);
  return (
    <div className="rd-ba" style={{'--p': `${p}%`}}><DeskPhoto src={before} token={token} alt="Before the fix"/><DeskPhoto className="a" src={after} token={token} alt="After the fix"/><i/>
      <span style={{left: 8}}>Before</span><span style={{right: 8}}>After</span>
      <input type="range" min="0" max="100" value={p} aria-label="Compare before and after" onChange={e => setP(+e.target.value)}/></div>
  );
}

function ResolveDialog({report, onClose, onSave, busy}) {
  const [file, setFile] = useState(null), [preview, setPreview] = useState(''), [note, setNote] = useState(''), [over, setOver] = useState(false), [err, setErr] = useState('');
  const input = useRef(null);
  const dialog = useRef(null);
  useDialog(dialog, true, onClose);
  const pick = async f => {
    if (!f) return;
    if (!/^image\//.test(f.type)) return setErr('Please choose a photo.');
    setErr(''); try { const c = await compressImage(f); setFile(c); setPreview(URL.createObjectURL(c)); } catch { setErr('That photo could not be read.'); }
  };
  useEffect(() => () => preview && URL.revokeObjectURL(preview), [preview]);
  return (
    <div className="rd-modal" onClick={onClose}>
      <div ref={dialog} tabIndex={-1} className="rd-dialog" role="dialog" aria-modal="true" aria-labelledby="rd-t" onClick={e => e.stopPropagation()}>
        <h2 id="rd-t" className="eth-h2">Mark as fixed</h2><p className="eth-small" style={{margin: 0}}>{report.category_label} · {report.description.slice(0, 90)}</p>
        <div className="rd-drop" data-over={over} onClick={() => input.current?.click()} onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={e => { e.preventDefault(); setOver(false); pick(e.dataTransfer.files[0]); }} role="button" tabIndex={0} onKeyDown={e => e.key === 'Enter' && input.current?.click()}>
          {preview ? <img src={preview} alt="The fixed site"/> : <span><Icon name="camera" size={30}/><br/>Add a photo of the fixed site<br/><small>Drop it here, or tap to choose or take one</small></span>}
        </div>
        <input ref={input} type="file" accept="image/*" capture="environment" hidden onChange={e => pick(e.target.files[0])}/>
        <label className="eth-field">What was done? <span className="eth-small">(shown publicly)</span><textarea rows="3" maxLength={500} value={note} onChange={e => setNote(e.target.value)} placeholder="Pile cleared, site fenced off, fine issued…"/></label>
        {err && <Notice tone="error">{err}</Notice>}
        <div className="as-row"><button className="eth-btn" disabled={busy} onClick={() => onSave(note, file)}>{busy ? 'Saving…' : 'Mark as fixed'}</button><button className="eth-btn eth-btn--ghost" onClick={onClose}>Cancel</button></div>
        {!file && <p className="eth-small" style={{margin: 0}}>A photo is optional, but it is what makes the fix believable.</p>}
      </div>
    </div>
  );
}

export default function ReportsDesk() {
  const [token, setToken] = useState(() => { try { return sessionStorage.getItem(TOKEN_KEY) ?? ''; } catch { return ''; } });
  const [authed, setAuthed] = useState(false);
  const [input, setInput] = useState('');
  const [rows, setRows] = useState([]);
  const [stats, setStats] = useState(null);
  const [tab, setTab] = useState('todo');
  const [state, setState] = useState({loading: false, error: ''});
  const [resolving, setResolving] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const [toast, setToast] = useState('');
  const [light, setLight] = useState('');
  const [, tick] = useState(0);
  const loadVersion = useRef(0);

  const say = m => { setToast(m); setTimeout(() => setToast(''), 2600); };
  const lock = useCallback(msg => { loadVersion.current++; try { sessionStorage.removeItem(TOKEN_KEY); } catch { /* */ } setToken(''); setAuthed(false); setRows([]); setStats(null); setResolving(null); setLight(''); setState({loading: false, error: msg ?? ''}); }, []);
  const load = useCallback(async t => {
    const version = ++loadVersion.current;
    setState({loading: true, error: ''});
    try { const [list, st] = await Promise.all([deskList(t), responseStats().catch(() => null)]); if (version !== loadVersion.current) return; setRows(list); setStats(st); setAuthed(true); setState({loading: false, error: ''}); }
    catch (e) { if (version !== loadVersion.current) return; if (e.status === 403) lock('That password was not accepted.'); else setState({loading: false, error: e.message}); }
  }, [lock]);

  useEffect(() => { if (token && !authed) load(token); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { const id = setInterval(() => tick(n => n + 1), 30000); return () => clearInterval(id); }, []);

  const enter = async e => {
    e.preventDefault(); setState({loading: true, error: ''});
    try { await deskCheck(input.trim()); try { sessionStorage.setItem(TOKEN_KEY, input.trim()); } catch { /* */ } setToken(input.trim()); setInput(''); await load(input.trim()); }
    catch (err) { setState({loading: false, error: err.status === 403 ? 'That password was not accepted.' : err.message}); }
  };
  const act = async (r, action, form, okMsg) => {
    setBusyId(r.id);
    try { const updated = await deskAct(token, r.id, action, form); setRows(list => list.map(x => (x.id === r.id ? {...x, ...updated} : x))); say(okMsg); responseStats().then(setStats).catch(() => {}); setResolving(null); }
    catch (e) { if (e.status === 403) lock('Your session ended. Please sign in again.'); else say(e.message); }
    finally { setBusyId(null); setConfirm(null); }
  };
  const resolve = (note, file) => { const f = new FormData(); if (note.trim()) f.append('note', note.trim()); if (file) f.append('fixed_photo', file, 'fixed.jpg'); act(resolving, 'resolve', f, 'Marked as fixed. Thank you.'); };

  const counts = useMemo(() => ({todo: rows.filter(r => r.status === 'open' || r.status === 'acknowledged').length, ...Object.fromEntries(['open', 'acknowledged', 'resolved', 'rejected'].map(s => [s, rows.filter(r => r.status === s).length]))}), [rows]);
  const shown = rows.filter(r => (tab === 'todo' ? r.status === 'open' || r.status === 'acknowledged' : r.status === tab));

  if (!authed) return (
    <EthPage><Rise className="rd-gate"><span className="eth-eyebrow" style={{justifyContent: 'center'}}>Reports desk</span>
      <h1 className="eth-h1" style={{fontSize: 36, margin: '4px auto'}}>For the people who <em>fix things</em></h1>
      <p className="eth-lead" style={{margin: '0 auto', fontSize: 15}}>Enter the desk password to acknowledge reports and show what was fixed.</p>
      <form onSubmit={enter} style={{display: 'grid', gap: 12, textAlign: 'left'}}><label className="eth-field">Desk password<input type="password" autoComplete="current-password" value={input} onChange={e => setInput(e.target.value)} required/></label>
        {state.error && <Notice tone="error">{state.error}</Notice>}<button className="eth-btn" disabled={state.loading || !input.trim()}>{state.loading ? 'Checking…' : 'Open the desk'}</button></form></Rise></EthPage>
  );

  return (
    <EthPage>
      <Rise><span className="eth-eyebrow">Reports desk</span><h1 className="eth-h1">Every report, <em><Brush>answered</Brush></em></h1>
        <p className="eth-lead">The ring shows how long each report has waited. It fills toward {TARGET.open} hours to first reply, then {TARGET.acknowledged} hours to a fix.</p></Rise>
      <Rise i={1} className="rd-stats">
        <div className="eth-card"><b>{counts.todo}</b><span>need attention</span></div>
        <div className="eth-card"><b>{stats?.median_hours_to_acknowledge != null ? fmtAge(stats.median_hours_to_acknowledge) : '—'}</b><span>typical time to first reply</span></div>
        <div className="eth-card"><b>{stats?.median_hours_to_resolve != null ? fmtAge(stats.median_hours_to_resolve) : '—'}</b><span>typical time to a fix</span></div>
        <div className="eth-card"><b>{counts.resolved}</b><span>fixed so far</span></div></Rise>
      <div className="rd-tabs" role="tablist">{TABS.map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} className="eth-chip" aria-pressed={tab === k} onClick={() => setTab(k)}>{l} · {counts[k]}</button>)}
        <span style={{flex: 1}}/><button className="eth-chip" onClick={() => load(token)}>Refresh</button><button className="eth-chip" onClick={() => lock()}>Lock</button></div>
      {state.loading && !rows.length && <Skeleton lines={4}/>}{state.error && <Notice tone="error">{state.error}</Notice>}
      <div className="rd-list">
        {!shown.length && !state.loading && <Notice>{tab === 'todo' ? 'Nothing is waiting. Lovely.' : 'Nothing here yet.'}</Notice>}
        {shown.map((r, i) => (
          <Rise key={r.id} i={Math.min(i, 6)} className="eth-card rd-card">
            <button className="rd-thumb" onClick={() => r.photos[0] && setLight(photoUrl(r.photos[0]))} aria-label={r.photos[0] ? 'Enlarge photo' : 'No photo'} disabled={!r.photos[0]}>{r.photos[0] ? <DeskPhoto token={token} src={photoUrl(r.photos[0])} alt="" loading="lazy"/> : 'No photo'}</button>
            <div>
              <div className="rd-meta"><b>{r.category_label}</b>{r.ward && <span>ward {r.ward}</span>}<span>#{r.id}</span>{r.support > 0 && <span>{r.support} neighbour{r.support > 1 ? 's' : ''} agree</span>}{r.hidden && <span style={{color: '#b5532a'}}>hidden from public ({r.flags} flags)</span>}</div>
              <p className="rd-desc">{r.description}</p>
              {r.status === 'resolved' && <div className="rd-fixed">Fixed{r.resolution_note ? `: ${r.resolution_note}` : ''}</div>}
              {r.status === 'resolved' && r.fixed_photo && r.photos[0] && <BeforeAfter token={token} before={photoUrl(r.photos[0])} after={photoUrl(r.fixed_photo)}/>}
              {(r.status === 'open' || r.status === 'acknowledged') && <div className="rd-acts">
                {r.status === 'open' && <button className="eth-btn eth-btn--sm" disabled={busyId === r.id} onClick={() => act(r, 'acknowledge', null, 'Acknowledged. The clock for a fix is running.')}><Icon name="check" size={15}/>Acknowledge</button>}
                <button className="eth-btn eth-btn--sm" disabled={busyId === r.id} onClick={() => setResolving(r)}><Icon name="camera" size={15}/>Mark as fixed</button>
                {confirm === r.id ? <button className="eth-btn eth-btn--sm eth-btn--danger" onClick={() => act(r, 'reject', null, 'Closed as not valid.')}>Yes, close it</button>
                  : <button className="eth-btn eth-btn--sm eth-btn--ghost" onClick={() => setConfirm(r.id)}>Not valid</button>}</div>}
            </div>
            <AgeRing r={r}/>
          </Rise>))}
      </div>
      {resolving && <ResolveDialog report={resolving} busy={busyId === resolving.id} onClose={() => setResolving(null)} onSave={resolve}/>}
      {light && <div className="rd-light" onClick={() => setLight('')} role="presentation"><DeskPhoto token={token} src={light} alt="Report"/></div>}
      {toast && <div className="rd-toast" role="status">{toast}</div>}
    </EthPage>
  );
}
