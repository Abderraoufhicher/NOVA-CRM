// Shared UI primitives for NOVA CRM (core + enhancement pages).
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { messages } from './i18n.js';
import { api, resourceList } from './api.js';
import {
  asArray, filterRecords, fmtMoney, fmtNumber, listTotal, paginate, recordName,
  sortRecords,
} from './utils.js';
import { leadScore, navGroupOf, scoreBand } from './enhancements.js';

export const ICON_PATHS = {
  dashboard: 'M4 4h7v7H4zM13 4h7v4h-7zM13 10h7v10h-7zM4 13h7v7H4z',
  leads: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8',
  deals: 'M4 4h4v16H4zM10 4h4v10h-4zM16 4h4v13h-4z',
  quotations: 'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M9 13h6M9 17h6',
  invoices: 'M6 2h12v20l-3-2-3 2-3-2-3 2zM9 7h6M9 11h6',
  payments: 'M2 6a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2zM2 10h20',
  reports: 'M3 3v18h18M8 17v-6M13 17V7M18 17v-3',
  settings: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 12a7 7 0 0 0-.1-1.2l2-1.6-2-3.4-2.4 1a7 7 0 0 0-2-1.2L14 3h-4l-.5 2.6a7 7 0 0 0-2 1.2l-2.4-1-2 3.4 2 1.6A7 7 0 0 0 5 12c0 .4 0 .8.1 1.2l-2 1.6 2 3.4 2.4-1a7 7 0 0 0 2 1.2L10 21h4l.5-2.6a7 7 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6c.1-.4.1-.8.1-1.2z',
  bell: 'M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0',
  search: 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3',
  plus: 'M12 5v14M5 12h14',
  check: 'M20 6L9 17l-5-5',
  x: 'M18 6L6 18M6 6l12 12',
  contacts: 'M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21v-2a4 4 0 0 1 4-4h8a4 4 0 0 1 4 4v2',
  accounts: 'M4 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16M2 21h20M9 7h2M9 11h2M9 15h2M16 10h4v11',
  ai: 'M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9zM19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z',
  scoring: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2z',
  automations: 'M13 2L4 14h6l-1 8 9-12h-6z',
  leadforms: 'M9 2h6v4H9zM9 4H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-2M9 12h6M9 16h4',
  targets: 'M5 21V4M5 4h12l-2.5 4L17 12H5',
  integrations: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  developer: 'M8 6l-6 6 6 6M16 6l6 6-6 6',
  billing: 'M3 7a2 2 0 0 1 2-2h13v3M3 7v10a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1V8a1 1 0 0 0-1-1H5a2 2 0 0 1-2-2zM16.5 14h.01',
  sun: 'M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4',
  moon: 'M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z',
  upload: 'M12 16V4M6 10l6-6 6 6M4 20h16',
  download: 'M12 4v12M6 10l6 6 6-6M4 20h16',
  copy: 'M9 9h11v11H9zM5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1',
  send: 'M22 2L11 13M22 2l-7 20-4-9-9-4z',
  flame: 'M12 22c4.4 0 7-2.9 7-6.8 0-2.8-1.8-5.2-3.4-7C14.2 6.6 13.2 4.3 13 2c-3 2.1-5 5-5 8.2-.9-.5-1.6-1.3-2-2.4C5.2 9.4 5 11.2 5 13.2 5 18 8 22 12 22z',
  arrow: 'M5 12h14M13 6l6 6-6 6',
};

export function Icon({ name, size = 20 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={ICON_PATHS[name] || ICON_PATHS.dashboard} />
    </svg>
  );
}


export function errText(e, t) {
  if (!e) return t('errorTitle');
  if (e.kind === 'network' || e.kind === 'timeout') return t('backendDown');
  if (e.kind === 'forbidden') return t('forbidden');
  if (e.kind === 'unauthorized') return t('sessionExpired');
  return e.message && !/^HTTP \d+$/.test(e.message) ? e.message : t('errorTitle');
}

export function labelFor(t, prefix, value) {
  if (value === undefined || value === null || value === '') return '—';
  const key = `${prefix}_${String(value).toLowerCase().replace(/[\s-]+/g, '_')}`;
  return messages.en[key] ? t(key) : String(value);
}
export const statusLabel = (t, v) => labelFor(t, 'status', v);

