import React, { useState, useEffect } from 'react';
import './TopBar.css';
import { useLang, useT } from '../i18n/LangContext';
import { LANGUAGES } from '../i18n/translations';
import { Icon } from './ui/ui';

const TABS = [
  ['map', t => t('navMap')],
  ['best-time', t => t('navBest')],
  ['compare', t => t('navCompare')],
  ['operations', () => 'Ward overview'],
  ['desk', t => t('navDesk')],
];

export default function TopBar({ lastUpdated, dataSource, streamState, view = 'map', onNavigate, onOpenAlerts }) {
  const [now, setNow] = useState(()=>new Date());
  const { lang, setLang } = useLang();
  const t = useT();

  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);

  const fmtUpdated = iso => {
    if (!iso) return null;
    return new Date(iso).toLocaleTimeString('en-IN', {
      day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata',
    });
  };

  const dateStr = now.toLocaleDateString('en-IN', {
    weekday: 'short', month: 'short', day: 'numeric', timeZone: 'Asia/Kolkata',
  });
  const timeStr = now.toLocaleTimeString('en-IN', {
    hour: '2-digit', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata',
  });
  const updStr = fmtUpdated(lastUpdated);
  const officer = ['operations','desk'].includes(view);
  const stale = lastUpdated && now.getTime()-Date.parse(lastUpdated)>3*3600000;

  return (
    <header className="topbar" role="banner">
      <div className="topbar__brand">
        <span className="topbar__name">{t('appName')}</span>
        <span className="topbar__name-hi">{t('appNameDevanagari')}</span>
        <div className="audience-switch" role="group" aria-label="Choose your view">
          <button aria-pressed={!officer} onClick={()=>onNavigate('map')}>For residents</button>
          <button aria-pressed={officer} onClick={()=>onNavigate('operations')}>Ward office</button>
        </div>
      </div>

      <div className="topbar__centre">
        <span className="topbar__city">{t('city')}</span>
        {onNavigate && (
          <nav className="topbar__nav" aria-label="Pages">
            {TABS.filter(([key])=>officer?['operations','desk'].includes(key):['map','best-time','compare'].includes(key)).map(([key, label]) => (
              <button key={key} type="button"
                className={`topbar__tab${view === key ? ' topbar__tab--active' : ''}`}
                aria-current={view === key ? 'page' : undefined}
                onClick={() => onNavigate(key)}>
                {label(t)}
              </button>
            ))}
          </nav>
        )}
      </div>

      <div className="topbar__right">
        <div className="topbar__timebox">
          <span className="topbar__datetime">{dateStr}, {timeStr}</span>
          {updStr ? (
            <span className="topbar__updated">
              Data as of {updStr}
              {dataSource && (
                <span className={`topbar__badge topbar__badge--${dataSource.kind==='live'&&stale?'stale':dataSource.kind}`}
                  title={dataSource.kind === 'live' ? `Fetched from the Shwas API. Source stations report about once an hour. Instant updates: ${streamState === 'connected' ? 'connected' : 'reconnecting'}.` : 'The API did not answer, so a saved copy is shown.'}>
                  {dataSource.kind === 'live' ? (stale ? 'Older readings' : 'Connected') : 'Saved copy'}
                </span>
              )}
            </span>
          ) : (
            <span className="topbar__updated">{t('noLiveData')}</span>
          )}
        </div>

        {onOpenAlerts && (
          <button type="button" className="topbar__bell" onClick={() => onOpenAlerts()} aria-label={t('navAlerts')}>
            <Icon name="bell" size={16} /><span>{t('navAlerts')}</span>
          </button>
        )}

        <div className="topbar__divider" aria-hidden="true" />

        <div className="topbar__lang" role="group" aria-label="Language">
          {LANGUAGES.map(({ code, label, full }) => (
            <button
              key={code}
              type="button"
              title={full}
              aria-pressed={lang === code}
              className={`topbar__lang-btn${lang === code ? ' topbar__lang-btn--on' : ''}`}
              onClick={() => setLang(code)}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
    </header>
  );
}
