import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { messages, translate, LOCALES, LOCALE_NAMES, DEFAULT_LOCALE, dirFor } from './i18n.js';
import {
  api, API_BASE, LANG_KEY, buildQuery, downloadBlob, extractCompany, extractToken,
  extractUser, getToken, resourceCreate, resourceDelete, resourceList, resourceUpdate, setToken,
} from './api.js';
import {
  DEFAULT_STAGES, INVOICE_STATUSES, LEAD_SOURCES, LEAD_STATUSES,
  PAYMENT_METHODS, PAYMENT_STATUSES, QUOTATION_STATUSES, ROLES, asArray, canConfirmPayments,
  currencyOptions, daysOverdue, flattenObject, fmtDate, fmtDateTime, fmtMoney, fmtNumber,
  fmtPercent, initials, invoiceBalance, isAdmin, isOverdue, lineTotal, listTotal,
  pick, quotationTotals, recordAmount, recordName, userRole,
} from './utils.js';
import {
  Badge, FormModal, Icon, KpiCard, Modal, MoneyGroups, PageHead, Pagination,
  ScoreBadge, StateView, Toolbar, act, customerOptions, errText, labelFor,
  statusLabel, useEndpoint, useListControls, useResource,
} from './ui.jsx';
import {
  ALL_NAV, INTEGRATIONS, NAV_GROUPS, entityLabelKeys, groupByCurrency, normalizeMode,
} from './enhancements.js';
import {
  Accounts, AiAssistant, Automations, Billing, BriefingModal, Contacts,
  CustomFields, Developer, FloatingAi, ForecastSection, ImportWizard,
  Integrations, LeadForms, LeadScoring, SampleBanner, SetupGuide, Targets,
  WorkspaceSettings,
} from './enhance.jsx';

const NAV = ALL_NAV; // grouped in the sidebar via NAV_GROUPS; all discoverable

function Logo({ t, onClick }) {
  return (
    <button type="button" className="logo" onClick={onClick} aria-label={t('brand')}>
      <span className="logo-mark" aria-hidden="true">N</span>
      <span className="logo-text">{t('brandShort')}<span className="logo-crm"> CRM</span></span>
    </button>
  );
}

function LangSelect({ locale, setLocale, t }) {
  return (
    <label className="lang-select">
      <span className="sr-only">{t('language')}</span>
      <select value={locale} onChange={(e) => setLocale(e.target.value)} aria-label={t('language')}>
        {LOCALES.map((l) => <option key={l} value={l}>{LOCALE_NAMES[l]}</option>)}
      </select>
    </label>
  );
}

// Same plans as GET /api/billing/plans (backend catalog), shown transparently.
const LANDING_PLANS = [
  { key: 'trial', price: 0, seats: 3, leads: 500, credits: 100 },
  { key: 'starter', price: 19, seats: 5, leads: 5000, credits: 500 },
  { key: 'growth', price: 49, seats: 20, leads: 50000, credits: 2000 },
  { key: 'enterprise', price: 149, seats: 100, leads: 500000, credits: 10000 },
  { key: 'self_hosted', price: 0, seats: null, leads: null, credits: 100 },
];