export function Badge({ t, value }) {
  const v = String(value || '').toLowerCase();
  const tone = ['won', 'paid', 'confirmed', 'accepted', 'approved', 'active', 'converted', 'connected', 'live', 'hot', 'enabled', 'completed'].includes(v) ? 'ok'
    : ['lost', 'rejected', 'overdue', 'cancelled', 'disabled', 'reversed', 'error', 'failed', 'revoked'].includes(v) ? 'bad'
      : ['pending', 'pending_confirmation', 'pending_approval', 'partially_paid', 'sent', 'qualified', 'invited', 'warm', 'mock', 'sandbox'].includes(v) ? 'warn' : 'info';
  return <span className={`badge badge-${tone}`}>{statusLabel(t, value)}</span>;
}

// Fetch a resource list; tolerates {items,total} and bare arrays.
export function useResource(name, params, enabled = true) {
  const [rows, setRows] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(enabled);
  const [error, setError] = useState(null);
  const seq = useRef(0);
  const key = JSON.stringify(params || {});
  const reload = useCallback(async () => {
    if (!enabled) return;
    const my = ++seq.current;
    setLoading(true); setError(null);
    try {
      const data = await resourceList(name, JSON.parse(key));
      if (seq.current !== my) return;
      const items = asArray(data);
      setRows(items); setTotal(listTotal(data, items));
    } catch (e) {
      if (seq.current !== my) return;
      if (e.kind === 'unauthorized') window.dispatchEvent(new CustomEvent('nova-auth-expired'));
      setError(e); setRows([]);
    } finally { if (seq.current === my) setLoading(false); }
  }, [name, key, enabled]);
  useEffect(() => { reload(); }, [reload]);
  return { rows, setRows, total, loading, error, reload };
}

export function useListControls(rows) {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('');
  const [sort, setSort] = useState('newest');
  const [page, setPage] = useState(1);
  const filtered = useMemo(
    () => sortRecords(filterRecords(rows, { q, status }), sort),
    [rows, q, status, sort],
  );
  const paged = paginate(filtered, page, 10);
  useEffect(() => { setPage(1); }, [q, status, sort]);
  return { q, setQ, status, setStatus, sort, setSort, page: paged.page, setPage, filtered, paged };
}

export function Toolbar({ t, ctl, statuses, children }) {
  return (
    <div className="toolbar">
      <label className="search-box">
        <Icon name="search" size={17} />
        <input value={ctl.q} onChange={(e) => ctl.setQ(e.target.value)}
          placeholder={t('searchPlaceholder')} aria-label={t('search')} />
      </label>
      {statuses && (
        <select value={ctl.status} onChange={(e) => ctl.setStatus(e.target.value)} aria-label={t('status')}>
          <option value="">{t('allStatuses')}</option>
          {statuses.map((s) => <option key={s} value={s}>{statusLabel(t, s)}</option>)}
        </select>
      )}
      <select value={ctl.sort} onChange={(e) => ctl.setSort(e.target.value)} aria-label={t('sortBy')}>
        <option value="newest">{t('sortNewest')}</option>
        <option value="oldest">{t('sortOldest')}</option>
        <option value="amount_desc">{t('sortAmountDesc')}</option>
        <option value="amount_asc">{t('sortAmountAsc')}</option>
        <option value="name">{t('sortName')}</option>
      </select>
      <span className="toolbar-spacer" />
      {children}
    </div>
  );
}

export function Pagination({ t, ctl }) {
  const { paged } = ctl;
  if (paged.total <= 10) return null;
  return (
    <div className="pagination">
      <button type="button" className="btn btn-ghost btn-sm" disabled={paged.page <= 1}
        onClick={() => ctl.setPage(paged.page - 1)}>{t('previous')}</button>
      <span className="muted small">{t('page')} {paged.page} {t('of')} {paged.pages} · {paged.total} {t('records')}</span>
      <button type="button" className="btn btn-ghost btn-sm" disabled={paged.page >= paged.pages}
        onClick={() => ctl.setPage(paged.page + 1)}>{t('next')}</button>
    </div>
  );
}

