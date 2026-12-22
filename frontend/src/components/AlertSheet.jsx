import React, {useEffect, useMemo, useRef, useState} from 'react';
import {Icon, Notice} from './ui/ui';
import {getAQIColorSmooth} from '../utils/aqi';
import {loadWardData} from '../data/wardData';
import {ptInFeature} from '../utils/geo';
import {alertOptions, alertPreview, alertSubscribe, alertVerify, alertResend, alertRead, alertUpdate, alertTest, alertStop, store, levelWords, QUIET, quietKey} from '../utils/features';

const LANGS = [['en', 'English'], ['hi', 'हिन्दी'], ['mr', 'मराठी']];
const MIN = 51, MAX = 400;

function CodeBoxes({value, onChange, onDone}) {
  const refs = useRef([]);
  const digits = Array.from({length: 6}, (_, i) => value[i] ?? '');
  const set = (i, d) => {
    const next = digits.map((c, j) => (j === i ? d : c)).join('');
    onChange(next);
    if (d && i < 5) refs.current[i + 1]?.focus();
    if (next.length === 6 && !next.includes(' ')) onDone?.(next);
  };
  return (
    <div className="as-code" onPaste={e => { const t = e.clipboardData.getData('text').replace(/\D/g, '').slice(0, 6); if (t) { e.preventDefault(); onChange(t); if (t.length === 6) onDone?.(t); } }}>
      {digits.map((d, i) => <input key={i} ref={el => (refs.current[i] = el)} inputMode="numeric" autoComplete={i === 0 ? 'one-time-code' : 'off'} maxLength={1} value={d} aria-label={`Digit ${i + 1}`}
        onChange={e => set(i, e.target.value.replace(/\D/g, '').slice(-1))} onKeyDown={e => e.key === 'Backspace' && !d && i > 0 && refs.current[i - 1]?.focus()}/>)}
    </div>
  );
}