// ---------------------------------------------------------------- Landing
function Landing({ ctx, goAuth }) {
  const { t, locale, setLocale } = ctx;
  const scroll = (id) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' });
  const features = [1, 2, 3, 4, 5, 6];
  return (
    <div className="landing">
      <nav className="landing-nav">
        <Logo t={t} onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })} />
        <div className="landing-links">
          <button type="button" onClick={() => scroll('journey')}>{t('navJourney')}</button>
          <button type="button" onClick={() => scroll('features')}>{t('navProduct')}</button>
          <button type="button" onClick={() => scroll('integrations')}>{t('navIntegrations')}</button>
          <button type="button" onClick={() => scroll('pricing')}>{t('navPricing')}</button>
          <button type="button" onClick={() => scroll('faq')}>{t('navFaq')}</button>
        </div>
        <div className="landing-actions">
          <LangSelect locale={locale} setLocale={setLocale} t={t} />
          <button type="button" className="btn btn-ghost" onClick={() => goAuth('login')}>{t('signIn')}</button>
          <button type="button" className="btn btn-primary" onClick={() => goAuth('register')}>{t('getStarted')}</button>
        </div>
      </nav>

      <section className="hero">
        <div className="hero-copy">
          <span className="hero-badge">{t('heroBadge')}</span>
          <p className="hero-tagline">{t('tagline')}</p>
          <h1>{t('heroTitle')}</h1>
          <p className="hero-sub">{t('heroSub')}</p>
          <div className="hero-ctas">
            <button type="button" className="btn btn-primary btn-lg" onClick={() => goAuth('register')}>{t('heroCta')}</button>
            <button type="button" className="btn btn-outline btn-lg" onClick={() => scroll('workflow')}>{t('heroSecondary')}</button>
          </div>
          <p className="muted small">{t('heroNote')}</p>
          <div className="hero-stats">
            {[[ALL_NAV.length, 'statModules'], [3, 'statLanguages'], [2, 'statHosting'], [4, 'statSteps']].map(([n, k]) => (
              <div key={k}><strong>{fmtNumber(locale, n, 0)}</strong><span>{t(k)}</span></div>
            ))}
          </div>
        </div>
        <div className="hero-preview">
          <div className="preview-card journey-card">
            <div className="preview-head"><span>{t('journeyTitle')}</span><span className="preview-dot" /></div>
            <ol className="journey-flow">
              {[['journey1', 'leads', 'status_new'], ['journey2', 'deals', 'status_open'],
                ['journey3', 'quotations', 'status_sent'], ['journey4', 'invoices', 'status_issued'],
                ['journey5', 'payments', 'status_confirmed']].map(([k, icon, st], i, arr) => (
                <li key={k}>
                  <span className="journey-step">
                    <span className="journey-icon"><Icon name={icon} size={17} /></span>
                    <span className="journey-label">{t(k)}</span>
                    <span className="badge badge-info">{t(st)}</span>
                  </span>
                  {i < arr.length - 1 && <span className="journey-arrow" aria-hidden="true">↓</span>}
                </li>
              ))}
            </ol>
            <div className="preview-foot">
              <div><span>{t('journeyStale')}</span><strong className="preview-down">●</strong></div>
              <div><span>{t('weightedPipeline')}</span><strong className="preview-up">▲</strong></div>
            </div>
          </div>
        </div>
      </section>

      <section id="journey" className="landing-section">
        <h2>{t('diffTitle')}</h2>
        <p className="section-sub">{t('journeySub')}</p>
        <div className="feature-grid">
          {[['diff1', 'payments'], ['diff2', 'bell'], ['diff3', 'ai'], ['diff4', 'contacts']].map(([k, icon]) => (
            <article key={k} className="feature-card diff-card">
              <span className="feature-icon"><Icon name={icon} /></span>
              <h3>{t(`${k}t`)}</h3><p>{t(`${k}d`)}</p>
            </article>
          ))}
        </div>
      </section>

      <section id="features" className="landing-section landing-alt">
        <h2>{t('featuresTitle')}</h2>
        <p className="section-sub">{t('featuresSub')}</p>
        <div className="feature-grid">
          {features.map((i) => (
            <article key={i} className="feature-card">
              <span className="feature-icon"><Icon name={['leads', 'deals', 'quotations', 'invoices', 'payments', 'accounts'][i - 1]} /></span>
              <h3>{t(`f${i}t`)}</h3><p>{t(`f${i}d`)}</p>
            </article>
          ))}
        </div>
      </section>

      <section id="workflow" className="landing-section landing-alt">
        <h2>{t('workflowTitle')}</h2>
        <div className="workflow-grid">
          {[1, 2, 3, 4].map((i) => (
            <article key={i} className="workflow-card">
              <span className="workflow-num">{fmtNumber(locale, i, 0)}</span>
              <h3>{t(`wf${i}t`)}</h3><p>{t(`wf${i}d`)}</p>
            </article>
          ))}
        </div>
      </section>


      <section id="integrations" className="landing-section">
        <h2>{t('integrationsTitle')}</h2>
        <p className="section-sub">{t('integrationsSub')}</p>
        <div className="integration-grid">
          {INTEGRATIONS.map((app) => (
            <div key={app.key} className="integration-chip">
              <span>{app.name}</span>
              <span className="badge badge-info">{t('status_not_connected')}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="landing-section landing-alt mobile-section">
        <div>
          <h2>{t('mobileTitle')}</h2>
          <p className="section-sub">{t('mobileSub')}</p>
          <ul className="mobile-bullets">
            {['mobileB1', 'mobileB2', 'mobileB3'].map((k) => (
              <li key={k}><Icon name="check" size={17} /> {t(k)}</li>
            ))}
          </ul>
        </div>
        <div className="phone-mock" aria-hidden="true">
          <div className="phone-notch" />
          <p className="eyebrow eyebrow-dark">{t('group_sales')}</p>
          <strong>{t('nav_scoring')}</strong>
          <div className="phone-row"><span className="score-badge score-hot">{t('score_hot')}</span><span className="phone-bar"><i style={{ width: '86%' }} /></span></div>
          <div className="phone-row"><span className="score-badge score-warm">{t('score_warm')}</span><span className="phone-bar"><i style={{ width: '58%' }} /></span></div>
          <div className="phone-row"><span className="score-badge score-cold">{t('score_cold')}</span><span className="phone-bar"><i style={{ width: '24%' }} /></span></div>
          <div className="phone-ai"><Icon name="ai" size={17} /> {t('nav_ai')}</div>
        </div>
      </section>

      <section className="landing-section">
        <h2>{t('compareTitle')}</h2>
        <div className="table-scroll">
          <table className="table compare-table">
            <thead><tr><th>{t('compareFeature')}</th><th>{t('brand')}</th>
              <th>{t('compareSheets')}</th><th>{t('compareGeneric')}</th></tr></thead>
            <tbody>
              {[['cmp1', 1, 0, 1], ['cmp2', 1, 0, 0], ['cmp3', 1, 0, 0],
                ['cmp4', 1, 0, 1], ['cmp5', 1, 1, 0], ['cmp6', 1, 0, 0]].map(([k, a, b, c]) => (
                <tr key={k}><td>{t(k)}</td>
                  {[a, b, c].map((v, i) => (
                    <td key={i} className={v ? 'cmp-yes' : 'cmp-no'}>{v ? '✓' : '—'}</td>
                  ))}</tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section id="pricing" className="landing-section landing-alt">
        <h2>{t('pricingTitle')}</h2>
        <p className="section-sub">{t('pricingSub')}</p>
        <div className="pricing-grid">
          {LANDING_PLANS.map((plan) => (
            <article key={plan.key} className="feature-card pricing-card">
              <h3>{t(`plan_${plan.key}`)}</h3>
              <p className="pricing-price">
                <strong>{fmtMoney(locale, plan.price, 'USD')}</strong>
                <span className="muted"> {t('perMonth')}</span>
              </p>
              <ul className="mini-list">
                <li><span>{plan.seats === null ? t('unlimited') : fmtNumber(locale, plan.seats, 0)} {t('seatsIncluded')}</span></li>
                <li><span>{plan.leads === null ? t('unlimited') : fmtNumber(locale, plan.leads, 0)} {t('leadsIncluded')}</span></li>
                <li><span>{fmtNumber(locale, plan.credits, 0)} {t('aiCreditsMonthly')}</span></li>
              </ul>
              <button type="button" className="btn btn-primary btn-block"
                onClick={() => goAuth('register', plan.key === 'self_hosted' ? 'self_hosted' : 'cloud')}>
                {t('getStarted')}</button>
            </article>
          ))}
        </div>
        <p className="muted small">{t('pricingNote')} · {t('trialNoCard')}</p>
      </section>

      <section id="hosting" className="landing-section">
        <h2>{t('hostingTitle')}</h2>
        <p className="section-sub">{t('hostingSub')}</p>
        <div className="hosting-grid">
          {[['cloud', 'cloudTitle', 'cloudDesc'], ['self_hosted', 'selfTitle', 'selfDesc']].map(([mode, tk, dk]) => (
            <article key={mode} className="hosting-card">
              <h3>{t(tk)}</h3><p>{t(dk)}</p>
              <button type="button" className="btn btn-soft" onClick={() => goAuth('register', mode)}>{t('hostingChoose')}</button>
            </article>
          ))}
        </div>
      </section>

      <section id="faq" className="landing-section landing-alt">
        <h2>{t('faqTitle')}</h2>
        <div className="faq-list">
          {[1, 2, 3, 4, 5, 6].map((i) => (
            <details key={i}><summary>{t(`q${i}`)}</summary><p>{t(`a${i}`)}</p></details>
          ))}
        </div>
      </section>

      <section className="cta-band">
        <h2>{t('ctaTitle')}</h2><p>{t('ctaSub')}</p>
        <button type="button" className="btn btn-light btn-lg" onClick={() => goAuth('register')}>{t('heroCta')}</button>
      </section>

      <footer className="landing-footer">
        <Logo t={t} />
        <span className="muted">{t('tagline')}</span>
        <nav className="footer-links" aria-label={t('footerProduct')}>
          <button type="button" className="link" onClick={() => scroll('journey')}>{t('navJourney')}</button>
          <button type="button" className="link" onClick={() => scroll('integrations')}>{t('navIntegrations')}</button>
          <button type="button" className="link" onClick={() => scroll('pricing')}>{t('navPricing')}</button>
          <button type="button" className="link" onClick={() => scroll('faq')}>{t('navFaq')}</button>
        </nav>
        <span className="muted">© {new Date().getFullYear()} {t('brand')}. {t('footerRights')}</span>
      </footer>
    </div>
  );
}

// ---------------------------------------------------------------- Auth
function AuthPage({ ctx, mode, setMode, hosting, onAuthed, goHome }) {
  const { t, locale, setLocale } = ctx;
  const [form, setForm] = useState({
    company_name: '', full_name: '', email: '', password: '', hosting_mode: hosting || 'cloud',
    business_mode: ctx.mode || 'b2b', currency: 'AED',
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [view, setView] = useState('main'); // main | forgot | reset
  const [google, setGoogle] = useState(null);
  const [forgotState, setForgotState] = useState(null); // sent | not_configured
  const [resetForm, setResetForm] = useState({ token: '', new_password: '' });
  const [resetDone, setResetDone] = useState(false);
  useEffect(() => {
    let live = true;
    api.get('/api/auth/google/config', { auth: false })
      .then((d) => { if (live) setGoogle(d); })
      .catch(() => { if (live) setGoogle({ configured: false, status: 'not_configured' }); });
    return () => { live = false; };
  }, []);
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });
  const submitForgot = async (e) => {
    e.preventDefault(); setBusy(true); setError(null); setForgotState(null);
    try {
      const data = await api.post('/api/auth/forgot-password', { email: form.email }, { auth: false });
      setForgotState(data?.delivery_status === 'not_configured' ? 'not_configured' : 'sent');
    } catch (err) { setError(errText(err, t)); } finally { setBusy(false); }
  };
  const submitReset = async (e) => {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      await api.post('/api/auth/reset-password', resetForm, { auth: false });
      setResetDone(true);
    } catch (err) { setError(errText(err, t)); } finally { setBusy(false); }
  };
  const submit = async (e) => {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const data = mode === 'register'
        ? await api.post('/api/auth/register', { ...form, language: locale }, { auth: false })
        : await api.post('/api/auth/login', { email: form.email, password: form.password }, { auth: false });
      const token = extractToken(data);
      if (!token) throw new Error(t('errorTitle'));
      setToken(token);
      onAuthed({ user: extractUser(data), company: extractCompany(data) }, mode === 'register', form.hosting_mode, form.business_mode);
    } catch (err) { setError(errText(err, t)); }
    finally { setBusy(false); }
  };
  return (
    <div className="auth-page">
      <div className="auth-top">
        <Logo t={t} onClick={goHome} />
        <LangSelect locale={locale} setLocale={setLocale} t={t} />
      </div>
      <div className="auth-card">
        {view === 'forgot' ? (
          <>
            <h1>{t('forgotTitle')}</h1>
            <p className="muted">{t('forgotSub')}</p>
            <form onSubmit={submitForgot} className="form-grid">
              <label className="field field-wide"><span>{t('email')} *</span>
                <input required type="email" value={form.email} onChange={set('email')} autoComplete="email" /></label>
              {forgotState === 'sent' && <p className="notice field-wide" role="status">{t('forgotSent')}</p>}
              {forgotState === 'not_configured' && <p className="notice field-wide" role="alert">{t('forgotNotConfigured')}</p>}
              {error && <p className="form-error field-wide" role="alert">{error}</p>}
              <button type="submit" className="btn btn-primary btn-lg btn-block field-wide" disabled={busy}>
                {busy ? t('loading') : t('forgotSend')}
              </button>
            </form>
            <p className="auth-switch">
              <button type="button" className="link" onClick={() => setView('reset')}>{t('haveResetToken')}</button>
              {' · '}
              <button type="button" className="link" onClick={() => setView('main')}>{t('backToSignIn')}</button>
            </p>
          </>
        ) : view === 'reset' ? (
          <>
            <h1>{t('resetTitle')}</h1>
            {resetDone ? (
              <>
                <p className="notice" role="status">{t('resetDone')}</p>
                <button type="button" className="btn btn-primary btn-lg btn-block"
                  onClick={() => { setView('main'); setMode('login'); }}>{t('signIn')}</button>
              </>
            ) : (
              <form onSubmit={submitReset} className="form-grid">
                <label className="field field-wide"><span>{t('resetToken')} *</span>
                  <input required dir="ltr" value={resetForm.token}
                    onChange={(e) => setResetForm({ ...resetForm, token: e.target.value })} /></label>
                <label className="field field-wide"><span>{t('newPassword')} *</span>
                  <input required type="password" value={resetForm.new_password} autoComplete="new-password"
                    onChange={(e) => setResetForm({ ...resetForm, new_password: e.target.value })} /></label>
                {error && <p className="form-error field-wide" role="alert">{error}</p>}
                <button type="submit" className="btn btn-primary btn-lg btn-block field-wide" disabled={busy}>
                  {busy ? t('loading') : t('resetTitle')}
                </button>
              </form>
            )}
            <p className="auth-switch">
              <button type="button" className="link" onClick={() => setView('main')}>{t('backToSignIn')}</button>
            </p>
          </>
        ) : (
          <>
        <h1>{mode === 'register' ? t('registerTitle') : t('loginTitle')}</h1>
        <p className="muted">{mode === 'register' ? t('registerSub') : t('loginSub')}</p>
        <p><span className="badge badge-ok">{t('trialNoCard')}</span></p>
        <form onSubmit={submit} className="form-grid">
          <fieldset className="field field-wide hosting-fieldset">
            <legend>{t('chooseMode')}</legend>
            <div className="mode-cards">
              {[['b2b', 'modeB2b', 'modeB2bHint', 'accounts'], ['b2c', 'modeB2c', 'modeB2cHint', 'contacts']]
                .map(([value, lk, hk, icon]) => (
                  <label key={value} className={`mode-card${form.business_mode === value ? ' selected' : ''}`}>
                    <input type="radio" name="business_mode" value={value}
                      checked={form.business_mode === value}
                      onChange={() => setForm({ ...form, business_mode: value })} />
                    <span className="feature-icon"><Icon name={icon} size={20} /></span>
                    <strong>{t(lk)}</strong>
                    <small>{t(hk)}</small>
                  </label>
                ))}
            </div>
          </fieldset>
          {mode === 'register' && (
            <>
              <label className="field"><span>{t('companyName')} *</span>
                <input required value={form.company_name} onChange={set('company_name')} autoComplete="organization" /></label>
              <label className="field"><span>{t('fullName')} *</span>
                <input required value={form.full_name} onChange={set('full_name')} autoComplete="name" /></label>
              <label className="field"><span>{t('defaultCurrency')}</span>
                <select value={form.currency} onChange={set('currency')}>
                  {currencyOptions(locale, form.currency).map((o) => (
                    <option key={o.value} value={o.value}>{o.label}</option>))}
                </select></label>
            </>
          )}
          <label className="field field-wide"><span>{t('email')} *</span>
            <input required type="email" value={form.email} onChange={set('email')} autoComplete="email" /></label>
          <label className="field field-wide"><span>{t('password')} *</span>
            <input required type="password" value={form.password} onChange={set('password')}
              autoComplete={mode === 'register' ? 'new-password' : 'current-password'} /></label>
          {mode === 'register' && (
            <fieldset className="field field-wide hosting-fieldset">
              <legend>{t('hostingMode')}</legend>
              {[['cloud', 'hostingCloud', 'hostingCloudHint'], ['self_hosted', 'hostingSelf', 'hostingSelfHint']].map(([v, lk, hk]) => (
                <label key={v} className={`hosting-option${form.hosting_mode === v ? ' selected' : ''}`}>
                  <input type="radio" name="hosting_mode" value={v} checked={form.hosting_mode === v} onChange={set('hosting_mode')} />
                  <span><strong>{t(lk)}</strong><small>{t(hk)}</small></span>
                </label>
              ))}
            </fieldset>
          )}
          {error && <p className="form-error field-wide" role="alert">{error}</p>}
          <button type="submit" className="btn btn-primary btn-lg btn-block field-wide" disabled={busy}>
            {busy ? t('loading') : mode === 'register' ? t('createWorkspace') : t('signIn')}
          </button>
        </form>
        <p className="auth-switch">
          {mode === 'register' ? t('haveAccount') : t('noAccount')}{' '}
          <button type="button" className="link" onClick={() => setMode(mode === 'register' ? 'login' : 'register')}>
            {mode === 'register' ? t('signIn') : t('createWorkspace')}
          </button>
        </p>
        {mode === 'login' && (
          <p className="auth-switch">
            <button type="button" className="link" onClick={() => setView('forgot')}>{t('forgotPassword')}</button>
          </p>
        )}
        <div className="auth-divider" aria-hidden="true"><span>{t('orDivider')}</span></div>
        <button type="button" className="btn btn-ghost btn-block" disabled={!(google?.live || google?.callback_implemented) || !google?.authorize_url}
          title={(google?.live || google?.callback_implemented) ? '' : t('googleNotConfigured')}
          onClick={() => { if (google?.authorize_url) window.location.href = google.authorize_url; }}>
          <span className="google-g" aria-hidden="true">G</span> {t('googleSignIn')}
        </button>
        {!(google?.live || google?.callback_implemented) && <p className="muted small auth-google-note">{t('googleNotConfigured')}</p>}
        <button type="button" className="link" onClick={goHome}>{t('backHome')}</button>
          </>
        )}
      </div>
    </div>
  );
}

function Onboarding({ ctx, hosting, onDone }) {
  const { t } = ctx;
  const self = hosting === 'self_hosted';
  const steps = self
    ? ['obStepDeploy', 'obStepEnv', 'obStepBackup', 'obStepTeam']
    : ['obStepLead', 'obStepStages', 'obStepTeam'];
  return (
    <div className="auth-page">
      <div className="auth-card">
        <span className="onboarding-check"><Icon name="check" size={26} /></span>
        <h1>{t('onboardingTitle')}</h1>
        <p className="muted">{self ? t('onboardingSelfSub') : t('onboardingCloudSub')}</p>
        <ol className="onboarding-steps">
          {steps.map((k) => <li key={k}>{t(k)}</li>)}
        </ol>
        <button type="button" className="btn btn-primary btn-lg btn-block" onClick={onDone}>{t('goToApp')}</button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- Dashboard
function Bars({ rows, locale, money }) {
  const max = Math.max(1, ...rows.map((r) => Math.abs(r.value)));
  return (
    <div className="bars">
      {rows.map((r, i) => (
        <div key={`${r.label}-${i}`} className="bar-row">
          <span className="bar-label">{r.label}</span>
          <span className="bar-track"><i style={{ width: `${Math.max(2, Math.abs(r.value) / max * 100)}%` }} /></span>
          <span className="bar-value">{money ? fmtMoney(locale, r.value, money) : fmtNumber(locale, r.value)}</span>
        </div>
      ))}
    </div>
  );
}

function Dashboard({ ctx }) {
  const { t, locale, go, currency } = ctx;
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const load = useCallback(async () => {
    setLoading(true); setError(null);
    const [dash, summary, leads, deals, invoices, payments, notes, acts] = await Promise.allSettled([
      api.get('/api/dashboard'), api.get('/api/reports/summary'),
      resourceList('leads'), resourceList('deals'), resourceList('invoices'),
      resourceList('payments'), api.get('/api/notifications'), resourceList('activities'),
    ]);
    const ok = (r) => (r.status === 'fulfilled' ? r.value : null);
    if (!ok(dash) && !ok(leads) && !ok(deals)) {
      const first = [dash, leads, deals].find((r) => r.status === 'rejected');
      if (first?.reason?.kind === 'unauthorized') window.dispatchEvent(new CustomEvent('nova-auth-expired'));
      setError(first?.reason || new Error('network'));
    }
    setData({
      dash: ok(dash) || {}, summary: ok(summary) || {},
      leads: asArray(ok(leads)), deals: asArray(ok(deals)),
      invoices: asArray(ok(invoices)), payments: asArray(ok(payments)),
      notifications: asArray(ok(notes)), activities: asArray(ok(acts)),
    });
    setLoading(false);
  }, []);
  useEffect(() => { load(); }, [load]);
  if (loading || error || !data) {
    return (<><PageHead t={t} page="dashboard" />
      <StateView t={t} loading={loading} error={error} onRetry={load} /></>);
  }
  const src = { ...data.summary, ...data.dash, ...(data.dash.kpis || {}), ...(data.summary.kpis || {}) };
  const num = (...keys) => {
    const v = pick(src, ...keys);
    return v === undefined || typeof v === 'object' || !Number.isFinite(Number(v))
      ? undefined : Number(v);
  };
  const openLeads = data.leads.filter((l) => !['converted', 'lost'].includes(l.status)).length;
  const openDeals = data.deals.filter((d) => !['won', 'lost'].includes(d.status)).length;
  const pipelineValue = data.deals.filter((d) => !['won', 'lost'].includes(d.status))
    .reduce((s, d) => s + recordAmount(d), 0);
  const wonValue = data.deals.filter((d) => d.status === 'won').reduce((s, d) => s + recordAmount(d), 0);
  const invoiced = data.invoices.reduce((s, i) => s + (Number(pick(i, 'total', 'amount', 'grand_total')) || 0), 0);
  const outstanding = data.invoices.reduce((s, i) => s + invoiceBalance(i), 0);
  const overdueRows = data.invoices.filter((i) => isOverdue(i));
  const collected = data.payments.filter((p) => p.status === 'confirmed')
    .reduce((s, p) => s + recordAmount(p), 0);
  const converted = data.leads.filter((l) => l.status === 'converted').length;
  const kpis = [
    ['kpiLeads', num('open_leads', 'leads', 'leads_count', 'total_leads') ?? openLeads, false],
    ['kpiDeals', num('open_deals', 'deals', 'deals_count', 'total_deals') ?? openDeals, false],
    ['kpiPipelineValue', num('pipeline_value', 'pipeline') ?? pipelineValue, true],
    ['kpiWon', num('won_value', 'won') ?? wonValue, true],
    ['kpiInvoiced', num('invoiced', 'total_invoiced') ?? invoiced, true],
    ['kpiCollected', num('collected', 'total_collected', 'payments_confirmed') ?? collected, true],
    ['kpiOutstanding', num('outstanding', 'balance_due') ?? outstanding, true],
    ['kpiOverdue', num('overdue', 'overdue_amount') ?? overdueRows.reduce((s, i) => s + invoiceBalance(i), 0), true],
  ];
  const stageRows = (() => {
    const raw = pick(src, 'pipeline_by_stage', 'by_stage', 'stages', 'pipeline_stages');
    if (Array.isArray(raw) && raw.length) {
      return raw.map((r) => ({
        label: pick(r, 'name', 'stage', 'label') || statusLabel(t, r.status),
        value: Number(pick(r, 'value', 'total', 'amount', 'count')) || 0,
      }));
    }
    const by = {};
    for (const d of data.deals) {
      const k = pick(d, 'stage_name', 'stage', 'status') || '—';
      by[k] = (by[k] || 0) + recordAmount(d);
    }
    return Object.entries(by).map(([label, value]) => ({ label: statusLabel(t, label), value }));
  })();
  const monthlyRaw = pick(src, 'monthly', 'monthly_activity', 'trend');
  const monthly = Array.isArray(monthlyRaw)
    ? monthlyRaw.map((r) => ({
      label: String(pick(r, 'month', 'label', 'period', 'date') || ''),
      value: Number(pick(r, 'value', 'total', 'amount', 'count', 'invoiced')) || 0,
    })) : [];
  const feed = [...data.activities, ...data.notifications].slice(0, 8);
  // Money is grouped by currency and never summed across currencies; the KPI
  // headline shows the workspace currency, other currencies ride as a hint.
  const moneyGroups = {
    kpiPipelineValue: groupByCurrency(data.deals.filter((d) => !['won', 'lost'].includes(d.status)), recordAmount, currency),
    kpiWon: groupByCurrency(data.deals.filter((d) => d.status === 'won'), recordAmount, currency),
    kpiInvoiced: groupByCurrency(data.invoices, (i) => Number(pick(i, 'total', 'amount', 'grand_total')) || 0, currency),
    kpiCollected: groupByCurrency(data.payments.filter((x) => x.status === 'confirmed'), recordAmount, currency),
    kpiOutstanding: groupByCurrency(data.invoices, invoiceBalance, currency),
    kpiOverdue: groupByCurrency(overdueRows, invoiceBalance, currency),
  };
  const kpiIcons = { kpiLeads: 'leads', kpiDeals: 'deals', kpiPipelineValue: 'reports',
    kpiWon: 'check', kpiInvoiced: 'invoices', kpiCollected: 'payments',
    kpiOutstanding: 'billing', kpiOverdue: 'bell' };
  const hasSample = !!(data.dash.sample_data || data.dash.is_sample || data.dash.has_sample_data
    || ctx.company?.sample_data || ctx.company?.is_sample);
  return (
    <>
      <PageHead t={t} page="dashboard">
        <button type="button" className="btn btn-ghost" onClick={load}>{t('refresh')}</button>
      </PageHead>
      {hasSample && <SampleBanner ctx={ctx} onCleared={load} />}
      <div className="kpi-grid">
        {kpis.map(([k, v, money]) => {
          const groups = money ? moneyGroups[k] : null;
          const headline = groups?.find((g) => g.currency === currency) || groups?.[0];
          const others = groups ? groups.filter((g) => g !== headline) : [];
          return (
            <KpiCard key={k} icon={kpiIcons[k]} label={t(k)}
              value={money
                ? fmtMoney(locale, headline ? headline.total : v, headline?.currency || currency)
                : fmtNumber(locale, v, 0)}
              hint={others.length
                ? others.map((g) => fmtMoney(locale, g.total, g.currency)).join(' · ')
                : undefined} />
          );
        })}
        <KpiCard icon="scoring" label={t('kpiConversion')}
          value={fmtPercent(locale, num('conversion_rate', 'lead_conversion') ?? (data.leads.length ? converted / data.leads.length : 0))} />
      </div>
      <SetupGuide ctx={ctx} />
      <div className="dash-grid">
        <section className="card">
          <h2>{t('chartPipeline')}</h2>
          {stageRows.length ? <Bars rows={stageRows} locale={locale} money={currency} />
            : <p className="muted">{t('noReportData')}</p>}
        </section>
        <section className="card">
          <h2>{monthly.length ? t('chartMonthly') : t('chartCash')}</h2>
          <Bars locale={locale} money={currency} rows={monthly.length ? monthly : [
            { label: t('kpiInvoiced'), value: num('invoiced', 'total_invoiced') ?? invoiced },
            { label: t('kpiCollected'), value: num('collected', 'total_collected') ?? collected },
            { label: t('kpiOutstanding'), value: num('outstanding') ?? outstanding },
            { label: t('kpiOverdue'), value: overdueRows.reduce((s, i) => s + invoiceBalance(i), 0) },
          ]} />
        </section>
        <section className="card">
          <h2>{t('quickActions')}</h2>
          <div className="quick-actions">
            <button type="button" className="btn btn-soft" onClick={() => go('leads')}>{t('newLead')}</button>
            <button type="button" className="btn btn-soft" onClick={() => go('deals')}>{t('newDeal')}</button>
            <button type="button" className="btn btn-soft" onClick={() => go('quotations')}>{t('newQuotation')}</button>
            <button type="button" className="btn btn-soft" onClick={() => go('payments')}>{t('recordPayment')}</button>
            <button type="button" className="btn btn-soft" onClick={() => go('contacts')}>{t('newContact')}</button>
            <button type="button" className="btn btn-soft" onClick={() => go('ai')}>{t('nav_ai')}</button>
          </div>
          <h2 className="card-subhead">{t('upcomingFollowUps')}</h2>
          {overdueRows.length ? (
            <ul className="mini-list">
              {overdueRows.slice(0, 5).map((i) => (
                <li key={i.id}><button type="button" className="link" onClick={() => go('invoices')}>{recordName(i)}</button>
                  <span>{fmtMoney(locale, invoiceBalance(i), i.currency || currency)} · {daysOverdue(i)} {t('daysOverdue')}</span></li>
              ))}
            </ul>
          ) : <p className="muted">{t('noActivity')}</p>}
        </section>
        <section className="card">
          <h2>{t('recentActivity')}</h2>
          {feed.length ? (
            <ul className="mini-list">
              {feed.map((a, i) => (
                <li key={a.id ?? i}>
                  <span>{pick(a, 'title', 'message', 'description', 'action', 'type') || recordName(a)}</span>
                  <span className="muted small">{fmtDateTime(locale, pick(a, 'created_at', 'date', 'timestamp'))}</span>
                </li>
              ))}
            </ul>
          ) : <p className="muted">{t('noActivity')}</p>}
        </section>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- Leads
function Leads({ ctx }) {
  const { t, locale, currency } = ctx;
  const [ctlSeed, setCtlSeed] = useState({ q: '', status: '' });
  const res = useResource('leads', ctlSeed);
  const ctl = useListControls(res.rows);
  useEffect(() => { setCtlSeed({ q: ctl.q, status: ctl.status }); }, [ctl.q, ctl.status]);
  const [editing, setEditing] = useState(null); // {} create, row edit
  const [briefing, setBriefing] = useState(null);
  const [importing, setImporting] = useState(false);
  const fields = [
    { name: 'name', label: t('leadName'), required: true },
    { name: 'company_name', label: ctx.ent.account },
    { name: 'email', label: t('email'), type: 'email' },
    { name: 'phone', label: t('phone'), type: 'tel' },
    { name: 'source', label: t('source'), type: 'select', default: 'website',
      options: LEAD_SOURCES.map((s) => ({ value: s, label: labelFor(t, 'source', s) })) },
    { name: 'status', label: t('status'), type: 'select', default: 'new',
      options: LEAD_STATUSES.map((s) => ({ value: s, label: statusLabel(t, s) })) },
    { name: 'expected_value', label: t('expectedValue'), type: 'number', step: '0.01', min: '0' },
    { name: 'currency', label: t('currency'), type: 'select', default: currency,
      options: currencyOptions(locale, currency) },
    { name: 'notes', label: t('notes'), type: 'textarea', wide: true },
  ];
  const save = (body) => act(ctx, () => (editing?.id
    ? resourceUpdate('leads', editing.id, body) : resourceCreate('leads', body)),
  editing?.id ? 'saved' : 'created', res.reload);
  return (
    <>
      <PageHead t={t} page="leads">
        <button type="button" className="btn btn-ghost" onClick={() => setImporting(true)}>
          <Icon name="upload" size={15} /> {t('importData')}
        </button>
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('newLead')}
        </button>
      </PageHead>
      <Toolbar t={t} ctl={ctl} statuses={LEAD_STATUSES} />
      <StateView t={t} loading={res.loading} error={res.error} onRetry={res.reload}
        empty={!res.loading && !res.error && ctl.filtered.length === 0}
        emptyText={ctl.q || ctl.status ? t('noResults') : undefined} />
      {!res.loading && !res.error && ctl.filtered.length > 0 && (
        <div className="card table-card">
          <table className="table">
            <thead><tr>
              <th>{t('leadName')}</th><th>{ctx.ent.account}</th><th>{t('email')}</th>
              <th>{t('source')}</th><th>{t('expectedValue')}</th><th>{t('score')}</th><th>{t('status')}</th>
              <th>{t('createdAt')}</th><th>{t('actions')}</th>
            </tr></thead>
            <tbody>
              {ctl.paged.items.map((l) => (
                <tr key={l.id}>
                  <td><strong>{recordName(l)}</strong>{l.phone && <div className="muted small">{l.phone}</div>}</td>
                  <td>{l.company_name || '—'}</td>
                  <td>{l.email || '—'}</td>
                  <td>{labelFor(t, 'source', l.source)}</td>
                  <td>{fmtMoney(locale, pick(l, 'expected_value', 'value', 'amount'), l.currency || currency)}</td>
                  <td><ScoreBadge t={t} row={l} /></td>
                  <td><Badge t={t} value={l.status} /></td>
                  <td>{fmtDate(locale, l.created_at)}</td>
                  <td><div className="row-actions">
                    {l.status !== 'converted' && (
                      <button type="button" className="btn btn-soft btn-sm" title={t('convertLeadHint')}
                        onClick={() => act(ctx, () => api.post(`/api/leads/${l.id}/convert`, {}), 'leadConverted', res.reload).catch(() => {})}>
                        {t('convertLead')}
                      </button>
                    )}
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => setBriefing(l)}>{t('briefingTab')}</button>
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(l)}>{t('edit')}</button>
                    <button type="button" className="btn btn-danger btn-sm"
                      onClick={() => window.confirm(t('confirmDelete'))
                        && act(ctx, () => resourceDelete('leads', l.id), 'deleted', res.reload).catch(() => {})}>
                      {t('delete')}
                    </button>
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>
          <Pagination t={t} ctl={ctl} />
        </div>
      )}
      {editing && (
        <FormModal t={t} title={editing.id ? t('editLead') : t('newLead')} fields={fields}
          initial={editing} onClose={() => setEditing(null)} onSubmit={save} />
      )}
      {briefing && (
        <BriefingModal ctx={ctx} entityType="lead" record={briefing} onClose={() => setBriefing(null)} />
      )}
      {importing && (
        <ImportWizard ctx={ctx} defaultEntity="leads"
          onClose={() => setImporting(false)} onDone={res.reload} />
      )}
    </>
  );
}

// ---------------------------------------------------------------- Deals
function stageOf(deal, stages) {
  return stages.find((s) => String(s.id) === String(deal.stage_id)
    || s.key === deal.stage || s.name === deal.stage || s.key === deal.status
    || String(s.id) === String(deal.stage)) || stages[0];
}

function Deals({ ctx }) {
  const { t, locale, currency } = ctx;
  const deals = useResource('deals');
  const stagesRes = useResource('pipeline_stages');
  const customers = useResource('customers');
  const [view, setView] = useState('board');
  const [editing, setEditing] = useState(null);
  const [briefing, setBriefing] = useState(null);
  const [dragId, setDragId] = useState(null);
  const [pipelineStages, setPipelineStages] = useState([]);
  const ctl = useListControls(deals.rows);
  // Stage source order: pipeline_stages resource, then GET /api/deals/pipeline
  // (array, {stages|columns:[...]}, or grouped {stageName:[deals]}), then defaults.
  useEffect(() => {
    let live = true;
    api.get('/api/deals/pipeline').then((data) => {
      if (!live || !data) return;
      let rows = asArray(data?.stages ?? data?.columns ?? data);
      if (!rows.length && data && typeof data === 'object') {
        rows = Object.entries(data)
          .filter(([, v]) => Array.isArray(v))
          .map(([name], i) => ({ key: name, name, position: i + 1 }));
      }
      setPipelineStages(rows
        .map((s, i) => (typeof s === 'string'
          ? { key: s, name: s, position: i + 1 }
          : { ...s, name: s.name || s.stage || s.key || `#${s.id ?? i}` }))
        .filter((s) => s.name));
    }).catch(() => { /* stages resource / defaults still apply */ });
    return () => { live = false; };
  }, []);
  const stages = useMemo(() => {
    const sortStages = (rows) => [...rows].sort((a, b) =>
      (Number(a.position ?? a.order ?? a.sort_order) || 0) - (Number(b.position ?? b.order ?? b.sort_order) || 0));
    if (stagesRes.rows.length) return sortStages(stagesRes.rows);
    if (pipelineStages.length) return sortStages(pipelineStages);
    return DEFAULT_STAGES.map((s) => ({
      ...s, name: messages.en[`status_${s.key}`] ? t(`status_${s.key}`) : s.name,
    }));
  }, [stagesRes.rows, pipelineStages, t]);
  const move = (deal, stage) => {
    if (!stage || stageOf(deal, stages) === stage) return;
    const body = stage.id !== undefined && stage.id !== null
      ? { stage_id: stage.id } : { stage: stage.key || stage.name };
    // Optimistic update, rolled back by reload on failure.
    deals.setRows(deals.rows.map((d) => (d.id === deal.id ? { ...d, ...body, stage: stage.key || stage.name } : d)));
    act(ctx, () => resourceUpdate('deals', deal.id, body), 'saved', deals.reload).catch(() => deals.reload());
  };
  const fields = [
    { name: 'title', label: t('dealTitle'), required: true, wide: true },
    { name: 'customer_id', label: ctx.ent.customer, type: 'select', options: customerOptions(customers.rows) },
    { name: 'customer_name', label: `${ctx.ent.customer} (${t('name')})` },
    { name: 'amount', label: t('amount'), type: 'number', step: '0.01', min: '0' },
    { name: 'currency', label: t('currency'), type: 'select', default: currency,
      options: currencyOptions(locale, currency) },
    { name: 'stage_id', label: t('stage'), type: 'select',
      options: stages.filter((s) => s.id != null).map((s) => ({ value: s.id, label: s.name })) },
    { name: 'probability', label: t('probability'), type: 'number', step: '1', min: '0' },
    { name: 'expected_close_date', label: t('expectedClose'), type: 'date' },
    { name: 'status', label: t('status'), type: 'select', default: 'open',
      options: ['open', 'won', 'lost'].map((s) => ({ value: s, label: statusLabel(t, s) })) },
    { name: 'notes', label: t('notes'), type: 'textarea', wide: true },
  ];
  const save = (body) => {
    const payload = { ...body };
    if (payload.customer_id) payload.customer_id = Number(payload.customer_id) || payload.customer_id;
    if (payload.stage_id) payload.stage_id = Number(payload.stage_id) || payload.stage_id;
    return act(ctx, () => (editing?.id
      ? resourceUpdate('deals', editing.id, payload) : resourceCreate('deals', payload)),
    editing?.id ? 'saved' : 'created', deals.reload);
  };
  const visible = ctl.filtered;
  return (
    <>
      <PageHead t={t} page="deals">
        <div className="segmented" role="group" aria-label={t('listView')}>
          <button type="button" className={view === 'board' ? 'active' : ''} onClick={() => setView('board')}>{t('boardView')}</button>
          <button type="button" className={view === 'list' ? 'active' : ''} onClick={() => setView('list')}>{t('listView')}</button>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('newDeal')}
        </button>
      </PageHead>
      <Toolbar t={t} ctl={ctl} statuses={['open', 'won', 'lost']} />
      <StateView t={t} loading={deals.loading} error={deals.error} onRetry={deals.reload}
        empty={!deals.loading && !deals.error && visible.length === 0}
        emptyText={ctl.q || ctl.status ? t('noResults') : undefined} />
      {!deals.loading && !deals.error && visible.length > 0 && view === 'board' && (
        <>
          <p className="muted small">{t('dragHint')}</p>
          <div className="kanban">
            {stages.map((stage, si) => {
              const col = visible.filter((d) => stageOf(d, stages) === stage);
              const colTotal = col.reduce((s, d) => s + recordAmount(d), 0);
              return (
                <section key={stage.id ?? stage.key ?? si} className="kanban-col"
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={() => {
                    const deal = deals.rows.find((d) => String(d.id) === String(dragId));
                    if (deal) move(deal, stage);
                    setDragId(null);
                  }}>
                  <header>
                    <span className="stage-dot" style={stage.color ? { background: stage.color } : undefined} />
                    <h3>{stage.name}</h3>
                    <span className="muted small">{col.length} {t('dealsCount')}</span>
                  </header>
                  <p className="kanban-total">{fmtMoney(locale, colTotal, currency)}</p>
                  <div className="kanban-cards">
                    {col.map((d) => (
                      <article key={d.id} className="deal-card" draggable
                        onDragStart={() => setDragId(d.id)} onDragEnd={() => setDragId(null)}>
                        <button type="button" className="deal-title" onClick={() => setEditing(d)}>{recordName(d)}</button>
                        <p className="muted small">{pick(d, 'customer_name', 'company_name') || '—'}</p>
                        <p className="deal-amount">{fmtMoney(locale, recordAmount(d), d.currency || currency)}</p>
                        <div className="deal-meta">
                          {d.probability != null && <span>{fmtPercent(locale, d.probability)}</span>}
                          {d.expected_close_date && <span>{fmtDate(locale, d.expected_close_date)}</span>}
                          <ScoreBadge t={t} row={d} />
                          <Badge t={t} value={d.status || 'open'} />
                        </div>
                        <div className="row-actions">
                          <button type="button" className="btn btn-ghost btn-sm" disabled={si === 0}
                            aria-label={t('movePrev')} title={t('movePrev')}
                            onClick={() => move(d, stages[si - 1])}>‹</button>
                          <button type="button" className="btn btn-ghost btn-sm" disabled={si === stages.length - 1}
                            aria-label={t('moveNext')} title={t('moveNext')}
                            onClick={() => move(d, stages[si + 1])}>›</button>
                          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setBriefing(d)}>{t('briefingTab')}</button>
                          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(d)}>{t('edit')}</button>
                          <button type="button" className="btn btn-danger btn-sm"
                            onClick={() => window.confirm(t('confirmDelete'))
                              && act(ctx, () => resourceDelete('deals', d.id), 'deleted', deals.reload).catch(() => {})}>
                            {t('delete')}
                          </button>
                        </div>
                      </article>
                    ))}
                  </div>
                </section>
              );
            })}
          </div>
        </>
      )}
      {!deals.loading && !deals.error && visible.length > 0 && view === 'list' && (
        <div className="card table-card">
          <table className="table">
            <thead><tr><th>{t('dealTitle')}</th><th>{ctx.ent.customer}</th><th>{t('stage')}</th>
              <th>{t('amount')}</th><th>{t('score')}</th><th>{t('probability')}</th><th>{t('expectedClose')}</th>
              <th>{t('status')}</th><th>{t('actions')}</th></tr></thead>
            <tbody>
              {ctl.paged.items.map((d) => (
                <tr key={d.id}>
                  <td><strong>{recordName(d)}</strong></td>
                  <td>{pick(d, 'customer_name', 'company_name') || '—'}</td>
                  <td>{stageOf(d, stages)?.name || '—'}</td>
                  <td>{fmtMoney(locale, recordAmount(d), d.currency || currency)}</td>
                  <td><ScoreBadge t={t} row={d} /></td>
                  <td>{d.probability != null ? fmtPercent(locale, d.probability) : '—'}</td>
                  <td>{fmtDate(locale, d.expected_close_date)}</td>
                  <td><Badge t={t} value={d.status || 'open'} /></td>
                  <td><div className="row-actions">
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => setBriefing(d)}>{t('briefingTab')}</button>
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(d)}>{t('edit')}</button>
                    <button type="button" className="btn btn-danger btn-sm"
                      onClick={() => window.confirm(t('confirmDelete'))
                        && act(ctx, () => resourceDelete('deals', d.id), 'deleted', deals.reload).catch(() => {})}>{t('delete')}</button>
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>
          <Pagination t={t} ctl={ctl} />
        </div>
      )}
      {briefing && (
        <BriefingModal ctx={ctx} entityType="deal" record={briefing} onClose={() => setBriefing(null)} />
      )}
      {editing && (
        <FormModal t={t} title={editing.id ? t('editDeal') : t('newDeal')} fields={fields}
          initial={{ ...editing, title: editing.title || editing.name || '' }}
          onClose={() => setEditing(null)} onSubmit={save} />
      )}
    </>
  );
}

// ---------------------------------------------------------------- Quotations
function QuotationEditor({ ctx, initial, customers, onClose, onSaved }) {
  const { t, locale, currency } = ctx;
  const [form, setForm] = useState({
    title: initial.title || initial.name || '',
    customer_id: initial.customer_id || '',
    customer_name: initial.customer_name || '',
    status: initial.status || 'draft',
    valid_until: (initial.valid_until || '').slice(0, 10),
    currency: initial.currency || currency,
    discount: initial.discount ?? 0,
    tax_rate: initial.tax_rate ?? initial.tax_percent ?? 0,
    notes: initial.notes || '',
  });
  const [items, setItems] = useState(initial._items?.length
    ? initial._items.map((i) => ({
      id: i.id, description: i.description || i.name || '',
      quantity: i.quantity ?? 1, unit_price: i.unit_price ?? i.price ?? 0,
    }))
    : [{ description: '', quantity: 1, unit_price: 0 }]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const totals = quotationTotals(items, { discount: form.discount, taxRate: form.tax_rate });
  const setItem = (idx, k, v) => setItems(items.map((it, i) => (i === idx ? { ...it, [k]: v } : it)));
  const save = async (e) => {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const body = {
        title: form.title, customer_name: form.customer_name || undefined,
        customer_id: form.customer_id ? (Number(form.customer_id) || form.customer_id) : undefined,
        status: form.status, valid_until: form.valid_until || undefined,
        currency: form.currency, discount: Number(form.discount) || 0,
        tax_rate: Number(form.tax_rate) || 0, notes: form.notes || undefined,
        subtotal: totals.subtotal, tax_amount: totals.tax, total: totals.total,
      };
      const saved = initial.id
        ? await resourceUpdate('quotations', initial.id, body)
        : await resourceCreate('quotations', body);
      const qid = saved?.id ?? initial.id;
      if (qid) {
        // Replace line items: delete previous, create current.
        const existing = initial._items || [];
        for (const old of existing) {
          if (old.id) { try { await resourceDelete('quotation_items', old.id); } catch { /* keep going */ } }
        }
        for (const it of items.filter((i) => i.description.trim())) {
          await resourceCreate('quotation_items', {
            quotation_id: qid, description: it.description,
            quantity: Number(it.quantity) || 0, unit_price: Number(it.unit_price) || 0,
            total: lineTotal(it),
          });
        }
      }
      ctx.notify(t(initial.id ? 'saved' : 'created'));
      onSaved(); onClose();
    } catch (err) { setError(errText(err, t)); }
    finally { setBusy(false); }
  };
  return (
    <Modal title={initial.id ? t('editQuotation') : t('newQuotation')} onClose={onClose} wide>
      <form onSubmit={save} className="form-grid">
        <label className="field field-wide"><span>{t('title')} *</span>
          <input required value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
        <label className="field"><span>{ctx.ent.customer}</span>
          <select value={form.customer_id} onChange={(e) => setForm({ ...form, customer_id: e.target.value })}>
            <option value="">{t('select')}</option>
            {customerOptions(customers).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select></label>
        <label className="field"><span>{ctx.ent.customer} ({t('name')})</span>
          <input value={form.customer_name} onChange={(e) => setForm({ ...form, customer_name: e.target.value })} /></label>
        <label className="field"><span>{t('status')}</span>
          <select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })}>
            {QUOTATION_STATUSES.map((s) => <option key={s} value={s}>{statusLabel(t, s)}</option>)}
          </select></label>
        <label className="field"><span>{t('validUntil')}</span>
          <input type="date" value={form.valid_until} onChange={(e) => setForm({ ...form, valid_until: e.target.value })} /></label>
        <label className="field"><span>{t('currency')}</span>
          <select value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value })}>
            {currencyOptions(locale, form.currency).map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>))}
          </select></label>
        <div className="field field-wide">
          <span>{t('items')}</span>
          <table className="table items-table">
            <thead><tr><th>{t('itemDescription')}</th><th>{t('quantity')}</th>
              <th>{t('unitPrice')}</th><th>{t('lineTotal')}</th><th /></tr></thead>
            <tbody>
              {items.map((it, idx) => (
                <tr key={idx}>
                  <td><input value={it.description} aria-label={t('itemDescription')}
                    onChange={(e) => setItem(idx, 'description', e.target.value)} /></td>
                  <td><input type="number" step="0.01" min="0" value={it.quantity} aria-label={t('quantity')}
                    onChange={(e) => setItem(idx, 'quantity', e.target.value)} /></td>
                  <td><input type="number" step="0.01" min="0" value={it.unit_price} aria-label={t('unitPrice')}
                    onChange={(e) => setItem(idx, 'unit_price', e.target.value)} /></td>
                  <td>{fmtMoney(locale, lineTotal(it), form.currency)}</td>
                  <td><button type="button" className="btn btn-danger btn-sm" aria-label={t('removeItem')}
                    disabled={items.length === 1}
                    onClick={() => setItems(items.filter((_, i) => i !== idx))}>×</button></td>
                </tr>
              ))}
            </tbody>
          </table>
          <button type="button" className="btn btn-soft btn-sm"
            onClick={() => setItems([...items, { description: '', quantity: 1, unit_price: 0 }])}>
            <Icon name="plus" size={14} /> {t('addItem')}
          </button>
        </div>
        <label className="field"><span>{t('discount')}</span>
          <input type="number" step="0.01" min="0" value={form.discount}
            onChange={(e) => setForm({ ...form, discount: e.target.value })} /></label>
        <label className="field"><span>{t('taxRate')}</span>
          <input type="number" step="0.01" min="0" value={form.tax_rate}
            onChange={(e) => setForm({ ...form, tax_rate: e.target.value })} /></label>
        <dl className="totals field-wide">
          <div><dt>{t('subtotal')}</dt><dd>{fmtMoney(locale, totals.subtotal, form.currency)}</dd></div>
          <div><dt>{t('discount')}</dt><dd>−{fmtMoney(locale, totals.discount, form.currency)}</dd></div>
          <div><dt>{t('taxAmount')}</dt><dd>{fmtMoney(locale, totals.tax, form.currency)}</dd></div>
          <div className="totals-grand"><dt>{t('grandTotal')}</dt><dd>{fmtMoney(locale, totals.total, form.currency)}</dd></div>
        </dl>
        <label className="field field-wide"><span>{t('notes')}</span>
          <textarea rows={2} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} /></label>
        {error && <p className="form-error field-wide" role="alert">{error}</p>}
        <div className="form-actions field-wide">
          <button type="button" className="btn btn-ghost" onClick={onClose}>{t('cancel')}</button>
          <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? t('loading') : t('save')}</button>
        </div>
      </form>
    </Modal>
  );
}