export function StateView({ t, loading, error, empty, onRetry, emptyText }) {
  if (loading) return <div className="state"><span className="spinner" aria-hidden="true" /><p>{t('loading')}</p></div>;
  if (error) {
    return (
      <div className="state state-error" role="alert">
        <h3>{t('errorTitle')}</h3><p>{errText(error, t)}</p>
        {onRetry && <button type="button" className="btn btn-primary" onClick={onRetry}>{t('retry')}</button>}
      </div>
    );
  }
  if (empty) {
    return <div className="state"><h3>{t('emptyTitle')}</h3><p>{emptyText || t('emptySub')}</p></div>;
  }
  return null;
}

export function Modal({ title, onClose, children, wide }) {
  useEffect(() => {
    const fn = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', fn);
    return () => window.removeEventListener('keydown', fn);
  }, [onClose]);
  return (
    <div className="modal-backdrop" role="presentation" onClick={onClose}>
      <div className={`modal${wide ? ' modal-wide' : ''}`} role="dialog" aria-modal="true" aria-label={title}
        onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h2>{title}</h2>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="×"><Icon name="x" size={18} /></button>
        </div>
        {children}
      </div>
    </div>
  );
}

// Generic create/edit form. fields: {name,label,type,options,required,step,min}
export function FormModal({ t, title, fields, initial, onClose, onSubmit }) {
  const [values, setValues] = useState(() => {
    const v = {};
    for (const f of fields) v[f.name] = initial?.[f.name] ?? f.default ?? '';
    return v;
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setError(null);
    const body = {};
    for (const f of fields) {
      let v = values[f.name];
      if (f.type === 'number') v = v === '' ? null : Number(v);
      if (v === '' || v === null || v === undefined) { if (f.required) { setError(t('required')); setBusy(false); return; } continue; }
      body[f.name] = v;
    }
    try { await onSubmit(body); onClose(); }
    catch (err) { setError(errText(err, t)); }
    finally { setBusy(false); }
  };
  return (
    <Modal title={title} onClose={onClose}>
      <form onSubmit={submit} className="form-grid">
        {fields.map((f) => (
          <label key={f.name} className={f.wide ? 'field field-wide' : 'field'}>
            <span>{f.label}{f.required ? ' *' : ''}</span>
            {f.type === 'select' ? (
              <select value={values[f.name]} required={f.required}
                onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}>
                <option value="">{t('select')}</option>
                {f.options.map((o) => (
                  <option key={String(o.value)} value={o.value}>{o.label}</option>
                ))}
              </select>
            ) : f.type === 'textarea' ? (
              <textarea rows={3} value={values[f.name]}
                onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
            ) : (
              <input type={f.type || 'text'} step={f.step} min={f.min} required={f.required}
                value={values[f.name]}
                onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
            )}
          </label>
        ))}
        {error && <p className="form-error field-wide" role="alert">{error}</p>}
        <div className="form-actions field-wide">
          <button type="button" className="btn btn-ghost" onClick={onClose}>{t('cancel')}</button>
          <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? t('loading') : t('save')}</button>
        </div>
      </form>
    </Modal>
  );
}

export async function act(ctx, fn, successKey, reload) {
  try {
    const r = await fn();
    if (successKey) ctx.notify(ctx.t(successKey));
    if (reload) await reload();
    return r;
  } catch (e) {
    if (e.kind === 'unauthorized') window.dispatchEvent(new CustomEvent('nova-auth-expired'));
    ctx.notify(errText(e, ctx.t), 'error');
    throw e;
  }
}

export function PageHead({ t, page, title, sub, eyebrow, children }) {
  const heading = title || (page ? t(`nav_${page}`) : '');
  const subtitle = sub || (page ? t(`${page}Sub`) : '');
  const eyebrowText = eyebrow || (page ? t(`group_${navGroupOf(page)}`) : '');
  return (
    <header className="page-hero">
      <div className="page-hero-copy">
        {eyebrowText && <span className="eyebrow">{eyebrowText}</span>}
        <h1>{heading}</h1>
        {subtitle && <p>{subtitle}</p>}
      </div>
      <div className="page-head-actions">{children}</div>
    </header>
  );
}