export default function AlertSheet({open, onClose, directory = [], currentAqi = {}, initialWard}) {
  const [opts, setOpts] = useState(null);
  const [step, setStep] = useState('form'); // form | code | done
  const [ward, setWard] = useState(initialWard ?? '');
  const [level, setLevel] = useState(201);
  const [lang, setLang] = useState('en');
  const [channel, setChannel] = useState('whatsapp');
  const [phone, setPhone] = useState('');
  const [quiet, setQuiet] = useState('night');
  const [agree, setAgree] = useState(false);
  const [sub, setSub] = useState(null); // {id, token, ...}
  const [code, setCode] = useState('');
  const [devCode, setDevCode] = useState('');
  const [bubble, setBubble] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [info, setInfo] = useState('');
  const [wait, setWait] = useState(0);
  const [whatsappUrl, setWhatsappUrl] = useState('');
  const [locating, setLocating] = useState(false);
  const sheet = useRef(null);

  const wardName = useMemo(() => directory.find(w => w.code === ward)?.display_name || ward || 'your area', [directory, ward]);
  const now = currentAqi[ward];
  const words = levelWords(level);
  const tc = getAQIColorSmooth(level);

  useEffect(() => { if (open) { alertOptions().then(setOpts).catch(() => setOpts({delivery_ready: false, note: 'Alerts are not reachable right now.'})); sheet.current?.focus(); } }, [open]);
  useEffect(() => { if (open && initialWard) setWard(initialWard); }, [open, initialWard]);
  useEffect(() => { // already subscribed on this device?
    if (!open) return;
    const saved = store('shwas_alert_sub');
    if (!saved) return;
    alertRead(saved.id, saved.token).then(s => {
      if (!s.verified) return;
      setSub({...s, token: saved.token}); setWard(s.ward); setLevel(s.threshold); setLang(s.language); setChannel(s.channel); setQuiet(quietKey(s.quiet_start, s.quiet_end)); setStep('done');
    }).catch(error => {
      if(error.status === 404) store('shwas_alert_sub', null);
      else setInfo('Your saved alert is still on this device. Its settings are temporarily unavailable.');
    });
  }, [open]);
  useEffect(() => { // live message preview
    if (!open) return undefined;
    const t = setTimeout(() => alertPreview({ward_name: wardName, language: lang, threshold: level, aqi: Math.max(level, now ?? 0) || undefined}).then(r => setBubble(r.text)).catch(() => setBubble('')), 300);
    return () => clearTimeout(t);
  }, [open, wardName, lang, level, now]);
  useEffect(() => { if (wait <= 0) return undefined; const t = setTimeout(() => setWait(wait - 1), 1000); return () => clearTimeout(t); }, [wait]);
  useEffect(() => { if (!open) return undefined; const k = e => e.key === 'Escape' && onClose(); window.addEventListener('keydown', k); return () => window.removeEventListener('keydown', k); }, [open, onClose]);

  if (!open) return null;
  const run = async fn => { setBusy(true); setErr(''); setInfo(''); try { await fn(); } catch (e) { setErr(e.message); } finally { setBusy(false); } };
  const phoneOk = phone.replace(/\D/g, '').length >= 10;

  const submit = () => run(async () => {
    const [qs, qe] = QUIET[quiet];
    const r = await alertSubscribe({phone, channel, ward, threshold: level, language: lang, quiet_start: qs, quiet_end: qe});
    setSub(r); store('shwas_alert_sub', {id: r.id, token: r.token}); setDevCode(r.dev_code ?? ''); setCode(''); setWait(30); setStep(r.verified ? 'done' : 'code');
    setWhatsappUrl(r.welcome?.whatsapp_url ?? '');
    if(r.verified) setInfo(r.welcome?.status === 'sent' ? 'Your area alert is active. A welcome message was accepted by the messaging provider.' : r.welcome?.status === 'manual' ? 'Your area update is ready. Open WhatsApp below and tap Send. No OTP needed.' : r.welcome?.status === 'failed' ? 'Your alert is saved, but the welcome message failed. Try Send a test.' : 'Prototype alert saved without OTP. WhatsApp delivery is not configured; no message was sent.');
  });
  const verify = c => run(async () => { const r = await alertVerify(sub.id, sub.token, c); setSub({...sub, ...r}); setStep('done'); });
  const resend = () => run(async () => { const r = await alertResend(sub.id, sub.token); setDevCode(r.dev_code ?? ''); setWait(30); setInfo('A new code is on its way.'); });
  const save = () => run(async () => { const [qs, qe] = QUIET[quiet]; const r = await alertUpdate(sub.id, sub.token, {threshold: level, ward, language: lang, quiet_start: qs, quiet_end: qe}); setSub({...sub, ...r}); setInfo('Saved.'); });
  const test = () => run(async () => { const r = await alertTest(sub.id, sub.token); setWhatsappUrl(r.whatsapp_url ?? ''); setInfo(r.status === 'sent' ? 'Your area update was accepted by the messaging provider.' : r.status === 'manual' ? 'Your latest area update is ready to send on WhatsApp below.' : 'Preview mode: nothing was sent, because messages are not switched on yet.'); });
  const stop = () => run(async () => { await alertStop(sub.id, sub.token); store('shwas_alert_sub', null); setSub(null); setStep('form'); setPhone(''); setAgree(false); setInfo('Your alerts are off and your number is deleted.'); });

  const dots = opts?.verification_required ? ['form', 'code', 'done'] : ['form', 'done'];
  const locate = () => {
    if (!navigator.geolocation) { setErr('Choose your area from the list; location sharing is unavailable.'); return; }
    setLocating(true); setErr('');
    navigator.geolocation.getCurrentPosition(async position => {
      try {
        const {geojson} = await loadWardData();
        const feature = geojson.features.find(f => ptInFeature(position.coords.longitude, position.coords.latitude, f));
        const code = feature?.properties.wardCode;
        if (code) { setWard(code); setInfo('Your area is selected.'); }
        else setErr('Your location is outside the Mumbai ward map. Choose an area from the list.');
      } catch { setErr('Choose your area from the list; the location lookup is unavailable.'); }
      finally { setLocating(false); }
    }, () => { setLocating(false); setErr('Location was not shared. Choose your area from the list.'); }, {timeout: 10000});
  };
  return (
    <>
      <div className="as-backdrop" onClick={onClose}/>
      <aside className="as-sheet" role="dialog" aria-modal="true" aria-labelledby="as-title" tabIndex={-1} ref={sheet}>
        <div className="as-top">
          <div><span className="eth-eyebrow">Air alerts</span>
            <h2 id="as-title" className="eth-h1" style={{fontSize: 30, margin: '8px 0 0'}}>{step === 'done' ? <>You’re <em>all set</em></> : <>Tell me when the air <em>turns bad</em></>}</h2></div>
          <button className="as-x" onClick={onClose} aria-label="Close"><Icon name="close" size={18}/></button>
        </div>
        <div className="as-dots" aria-hidden="true">{dots.map((d, i) => <span key={d} className={i <= dots.indexOf(step) ? 'on' : ''}/>)}</div>
        <div className="as-body">
          {opts && !opts.delivery_ready && <Notice tone="warm">Pilot mode: get your area update in WhatsApp without OTP. Open the prepared message and tap Send. Automatic delivery is not connected.</Notice>}
          {err && <Notice tone="error">{err}</Notice>}
          {info && <Notice>{info}</Notice>}

          {step !== 'code' && <>
            <label className="eth-field">What is your area?
              <select value={ward} onChange={e => setWard(e.target.value)}><option value="" disabled>Choose your area for personalised alerts</option>{directory.map(w => <option key={w.code} value={w.code}>{w.display_name ?? w.code}</option>)}</select></label>
            <button type="button" className="eth-chip" disabled={locating || busy} onClick={locate}><Icon name="pin" size={15}/>{locating ? 'Finding your area…' : 'Use my location'}</button>
            <div>
              <div className="eth-field" style={{marginBottom: 8}}>Alert me when the air reaches</div>
              <div className="as-gauge">
                {now != null && <span className="as-now" style={{left: `${Math.min(100, Math.max(0, ((now - MIN) / (MAX - MIN)) * 100))}%`}}>now {now}</span>}
                <div className="as-track">
                  <span className="as-thumb" style={{left: `${((level - MIN) / (MAX - MIN)) * 100}%`, '--tc': tc}}/>
                  <input type="range" min={MIN} max={MAX} value={level} aria-label="Alert level (AQI)" aria-valuetext={`AQI ${level}, ${words.name}`} onChange={e => setLevel(+e.target.value)}/>
                </div>
              </div>
              <div className="as-read" style={{marginTop: 12}}><b style={{color: tc}}>{level}</b><div><b style={{fontSize: 18, fontFamily: 'Inter', fontWeight: 700}}>{words.name}</b><div className="eth-small">{words.plain}</div></div></div>
              <div className="as-quick" style={{marginTop: 10}}>{[101, 201, 301].map(v => <button key={v} type="button" className="eth-chip" aria-pressed={level === v} onClick={() => setLevel(v)}>{levelWords(v).name} · {v}</button>)}</div>
            </div>
            <div className="eth-seg" role="group" aria-label="Message language" style={{justifySelf: 'start'}}>{LANGS.map(([c, l]) => <button key={c} aria-pressed={lang === c} onClick={() => setLang(c)}>{l}</button>)}</div>
            <div className="as-bubble" aria-live="polite">{bubble || 'Choose an area to personalise your message.'}<small>Example alert · your selected threshold</small></div>
          </>}

          {step === 'form' && <>
            <div className="eth-seg" role="group" aria-label="How should we message you?">
              <button aria-pressed={channel === 'whatsapp'} onClick={() => setChannel('whatsapp')}><Icon name="chat" size={15}/> WhatsApp</button>
              {!opts?.prototype_mode && <button aria-pressed={channel === 'sms'} onClick={() => setChannel('sms')}><Icon name="phone" size={15}/> SMS</button>}</div>
            <label className="eth-field">Your mobile number
              <input type="tel" inputMode="tel" autoComplete="tel" placeholder="+91 98765 43210" value={phone} onChange={e => setPhone(e.target.value)}/></label>
            <label className="eth-field">Quiet hours
              <select value={quiet} onChange={e => setQuiet(e.target.value)}><option value="night">No messages 10 pm – 6 am</option><option value="late">No messages 11 pm – 7 am</option><option value="off">Message me any time</option></select></label>
            <label className="as-consent"><input type="checkbox" checked={agree} onChange={e => setAgree(e.target.checked)}/><span>{opts?.prototype_mode && !opts.delivery_ready ? 'Prepare my area update for this WhatsApp number. I will send the message in WhatsApp.' : 'I agree to get air alerts on this number. We send at most one message when the air crosses my level, never ads, and I can stop any time by replying STOP.'}</span></label>
            <button className="eth-btn" disabled={busy || !phoneOk || !agree || !ward} onClick={submit}>{busy ? 'Setting up…' : opts?.verification_required ? 'Send me a code' : 'Get my WhatsApp area update'}<Icon name="arrow" size={17}/></button>
          </>}

          {step === 'code' && <div className="as-center">
            <p className="eth-lead" style={{fontSize: 15}}>We sent a 6-digit code to <b>{sub?.phone_masked}</b> on {channel === 'whatsapp' ? 'WhatsApp' : 'SMS'}.</p>
            <CodeBoxes value={code} onChange={setCode} onDone={verify}/>
            {devCode && <Notice tone="warm">Preview code (shown only on test servers): <b>{devCode}</b></Notice>}
            <div className="as-row"><button className="eth-btn" disabled={busy || code.length < 6} onClick={() => verify(code)}>{busy ? 'Checking…' : 'Confirm'}</button>
              <button className="eth-btn eth-btn--ghost" disabled={busy || wait > 0} onClick={resend}>{wait > 0 ? `Resend in ${wait}s` : 'Send a new code'}</button></div>
            <button className="eth-chip" onClick={() => setStep('form')}>Change number</button>
          </div>}

          {step === 'done' && <>
            <svg className="as-check" viewBox="0 0 84 84" aria-hidden="true"><circle cx="42" cy="42" r="38" pathLength="1"/><path d="M26 43l11 11 21-23" pathLength="1"/></svg>
            <p className="eth-lead" style={{textAlign: 'center', fontSize: 15}}>{opts?.delivery_ready ? 'Alerts are active for' : 'Prototype preferences saved for'} <b>{sub?.phone_masked}</b> on {sub?.channel === 'sms' ? 'SMS' : 'WhatsApp'}: <b>{sub?.ward_name ?? sub?.ward}</b>, AQI <b>{sub?.threshold ?? level}</b>.</p>
            <label className="eth-field">Quiet hours
              <select value={quiet} onChange={e => setQuiet(e.target.value)}><option value="night">No messages 10 pm – 6 am</option><option value="late">No messages 11 pm – 7 am</option><option value="off">Message me any time</option></select></label>
            {whatsappUrl && <a className="eth-btn" href={whatsappUrl} target="_blank" rel="noreferrer"><Icon name="chat" size={17}/>Open my WhatsApp update</a>}
            <div className="as-row"><button className="eth-btn" disabled={busy} onClick={save}>Save changes</button><button className="eth-btn eth-btn--ghost" disabled={busy} onClick={test}>Get latest area update</button>
              <button className="eth-btn eth-btn--ghost" disabled={busy} onClick={stop}>Stop alerts</button></div>
            <p className="eth-small">“Stop alerts” deletes your number from our list.</p>
          </>}
        </div>
      </aside>
    </>
  );
}