function Quotations({ ctx }) {
  const { t, locale, currency } = ctx;
  const res = useResource('quotations');
  const customers = useResource('customers');
  const ctl = useListControls(res.rows);
  const [editing, setEditing] = useState(null);
  const openEditor = async (q) => {
    if (!q.id) { setEditing(q); return; }
    let items = q.items || q.quotation_items || [];
    if (!items.length) {
      try {
        const all = asArray(await resourceList('quotation_items', { quotation_id: q.id }));
        items = all.filter((i) => String(i.quotation_id) === String(q.id));
        if (!items.length && all.length && all.every((i) => i.quotation_id == null)) items = [];
      } catch { items = []; }
    }
    setEditing({ ...q, _items: items });
  };
  return (
    <>
      <PageHead t={t} page="quotations">
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('newQuotation')}
        </button>
      </PageHead>
      <Toolbar t={t} ctl={ctl} statuses={QUOTATION_STATUSES} />
      <StateView t={t} loading={res.loading} error={res.error} onRetry={res.reload}
        empty={!res.loading && !res.error && ctl.filtered.length === 0}
        emptyText={ctl.q || ctl.status ? t('noResults') : undefined} />
      {!res.loading && !res.error && ctl.filtered.length > 0 && (
        <div className="card table-card">
          <table className="table">
            <thead><tr><th>{t('quotationNumber')}</th><th>{t('title')}</th><th>{t('customer')}</th>
              <th>{t('grandTotal')}</th><th>{t('validUntil')}</th><th>{t('status')}</th><th>{t('actions')}</th></tr></thead>
            <tbody>
              {ctl.paged.items.map((q) => (
                <tr key={q.id}>
                  <td>{pick(q, 'number', 'quotation_number') || `#${q.id}`}</td>
                  <td><strong>{pick(q, 'title', 'name') || '—'}</strong></td>
                  <td>{q.customer_name || '—'}</td>
                  <td>{fmtMoney(locale, pick(q, 'total', 'grand_total', 'amount'), q.currency || currency)}</td>
                  <td>{fmtDate(locale, q.valid_until)}</td>
                  <td><Badge t={t} value={q.status} /></td>
                  <td><div className="row-actions">
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => openEditor(q)}>{t('edit')}</button>
                    <button type="button" className="btn btn-ghost btn-sm"
                      onClick={() => act(ctx, () => downloadBlob(`/api/quotations/${q.id}/pdf`, `quotation-${q.id}.pdf`)).catch(() => {})}>
                      {t('downloadPdf')}
                    </button>
                    <button type="button" className="btn btn-soft btn-sm"
                      onClick={() => act(ctx, () => api.post(`/api/quotations/${q.id}/convert-invoice`, {}), 'quotationConverted', res.reload).catch(() => {})}>
                      {t('convertToInvoice')}
                    </button>
                    <button type="button" className="btn btn-danger btn-sm"
                      onClick={() => window.confirm(t('confirmDelete'))
                        && act(ctx, () => resourceDelete('quotations', q.id), 'deleted', res.reload).catch(() => {})}>{t('delete')}</button>
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>
          <Pagination t={t} ctl={ctl} />
        </div>
      )}
      {editing && (
        <QuotationEditor ctx={ctx} initial={editing} customers={customers.rows}
          onClose={() => setEditing(null)} onSaved={res.reload} />
      )}
    </>
  );
}

// ---------------------------------------------------------------- Invoices
function Invoices({ ctx }) {
  const { t, locale, currency } = ctx;
  const [tab, setTab] = useState('all');
  const res = useResource('invoices');
  const customers = useResource('customers');
  const [overdue, setOverdue] = useState(null);
  const [editing, setEditing] = useState(null);
  useEffect(() => {
    if (tab !== 'overdue') return;
    let live = true;
    api.get('/api/invoices/overdue')
      .then((d) => { if (live) setOverdue(asArray(d)); })
      .catch(() => { if (live) setOverdue(res.rows.filter((i) => isOverdue(i))); });
    return () => { live = false; };
  }, [tab, res.rows]);
  const rows = tab === 'overdue' ? (overdue ?? res.rows.filter((i) => isOverdue(i))) : res.rows;
  const ctl = useListControls(rows);
  const fields = [
    { name: 'customer_id', label: ctx.ent.customer, type: 'select', options: customerOptions(customers.rows) },
    { name: 'customer_name', label: `${ctx.ent.customer} (${t('name')})` },
    { name: 'total', label: t('grandTotal'), type: 'number', step: '0.01', min: '0', required: true },
    { name: 'currency', label: t('currency'), type: 'select', default: currency,
      options: currencyOptions(locale, currency) },
    { name: 'issue_date', label: t('issueDate'), type: 'date' },
    { name: 'due_date', label: t('dueDate'), type: 'date' },
    { name: 'status', label: t('status'), type: 'select', default: 'issued',
      options: INVOICE_STATUSES.map((s) => ({ value: s, label: statusLabel(t, s) })) },
    { name: 'notes', label: t('notes'), type: 'textarea', wide: true },
  ];
  const save = (body) => {
    const payload = { ...body };
    if (payload.customer_id) payload.customer_id = Number(payload.customer_id) || payload.customer_id;
    return act(ctx, () => (editing?.id
      ? resourceUpdate('invoices', editing.id, payload) : resourceCreate('invoices', payload)),
    editing?.id ? 'saved' : 'created', res.reload);
  };
  return (
    <>
      <PageHead t={t} page="invoices">
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('newInvoice')}
        </button>
      </PageHead>
      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={tab === 'all'}
          className={tab === 'all' ? 'active' : ''} onClick={() => setTab('all')}>{t('allInvoices')}</button>
        <button type="button" role="tab" aria-selected={tab === 'overdue'}
          className={tab === 'overdue' ? 'active' : ''} onClick={() => setTab('overdue')}>{t('overdueTab')}</button>
      </div>
      <Toolbar t={t} ctl={ctl} statuses={INVOICE_STATUSES} />
      <StateView t={t} loading={res.loading} error={res.error} onRetry={res.reload}
        empty={!res.loading && !res.error && ctl.filtered.length === 0}
        emptyText={ctl.q || ctl.status ? t('noResults') : undefined} />
      {!res.loading && !res.error && ctl.filtered.length > 0 && (
        <div className="card table-card">
          <table className="table">
            <thead><tr><th>{t('invoiceNumber')}</th><th>{t('customer')}</th><th>{t('grandTotal')}</th>
              <th>{t('paidAmount')}</th><th>{t('balance')}</th><th>{t('dueDate')}</th>
              <th>{t('status')}</th><th>{t('actions')}</th></tr></thead>
            <tbody>
              {ctl.paged.items.map((i) => {
                const od = isOverdue(i);
                return (
                  <tr key={i.id} className={od ? 'row-overdue' : ''}>
                    <td>{pick(i, 'number', 'invoice_number') || `#${i.id}`}</td>
                    <td><strong>{i.customer_name || recordName(i)}</strong></td>
                    <td>{fmtMoney(locale, pick(i, 'total', 'amount', 'grand_total'), i.currency || currency)}</td>
                    <td>{fmtMoney(locale, pick(i, 'paid_amount', 'amount_paid', 'paid'), i.currency || currency)}</td>
                    <td><strong>{fmtMoney(locale, invoiceBalance(i), i.currency || currency)}</strong></td>
                    <td>{fmtDate(locale, i.due_date)}
                      {od && <div className="danger-text small">{daysOverdue(i)} {t('daysOverdue')}</div>}</td>
                    <td><Badge t={t} value={od && i.status !== 'overdue' ? 'overdue' : i.status} /></td>
                    <td><div className="row-actions">
                      {invoiceBalance(i) > 0 && (
                        <button type="button" className="btn btn-soft btn-sm"
                          onClick={() => act(ctx, () => api.post(`/api/invoices/${i.id}/follow-up`, {}), 'followUpSent', res.reload).catch(() => {})}>
                          {t('followUp')}
                        </button>
                      )}
                      <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(i)}>{t('edit')}</button>
                      <button type="button" className="btn btn-danger btn-sm"
                        onClick={() => window.confirm(t('confirmDelete'))
                          && act(ctx, () => resourceDelete('invoices', i.id), 'deleted', res.reload).catch(() => {})}>{t('delete')}</button>
                    </div></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <Pagination t={t} ctl={ctl} />
        </div>
      )}
      {editing && (
        <FormModal t={t} title={editing.id ? t('editInvoice') : t('newInvoice')} fields={fields}
          initial={{ ...editing, total: pick(editing, 'total', 'amount', 'grand_total') ?? '',
            issue_date: (editing.issue_date || '').slice(0, 10), due_date: (editing.due_date || '').slice(0, 10) }}
          onClose={() => setEditing(null)} onSubmit={save} />
      )}
    </>
  );
}

// ---------------------------------------------------------------- Payments
function Payments({ ctx }) {
  const { t, locale, currency, user } = ctx;
  const [tab, setTab] = useState('queue');
  const res = useResource('payments');
  const invoices = useResource('invoices');
  const [editing, setEditing] = useState(null);
  const canAct = canConfirmPayments(user);
  const pending = res.rows.filter((p) => ['pending', 'pending_confirmation'].includes(p.status));
  const rows = tab === 'queue' ? pending : res.rows;
  const ctl = useListControls(rows);
  const fields = [
    { name: 'invoice_id', label: t('invoice'), type: 'select',
      options: invoices.rows.map((i) => ({
        value: i.id,
        label: `${pick(i, 'number', 'invoice_number') || `#${i.id}`} — ${i.customer_name || ''} (${fmtMoney(locale, invoiceBalance(i), i.currency || currency)})`,
      })) },
    { name: 'customer_name', label: `${ctx.ent.customer} (${t('name')})` },
    { name: 'amount', label: t('amount'), type: 'number', step: '0.01', min: '0', required: true },
    { name: 'currency', label: t('currency'), type: 'select', default: currency,
      options: currencyOptions(locale, currency) },
    { name: 'method', label: t('paymentMethod'), type: 'select', default: 'bank_transfer',
      options: PAYMENT_METHODS.map((m) => ({ value: m, label: labelFor(t, 'method', m) })) },
    { name: 'reference', label: t('reference') },
    { name: 'date', label: t('date'), type: 'date' },
    { name: 'notes', label: t('notes'), type: 'textarea', wide: true },
  ];
  const save = (body) => {
    const payload = { ...body };
    if (payload.invoice_id) payload.invoice_id = Number(payload.invoice_id) || payload.invoice_id;
    return act(ctx, () => (editing?.id
      ? resourceUpdate('payments', editing.id, payload)
      : api.post('/api/payments', payload)),
    editing?.id ? 'saved' : 'created', res.reload);
  };
  const decide = (p, action, key) => act(ctx,
    () => api.post(`/api/payments/${p.id}/${action}`, {}), key, res.reload).catch(() => {});
  return (
    <>
      <PageHead t={t} page="payments">
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('recordPayment')}
        </button>
      </PageHead>
      {!canAct && <p className="notice" role="note">{t('accountantOnly')}</p>}
      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={tab === 'queue'}
          className={tab === 'queue' ? 'active' : ''} onClick={() => setTab('queue')}>
          {t('confirmationQueue')} ({fmtNumber(locale, pending.length, 0)})
        </button>
        <button type="button" role="tab" aria-selected={tab === 'all'}
          className={tab === 'all' ? 'active' : ''} onClick={() => setTab('all')}>{t('allPayments')}</button>
      </div>
      <Toolbar t={t} ctl={ctl} statuses={tab === 'all' ? PAYMENT_STATUSES : null} />
      <StateView t={t} loading={res.loading} error={res.error} onRetry={res.reload}
        empty={!res.loading && !res.error && ctl.filtered.length === 0}
        emptyText={tab === 'queue' && !ctl.q ? t('queueEmpty') : ctl.q ? t('noResults') : undefined} />
      {!res.loading && !res.error && ctl.filtered.length > 0 && (
        <div className="card table-card">
          <table className="table">
            <thead><tr><th>{t('date')}</th><th>{t('customer')}</th><th>{t('invoice')}</th>
              <th>{t('amount')}</th><th>{t('paymentMethod')}</th><th>{t('reference')}</th>
              <th>{t('status')}</th><th>{t('actions')}</th></tr></thead>
            <tbody>
              {ctl.paged.items.map((p) => (
                <tr key={p.id}>
                  <td>{fmtDate(locale, pick(p, 'date', 'paid_at', 'created_at'))}</td>
                  <td><strong>{p.customer_name || '—'}</strong>
                    {p.recorded_by && <div className="muted small">{t('recordedBy')}: {p.recorded_by}</div>}</td>
                  <td>{p.invoice_number || (p.invoice_id ? `#${p.invoice_id}` : '—')}</td>
                  <td><strong>{fmtMoney(locale, recordAmount(p), p.currency || currency)}</strong></td>
                  <td>{labelFor(t, 'method', p.method)}</td>
                  <td>{p.reference || '—'}</td>
                  <td><Badge t={t} value={p.status} /></td>
                  <td><div className="row-actions">
                    {['pending', 'pending_confirmation'].includes(p.status) && (
                      <>
                        <button type="button" className="btn btn-primary btn-sm" disabled={!canAct}
                          title={canAct ? '' : t('accountantOnly')}
                          onClick={() => decide(p, 'confirm', 'paymentConfirmed')}>{t('confirm')}</button>
                        <button type="button" className="btn btn-danger btn-sm" disabled={!canAct}
                          title={canAct ? '' : t('accountantOnly')}
                          onClick={() => decide(p, 'reject', 'paymentRejected')}>{t('reject')}</button>
                      </>
                    )}
                    {p.status === 'confirmed' && (
                      <button type="button" className="btn btn-ghost btn-sm" disabled={!canAct}
                        title={canAct ? '' : t('accountantOnly')}
                        onClick={() => decide(p, 'reverse', 'paymentReversed')}>{t('reverse')}</button>
                    )}
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(p)}>{t('edit')}</button>
                    <button type="button" className="btn btn-danger btn-sm"
                      onClick={() => window.confirm(t('confirmDelete'))
                        && act(ctx, () => resourceDelete('payments', p.id), 'deleted', res.reload).catch(() => {})}>{t('delete')}</button>
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>
          <Pagination t={t} ctl={ctl} />
        </div>
      )}
      {editing && (
        <FormModal t={t} title={editing.id ? t('editPayment') : t('recordPayment')} fields={fields}
          initial={{ ...editing, date: (pick(editing, 'date', 'paid_at') || '').slice(0, 10) }}
          onClose={() => setEditing(null)} onSubmit={save} />
      )}
    </>
  );
}

// ---------------------------------------------------------------- Reports
function Reports({ ctx }) {
  const { t, locale, currency } = ctx;
  const [filters, setFilters] = useState({ date_from: '', date_to: '', status: '' });
  const [applied, setApplied] = useState({});
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const load = useCallback(async (params) => {
    setLoading(true); setError(null);
    try { setData(await api.get(`/api/reports/summary${buildQuery(params)}`)); }
    catch (e) {
      if (e.kind === 'unauthorized') window.dispatchEvent(new CustomEvent('nova-auth-expired'));
      setError(e);
    } finally { setLoading(false); }
  }, []);
  useEffect(() => { load(applied); }, [applied, load]);
  const scalars = data ? flattenObject(data).filter(([path, v]) => typeof v === 'number'
    && !(data.by_currency && !path.startsWith('by_currency')
      && /value|amount|total_sales|invoiced|collected|outstanding|overdue|revenue|balance/.test(path)
      && !/count|rate/.test(path))) : [];
  const tables = data && typeof data === 'object'
    ? Object.entries(data).filter(([, v]) => Array.isArray(v) && v.length && typeof v[0] === 'object')
    : [];
  const metricLabel = (path) => {
    const last = path.split('.').pop();
    const key = `kpi${last.split('_').filter(Boolean).map((w) => w[0].toUpperCase() + w.slice(1)).join('')}`;
    if (messages.en[key]) return t(key);
    if (messages.en[last]) return t(last);
    return last.replace(/_/g, ' ');
  };
  return (
    <>
      <PageHead t={t} page="reports">
        <button type="button" className="btn btn-primary"
          onClick={() => act(ctx, () => downloadBlob(
            `/api/reports/export.csv${buildQuery(applied)}`, 'nova-crm-report.csv')).catch(() => {})}>
          {t('exportCsv')}
        </button>
      </PageHead>
      <form className="toolbar" onSubmit={(e) => { e.preventDefault(); setApplied({ ...filters }); }}>
        <label className="inline-field"><span>{t('dateFrom')}</span>
          <input type="date" value={filters.date_from}
            onChange={(e) => setFilters({ ...filters, date_from: e.target.value })} /></label>
        <label className="inline-field"><span>{t('dateTo')}</span>
          <input type="date" value={filters.date_to}
            onChange={(e) => setFilters({ ...filters, date_to: e.target.value })} /></label>
        <select value={filters.status} aria-label={t('status')}
          onChange={(e) => setFilters({ ...filters, status: e.target.value })}>
          <option value="">{t('allStatuses')}</option>
          {[...LEAD_STATUSES, 'won', 'paid', 'overdue', 'confirmed'].map((s) => (
            <option key={s} value={s}>{statusLabel(t, s)}</option>
          ))}
        </select>
        <button type="submit" className="btn btn-soft">{t('applyFilters')}</button>
        <button type="button" className="btn btn-ghost"
          onClick={() => { setFilters({ date_from: '', date_to: '', status: '' }); setApplied({}); }}>
          {t('clearFilters')}
        </button>
      </form>
      <StateView t={t} loading={loading} error={error} onRetry={() => load(applied)}
        empty={!loading && !error && !scalars.length && !tables.length} emptyText={t('noReportData')} />
      {!loading && !error && scalars.length > 0 && (
        <div className="kpi-grid">
          {scalars.slice(0, 12).map(([path, v]) => (
            <div key={path} className="kpi-card">
              <span>{metricLabel(path)}</span>
              <strong>{/rate|percent|conversion/.test(path) ? fmtPercent(locale, v)
                : /value|amount|total|invoiced|collected|outstanding|overdue|revenue|balance/.test(path)
                  ? fmtMoney(locale, v, currency) : fmtNumber(locale, v)}</strong>
            </div>
          ))}
        </div>
      )}
      <ForecastSection ctx={ctx} />
      <ReportsByCurrency ctx={ctx} />
      {!loading && !error && tables.map(([name, rows]) => {
        const cols = [...new Set(rows.flatMap((r) => Object.keys(r)))].slice(0, 6);
        const heading = name.includes('stage') ? t('reportByStage')
          : name.includes('customer') ? t('reportTopCustomers')
            : name.includes('status') ? t('reportByStatus') : name.replace(/_/g, ' ');
        return (
          <section key={name} className="card table-card">
            <h2 className="card-title">{heading}</h2>
            <table className="table">
              <thead><tr>{cols.map((c) => <th key={c}>{c.replace(/_/g, ' ')}</th>)}</tr></thead>
              <tbody>
                {rows.slice(0, 20).map((r, i) => (
                  <tr key={r.id ?? i}>
                    {cols.map((c) => (
                      <td key={c}>{typeof r[c] === 'number'
                        ? (/value|amount|total/.test(c) ? fmtMoney(locale, r[c], currency) : fmtNumber(locale, r[c]))
                        : String(r[c] ?? '—')}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        );
      })}
    </>
  );
}

function ReportsByCurrency({ ctx }) {
  const { t, locale, currency } = ctx;
  const deals = useResource('deals');
  const invoices = useResource('invoices');
  const payments = useResource('payments');
  const sections = [
    ['kpiPipelineValue', groupByCurrency(deals.rows.filter((d) => !['won', 'lost'].includes(d.status)), recordAmount, currency)],
    ['kpiInvoiced', groupByCurrency(invoices.rows, (i) => Number(pick(i, 'total', 'amount', 'grand_total')) || 0, currency)],
    ['kpiCollected', groupByCurrency(payments.rows.filter((x) => x.status === 'confirmed'), recordAmount, currency)],
    ['kpiOutstanding', groupByCurrency(invoices.rows, invoiceBalance, currency)],
  ];
  return (
    <section className="card">
      <span className="eyebrow eyebrow-dark">{t('byCurrency')}</span>
      <h2>{t('reportSummary')} · {t('currency')}</h2>
      <div className="dash-grid">
        {sections.map(([k, groups]) => (
          <div key={k}>
            <h3>{t(k)}</h3>
            <MoneyGroups locale={locale} groups={groups} emptyText={t('noReportData')} />
          </div>
        ))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- Settings
function Settings({ ctx }) {
  const { t } = ctx;
  const [tab, setTab] = useState('company');
  const tabs = [
    ['company', 'settingsCompany'], ['workspace', 'settingsWorkspace'], ['team', 'settingsTeam'],
    ['stages', 'settingsStages'], ['fields', 'settingsFields'], ['features', 'settingsFeatures'],
    ['hosting', 'settingsHosting'], ['setup', 'settingsSetup'], ['audit', 'settingsAudit'],
  ];
  return (
    <>
      <PageHead t={t} page="settings" />
      <div className="tabs tabs-scroll" role="tablist">
        {tabs.map(([id, k]) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id}
            className={tab === id ? 'active' : ''} onClick={() => setTab(id)}>{t(k)}</button>
        ))}
      </div>
      {tab === 'company' && <CompanySettings ctx={ctx} />}
      {tab === 'workspace' && <WorkspaceSettings ctx={ctx} />}
      {tab === 'fields' && <section className="card"><CustomFields ctx={ctx} /></section>}
      {tab === 'setup' && <SetupGuide ctx={ctx} />}
      {tab === 'team' && <TeamSettings ctx={ctx} />}
      {tab === 'stages' && <StageSettings ctx={ctx} />}
      {tab === 'features' && <FeatureSettings ctx={ctx} />}
      {tab === 'hosting' && <HostingSettings ctx={ctx} />}
      {tab === 'audit' && <AuditSettings ctx={ctx} />}
    </>
  );
}

function CompanySettings({ ctx }) {
  const { t, company } = ctx;
  const ep = useEndpoint('/api/settings');
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (ep.data && !form) {
      const s = ep.data.settings || ep.data;
      setForm({
        company_name: pick(s, 'company_name', 'name') || company?.name || '',
        email: s.email || '', phone: s.phone || '', address: s.address || '',
        tax_id: s.tax_id || '', default_currency: pick(s, 'default_currency', 'currency') || 'USD',
        default_tax_rate: pick(s, 'default_tax_rate', 'tax_rate') ?? 0,
        language: s.language || ctx.locale,
      });
    }
  }, [ep.data, form, company, ctx.locale]);
  if (ep.loading || ep.error || !form) {
    return <StateView t={t} loading={ep.loading} error={ep.error} onRetry={ep.reload} />;
  }
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });
  const submit = async (e) => {
    e.preventDefault(); setBusy(true);
    try {
      await act(ctx, () => api.patch('/api/settings', {
        ...form, default_tax_rate: Number(form.default_tax_rate) || 0,
      }), 'saved', ep.reload);
    } catch { /* toast shown */ } finally { setBusy(false); }
  };
  return (
    <section className="card">
      <p className="muted">{t('companySettingsHint')}</p>
      <form onSubmit={submit} className="form-grid">
        <label className="field"><span>{t('companyName')}</span>
          <input value={form.company_name} onChange={set('company_name')} /></label>
        <label className="field"><span>{t('email')}</span>
          <input type="email" value={form.email} onChange={set('email')} /></label>
        <label className="field"><span>{t('phone')}</span>
          <input value={form.phone} onChange={set('phone')} /></label>
        <label className="field"><span>{t('taxId')}</span>
          <input value={form.tax_id} onChange={set('tax_id')} /></label>
        <label className="field field-wide"><span>{t('address')}</span>
          <input value={form.address} onChange={set('address')} /></label>
        <label className="field"><span>{t('defaultCurrency')}</span>
          <select value={form.default_currency} onChange={set('default_currency')}>
            {currencyOptions(ctx.locale, form.default_currency).map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>))}
          </select>
          <small className="muted">{t('currencyHint')}</small></label>
        <label className="field"><span>{t('defaultTaxRate')}</span>
          <input type="number" step="0.01" min="0" value={form.default_tax_rate} onChange={set('default_tax_rate')} /></label>
        <label className="field"><span>{t('language')}</span>
          <select value={form.language} onChange={set('language')}>
            {LOCALES.map((l) => <option key={l} value={l}>{LOCALE_NAMES[l]}</option>)}
          </select></label>
        <div className="form-actions field-wide">
          <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? t('loading') : t('save')}</button>
        </div>
      </form>
    </section>
  );
}

function TeamSettings({ ctx }) {
  const { t, locale } = ctx;
  const ep = useEndpoint('/api/team/invite');
  const [inviting, setInviting] = useState(false);
  const members = asArray(ep.data?.members ?? ep.data?.team ?? ep.data);
  const fields = [
    { name: 'full_name', label: t('fullName') },
    { name: 'email', label: t('email'), type: 'email', required: true },
    { name: 'role', label: t('role'), type: 'select', default: 'sales',
      options: ROLES.map((r) => ({ value: r, label: labelFor(t, 'role', r) })) },
  ];
  return (
    <section className="card">
      <div className="card-head-row">
        <p className="muted">{t('rolesHint')}</p>
        <button type="button" className="btn btn-primary" onClick={() => setInviting(true)}>
          <Icon name="plus" size={16} /> {t('inviteMember')}
        </button>
      </div>
      <div className="role-chips">
        {ROLES.map((r) => <span key={r} className="badge badge-info">{labelFor(t, 'role', r)}</span>)}
      </div>
      <StateView t={t} loading={ep.loading} error={ep.error} onRetry={ep.reload}
        empty={!ep.loading && !ep.error && members.length === 0} emptyText={t('teamEmpty')} />
      {!ep.loading && !ep.error && members.length > 0 && (
        <table className="table">
          <thead><tr><th>{t('name')}</th><th>{t('email')}</th><th>{t('role')}</th>
            <th>{t('status')}</th><th>{t('createdAt')}</th></tr></thead>
          <tbody>
            {members.map((m, i) => (
              <tr key={m.id ?? i}>
                <td><span className="avatar">{initials(recordName(m))}</span> <strong>{recordName(m)}</strong></td>
                <td>{m.email || '—'}</td>
                <td>{labelFor(t, 'role', m.role)}</td>
                <td>{m.status ? <Badge t={t} value={m.status} /> : '—'}</td>
                <td>{fmtDate(locale, m.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {inviting && (
        <FormModal t={t} title={t('inviteMember')} fields={fields} initial={{}}
          onClose={() => setInviting(false)}
          onSubmit={(body) => act(ctx, () => api.post('/api/team/invite', body), 'inviteSent', ep.reload)} />
      )}
    </section>
  );
}

function StageSettings({ ctx }) {
  const { t } = ctx;
  const res = useResource('pipeline_stages');
  const [editing, setEditing] = useState(null);
  const stages = [...res.rows].sort((a, b) =>
    (Number(a.position ?? a.order ?? a.sort_order) || 0) - (Number(b.position ?? b.order ?? b.sort_order) || 0));
  const fields = [
    { name: 'name', label: t('stageName'), required: true },
    { name: 'position', label: t('stageOrder'), type: 'number', step: '1', min: '0' },
    { name: 'color', label: t('stageColor'), type: 'color', default: '#6d5cff' },
    { name: 'probability', label: t('probability'), type: 'number', step: '1', min: '0' },
  ];
  const moveStage = async (idx, dir) => {
    const a = stages[idx]; const b = stages[idx + dir];
    if (!a || !b) return;
    const pa = Number(a.position ?? idx + 1); const pb = Number(b.position ?? idx + dir + 1);
    await act(ctx, async () => {
      await resourceUpdate('pipeline_stages', a.id, { position: pb });
      await resourceUpdate('pipeline_stages', b.id, { position: pa });
    }, 'saved', res.reload).catch(() => {});
  };
  return (
    <section className="card">
      <div className="card-head-row">
        <p className="muted">{t('stagesHint')}</p>
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('addStage')}
        </button>
      </div>
      <StateView t={t} loading={res.loading} error={res.error} onRetry={res.reload}
        empty={!res.loading && !res.error && stages.length === 0} />
      {!res.loading && !res.error && stages.length > 0 && (
        <table className="table">
          <thead><tr><th>{t('stageOrder')}</th><th>{t('stageName')}</th>
            <th>{t('probability')}</th><th>{t('actions')}</th></tr></thead>
          <tbody>
            {stages.map((s, i) => (
              <tr key={s.id}>
                <td>{s.position ?? i + 1}</td>
                <td><span className="stage-dot" style={s.color ? { background: s.color } : undefined} />
                  <strong>{s.name}</strong></td>
                <td>{s.probability != null ? fmtPercent(ctx.locale, s.probability) : '—'}</td>
                <td><div className="row-actions">
                  <button type="button" className="btn btn-ghost btn-sm" disabled={i === 0}
                    aria-label={t('moveUp')} title={t('moveUp')} onClick={() => moveStage(i, -1)}>↑</button>
                  <button type="button" className="btn btn-ghost btn-sm" disabled={i === stages.length - 1}
                    aria-label={t('moveDown')} title={t('moveDown')} onClick={() => moveStage(i, 1)}>↓</button>
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(s)}>{t('edit')}</button>
                  <button type="button" className="btn btn-danger btn-sm"
                    onClick={() => window.confirm(t('confirmDelete'))
                      && act(ctx, () => resourceDelete('pipeline_stages', s.id), 'deleted', res.reload).catch(() => {})}>{t('delete')}</button>
                </div></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {editing && (
        <FormModal t={t} title={editing.id ? t('edit') : t('addStage')} fields={fields}
          initial={{ ...editing, position: editing.position ?? stages.length + 1 }}
          onClose={() => setEditing(null)}
          onSubmit={(body) => act(ctx, () => (editing.id
            ? resourceUpdate('pipeline_stages', editing.id, body)
            : resourceCreate('pipeline_stages', body)), editing.id ? 'saved' : 'created', res.reload)} />
      )}
    </section>
  );
}

function FeatureSettings({ ctx }) {
  const { t, user } = ctx;
  const ep = useEndpoint('/api/features', { fallbackPath: '/api/resources/feature_flags' });
  const features = asArray(ep.data?.features ?? ep.data);
  const admin = isAdmin(user);
  const decide = (f, action, key) => {
    const id = f.key || f.name || f.id;
    act(ctx, () => api.post(`/api/features/${encodeURIComponent(id)}/${action}`, {}), key, ep.reload).catch(() => {});
  };
  const enabled = (f) => f.enabled === true || ['approved', 'active', 'enabled'].includes(f.status);
  return (
    <section className="card">
      <p className="muted">{t('featuresHint')}</p>
      {!admin && <p className="notice">{t('forbidden')}</p>}
      <StateView t={t} loading={ep.loading} error={ep.error} onRetry={ep.reload}
        empty={!ep.loading && !ep.error && features.length === 0} emptyText={t('noFeatures')} />
      {!ep.loading && !ep.error && features.length > 0 && (
        <table className="table">
          <thead><tr><th>{t('featureKey')}</th><th>{t('notes')}</th><th>{t('status')}</th><th>{t('actions')}</th></tr></thead>
          <tbody>
            {features.map((f, i) => (
              <tr key={f.key || f.id || i}>
                <td><strong>{pick(f, 'label', 'title', 'name', 'key') || `#${f.id}`}</strong>
                  {f.key && <div className="muted small"><code>{f.key}</code></div>}</td>
                <td>{pick(f, 'description', 'notes') || '—'}</td>
                <td><Badge t={t} value={f.status || (enabled(f) ? 'approved' : 'disabled')} /></td>
                <td><div className="row-actions">
                  {!enabled(f) && (
                    <button type="button" className="btn btn-primary btn-sm" disabled={!admin}
                      onClick={() => decide(f, 'approve', 'featureApproved')}>{t('approve')}</button>
                  )}
                  {enabled(f) && (
                    <button type="button" className="btn btn-danger btn-sm" disabled={!admin}
                      onClick={() => decide(f, 'disable', 'featureDisabled')}>{t('disable')}</button>
                  )}
                </div></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function HostingSettings({ ctx }) {
  const { t, company } = ctx;
  const ep = useEndpoint('/api/config');
  const settings = useEndpoint('/api/settings');
  const cfg = ep.data || {};
  const s = settings.data?.settings || settings.data || {};
  const mode = pick(s, 'hosting_mode') || pick(company || {}, 'hosting_mode', 'hosting')
    || pick(cfg, 'hosting_mode', 'hosting') || 'cloud';
  const license = pick(s, 'license_status', 'licence_status') || pick(cfg, 'license_status', 'licence_status')
    || pick(company || {}, 'license_status');
  const licenseKey = pick(s, 'license_key', 'licence_key') || pick(cfg, 'license_key');
  return (
    <section className="card">
      <dl className="detail-list">
        <div><dt>{t('hostingCurrent')}</dt>
          <dd><strong>{mode === 'self_hosted' ? t('hostingSelf') : t('hostingCloud')}</strong>
            <p className="muted">{mode === 'self_hosted' ? t('hostingSelfHint') : t('hostingCloudHint')}</p></dd></div>
        <div><dt>{t('licenseStatus')}</dt>
          <dd>{license
            ? (String(license).toLowerCase().includes('trial') ? t('licenseTrial') : t('licenseActive'))
            : t('licenseUnknown')}</dd></div>
        {licenseKey && <div><dt>{t('licenseKey')}</dt><dd><code>{licenseKey}</code></dd></div>}
        <div><dt>{t('apiBase')}</dt><dd><code>{API_BASE || '/'}</code></dd></div>
        <div><dt>{t('companyName')}</dt><dd>{company?.name || pick(s, 'company_name', 'name') || '—'}</dd></div>
      </dl>
      {ep.error && <p className="muted small">{errText(ep.error, t)}</p>}
    </section>
  );
}

function AuditSettings({ ctx }) {
  const { t, locale } = ctx;
  const ep = useEndpoint('/api/audit');
  const rows = asArray(ep.data?.entries ?? ep.data);
  const ctl = useListControls(rows);
  return (
    <section className="card table-card">
      <Toolbar t={t} ctl={ctl} statuses={null} />
      <StateView t={t} loading={ep.loading} error={ep.error} onRetry={ep.reload}
        empty={!ep.loading && !ep.error && ctl.filtered.length === 0}
        emptyText={ctl.q ? t('noResults') : t('noAudit')} />
      {!ep.loading && !ep.error && ctl.filtered.length > 0 && (
        <>
          <table className="table">
            <thead><tr><th>{t('auditWhen')}</th><th>{t('auditActor')}</th>
              <th>{t('auditAction')}</th><th>{t('auditEntity')}</th></tr></thead>
            <tbody>
              {ctl.paged.items.map((a, i) => (
                <tr key={a.id ?? i}>
                  <td>{fmtDateTime(locale, pick(a, 'created_at', 'timestamp', 'date'))}</td>
                  <td>{pick(a, 'actor', 'user_name', 'user_email', 'user_id') || '—'}</td>
                  <td>{pick(a, 'action', 'event', 'type') || '—'}</td>
                  <td>{[pick(a, 'entity', 'resource', 'entity_type'), pick(a, 'entity_id', 'resource_id')]
                    .filter(Boolean).join(' #') || pick(a, 'description', 'message') || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <Pagination t={t} ctl={ctl} />
        </>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- Shell
function Notifications({ ctx }) {
  const { t, locale } = ctx;
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  const toggle = async () => {
    const next = !open;
    setOpen(next);
    if (next && rows === null) {
      try { setRows(asArray(await api.get('/api/notifications'))); }
      catch (e) { setError(e); setRows([]); }
    }
  };
  return (
    <div className="notif-wrap">
      <button type="button" className="icon-btn" onClick={toggle}
        aria-label={t('notifications')} aria-expanded={open}>
        <Icon name="bell" size={19} />
        {rows?.length > 0 && <span className="notif-badge">{rows.length}</span>}
      </button>
      {open && (
        <div className="notif-panel" role="region" aria-label={t('notifications')}>
          <h3>{t('notifications')}</h3>
          {rows === null && <p className="muted">{t('loading')}</p>}
          {error && <p className="form-error">{errText(error, t)}</p>}
          {rows?.length === 0 && !error && <p className="muted">{t('noNotifications')}</p>}
          <ul className="mini-list">
            {(rows || []).slice(0, 10).map((n, i) => (
              <li key={n.id ?? i}>
                <span>{pick(n, 'title', 'message', 'description', 'type') || recordName(n)}</span>
                <span className="muted small">{fmtDateTime(locale, pick(n, 'created_at', 'date'))}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

const PAGES = {
  dashboard: Dashboard, leads: Leads, deals: Deals, quotations: Quotations,
  invoices: Invoices, payments: Payments, reports: Reports, settings: Settings,
  contacts: Contacts, accounts: Accounts, ai: AiAssistant, scoring: LeadScoring,
  automations: Automations, leadforms: LeadForms, targets: Targets,
  integrations: Integrations, developer: Developer, billing: Billing,
};

export function navLabel(ctx, id) {
  return id === 'accounts' ? ctx.ent.accounts : ctx.t(`nav_${id}`);
}

function Shell({ ctx, page, go, onSignOut }) {
  const { t, locale, setLocale, user, company, mode, theme, setTheme } = ctx;
  const Page = PAGES[page] || Dashboard;
  const userName = pick(user || {}, 'full_name', 'name', 'email') || '';
  return (
    <div className="shell">
      <aside className="sidebar">
        <Logo t={t} onClick={() => go('dashboard')} />
        <p className="sidebar-tagline">{t('tagline')}</p>
        <nav aria-label={t('brand')} className="sidebar-nav">
          {NAV_GROUPS.map((group) => (
            <div key={group.key} className="nav-group">
              <p className="nav-group-label">{t(`group_${group.key}`)}</p>
              {group.items.map((id) => (
                <button key={id} type="button" className={page === id ? 'active' : ''}
                  aria-current={page === id ? 'page' : undefined} onClick={() => go(id)}>
                  <Icon name={id} size={19} /><span>{navLabel(ctx, id)}</span>
                </button>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-foot">
          {company?.name && <p className="sidebar-company">{company.name}</p>}
          <span className="mode-badge">{mode === 'b2c' ? t('modeB2c') : t('modeB2b')}</span>
          <LangSelect locale={locale} setLocale={setLocale} t={t} />
        </div>
      </aside>
      <div className="main-col">
        <header className="topbar">
          <span className="topbar-company">{company?.name || t('brand')}</span>
          <span className="toolbar-spacer" />
          <span className="mode-badge mode-badge-top">{mode === 'b2c' ? 'B2C' : 'B2B'}</span>
          <button type="button" className="icon-btn" aria-label={t('toggleTheme')}
            title={t('toggleTheme')} onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
            <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={18} />
          </button>
          <Notifications ctx={ctx} />
          <span className="user-chip">
            <span className="avatar">{initials(userName)}</span>
            <span className="user-meta">
              <strong>{userName}</strong>
              {userRole(user) && <small>{labelFor(t, 'role', userRole(user))}</small>}
            </span>
          </span>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onSignOut}>{t('signOut')}</button>
        </header>
        <main className="main">
          <Page ctx={ctx} />
        </main>
      </div>
      <FloatingAi ctx={ctx} />
      <nav className="mobile-nav" aria-label={t('brand')}>
        {NAV.map((id) => (
          <button key={id} type="button" className={page === id ? 'active' : ''}
            aria-current={page === id ? 'page' : undefined} onClick={() => go(id)}>
            <Icon name={id} size={20} /><span>{navLabel(ctx, id)}</span>
          </button>
        ))}
      </nav>
    </div>
  );
}

export default function App() {
  const [locale, setLocaleState] = useState(() => {
    try {
      const saved = localStorage.getItem(LANG_KEY);
      return LOCALES.includes(saved) ? saved : DEFAULT_LOCALE;
    } catch { return DEFAULT_LOCALE; }
  });
  const [view, setView] = useState(() => (getToken() ? 'boot' : 'landing'));
  const [authMode, setAuthMode] = useState('login');
  const [hosting, setHosting] = useState('cloud');
  const [page, setPage] = useState('dashboard');
  const [user, setUser] = useState(null);
  const [company, setCompany] = useState(null);
  const [toast, setToast] = useState(null);
  const [mode, setModeState] = useState(() => {
    try { return normalizeMode(localStorage.getItem('nova_crm_mode')); } catch { return 'b2b'; }
  });
  const [theme, setThemeState] = useState(() => {
    try {
      const saved = localStorage.getItem('nova_crm_theme');
      if (saved === 'dark' || saved === 'light') return saved;
      return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    } catch { return 'light'; }
  });
  const t = useCallback((key) => translate(locale, key), [locale]);

  const setBusinessMode = useCallback((value) => {
    const next = normalizeMode(value);
    setModeState(next);
    try { localStorage.setItem('nova_crm_mode', next); } catch { /* noop */ }
  }, []);
  const setTheme = useCallback((value) => {
    setThemeState(value);
    try { localStorage.setItem('nova_crm_theme', value); } catch { /* noop */ }
  }, []);
  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  // Server-reported workspace mode wins over the local preference.
  useEffect(() => {
    const serverMode = pick(company || {}, 'business_mode', 'mode');
    if (serverMode) setBusinessMode(serverMode);
  }, [company, setBusinessMode]);

  const setLocale = useCallback((loc) => {
    setLocaleState(loc);
    try { localStorage.setItem(LANG_KEY, loc); } catch { /* noop */ }
  }, []);

  useEffect(() => {
    document.documentElement.lang = locale;
    document.documentElement.dir = dirFor(locale);
  }, [locale]);

  const notify = useCallback((message, kind = 'ok') => {
    setToast({ message, kind, at: Date.now() });
  }, []);
  useEffect(() => {
    if (!toast) return undefined;
    const id = setTimeout(() => setToast(null), 4200);
    return () => clearTimeout(id);
  }, [toast]);

  const signOut = useCallback((expired) => {
    setToken(null); setUser(null); setCompany(null);
    setView(expired ? 'auth' : 'landing');
    if (expired) { setAuthMode('login'); notify(translate(locale, 'sessionExpired'), 'error'); }
  }, [locale, notify]);

  useEffect(() => {
    const fn = () => { if (getToken()) signOut(true); };
    window.addEventListener('nova-auth-expired', fn);
    return () => window.removeEventListener('nova-auth-expired', fn);
  }, [signOut]);

  // Restore session; landing must work offline, so failures fall back there.
  useEffect(() => {
    if (view !== 'boot') return;
    let live = true;
    (async () => {
      try {
        const me = await api.get('/api/auth/me');
        if (!live) return;
        setUser(extractUser(me) || me);
        setCompany(extractCompany(me));
        const lang = extractUser(me)?.language;
        if (LOCALES.includes(lang)) setLocale(lang);
        setView('app');
      } catch (e) {
        if (!live) return;
        if (e.kind === 'unauthorized') setToken(null);
        else notify(errText(e, (k) => translate(locale, k)), 'error');
        setView('landing');
      }
    })();
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const entKeys = entityLabelKeys(mode);
  const ctx = {
    t, locale, setLocale, user, company, notify, mode, setBusinessMode, theme, setTheme,
    ent: {
      account: t(entKeys.account), accounts: t(entKeys.accounts),
      customer: t(entKeys.customer), customers: t(entKeys.customers),
    },
    currency: pick(company || {}, 'currency', 'default_currency') || 'USD',
    go: (p) => { setPage(p); window.scrollTo({ top: 0 }); },
  };

  return (
    <>
      {view === 'boot' && (
        <div className="state boot-state"><span className="spinner" aria-hidden="true" /><p>{t('loading')}</p></div>
      )}
      {view === 'landing' && (
        <Landing ctx={ctx} goAuth={(mode, host) => {
          setAuthMode(mode); if (host) setHosting(host); setView('auth');
        }} />
      )}
      {view === 'auth' && (
        <AuthPage ctx={ctx} mode={authMode} setMode={setAuthMode} hosting={hosting}
          goHome={() => setView('landing')}
          onAuthed={({ user: u, company: c }, isRegister, host, businessMode) => {
            setUser(u); setCompany(c); setHosting(host);
            if (businessMode) setBusinessMode(businessMode);
            setView(isRegister ? 'onboarding' : 'app');
            // Refresh profile (role/company) in background; UI already usable.
            api.get('/api/auth/me').then((me) => {
              setUser(extractUser(me) || u); setCompany(extractCompany(me) || c);
            }).catch(() => {});
          }} />
      )}
      {view === 'onboarding' && (
        <Onboarding ctx={ctx} hosting={hosting} onDone={() => setView('app')} />
      )}
      {view === 'app' && (
        <Shell ctx={ctx} page={page} go={ctx.go} onSignOut={() => signOut(false)} />
      )}
      {toast && (
        <div className={`toast toast-${toast.kind}`} role="status" aria-live="polite">
          {toast.message}
          <button type="button" aria-label={t('close')} onClick={() => setToast(null)}>×</button>
        </div>
      )}
    </>
  );
}