export function customerOptions(customers) {
  return customers.map((c) => ({ value: c.id, label: recordName(c) }));
}


// ---------------------------------------------------------------- additions
// Honest state for an enhancement endpoint that is not available yet (404):
// never fake rows, always say so plainly.
export function NotAvailable({ t, onRetry }) {
  return (
    <div className="state" role="note">
      <span className="state-icon"><Icon name="integrations" size={26} /></span>
      <h3>{t('notAvailableTitle')}</h3>
      <p>{t('notAvailableSub')}</p>
      {onRetry && <button type="button" className="btn btn-primary" onClick={onRetry}>{t('retry')}</button>}
    </div>
  );
}

export function KpiCard({ icon, label, value, hint, tone }) {
  return (
    <div className={`kpi-card${tone ? ` kpi-${tone}` : ''}`}>
      <span className="kpi-chip"><Icon name={icon || 'dashboard'} size={18} /></span>
      <span className="kpi-label">{label}</span>
      <strong>{value}</strong>
      {hint && <small className="kpi-hint">{hint}</small>}
    </div>
  );
}

export function ScoreBadge({ t, row, score }) {
  const value = score !== undefined ? score : leadScore(row || {});
  const band = scoreBand(value);
  if (band === null) return <span className="muted small">{t('scoreNone')}</span>;
  return (
    <span className={`score-badge score-${band}`} title={t(`score_${band}`)}>
      {band === 'hot' && <Icon name="flame" size={13} />}
      {value} · {t(`score_${band}`)}
    </span>
  );
}

export function Toggle({ checked, onChange, label, disabled }) {
  return (
    <label className="toggle">
      <input type="checkbox" checked={!!checked} disabled={disabled}
        onChange={(e) => onChange(e.target.checked)} />
      <span className="toggle-track" aria-hidden="true"><span className="toggle-thumb" /></span>
      <span>{label}</span>
    </label>
  );
}

// Money grouped per currency — amounts in different currencies never mix.
export function MoneyGroups({ locale, groups, emptyText }) {
  if (!groups?.length) return <p className="muted">{emptyText}</p>;
  return (
    <ul className="money-groups">
      {groups.map((g) => (
        <li key={g.currency}>
          <span className="badge badge-info">{g.currency}</span>
          <strong>{fmtMoney(locale, g.total, g.currency)}</strong>
          <span className="muted small">({fmtNumber(locale, g.count, 0)})</span>
        </li>
      ))}
    </ul>
  );
}

// Generic endpoint hook with honest 404 flag for enhancement surfaces.
export function useEndpoint(path, { enabled = true, fallbackPath = null } = {}) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(enabled);
  const [error, setError] = useState(null);
  const seq = useRef(0);
  const load = useCallback(async () => {
    if (!enabled || !path) return;
    const my = ++seq.current;
    setLoading(true); setError(null);
    try {
      const result = await api.get(path);
      if (seq.current === my) setData(result);
    } catch (e) {
      if (seq.current !== my) return;
      if (fallbackPath) {
        try {
          const result = await api.get(fallbackPath);
          if (seq.current === my) { setData(result); setLoading(false); }
          return;
        } catch { /* keep original error */ }
      }
      if (e.kind === 'unauthorized') window.dispatchEvent(new CustomEvent('nova-auth-expired'));
      setError(e); setData(null);
    } finally { if (seq.current === my) setLoading(false); }
  }, [path, enabled, fallbackPath]);
  useEffect(() => { load(); }, [load]);
  return {
    data, setData, loading, error, reload: load,
    notAvailable: !!error && error.kind === 'not_found',
  };
}

export function ProgressBar({ percent, label }) {
  const pct = percent === null || percent === undefined ? null : Math.max(0, Math.min(100, percent));
  return (
    <span className="progress" role="progressbar" aria-label={label}
      aria-valuenow={pct === null ? undefined : Math.round(pct)} aria-valuemin="0" aria-valuemax="100">
      <i style={{ width: `${pct === null ? 0 : pct}%` }} />
    </span>
  );
}
