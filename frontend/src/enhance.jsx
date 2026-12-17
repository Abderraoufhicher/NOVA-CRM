// Enhancement surfaces for NOVA CRM: AI assistant, lead scoring, automations,
// contacts/accounts, lead forms, targets, integrations, developer, billing,
// CSV import, setup guide. API assumptions (coordinator reconciles with the
// backend worker; every surface degrades to an honest empty/not-available
// state on 404 and never shows fake data):
//   AI        GET /api/ai/credits · GET /api/ai/config · POST /api/ai/ask
//             GET /api/ai/proposals · POST /api/ai/proposals/{id}/approve|reject
//             PATCH /api/settings {ai_actions_enabled, auto_score}
//             POST /api/ai/briefing {lead_id|deal_id}
//   Scoring   leads resource carries score/score_band/score_signals
//             POST /api/leads/score-all
//   Targets   CRUD /api/targets · GET /api/targets/suggested
//   Automations CRUD /api/automations · GET /api/automations/{id}/executions
//   Contacts/accounts: GET/POST/PATCH/DELETE /api/contacts · /api/accounts
//   Lead forms CRUD /api/lead-forms · custom fields CRUD /api/custom-fields
//   Import    POST /api/imports/commit {resource, csv_text, mapping} (leads/contacts;
//             other entities fall back to per-row resource create)
//   Developer /api/developer/api-keys · /api/developer/webhooks
//             /api/developer/connected-apps (+ /{id}/approve|revoke)
//   Integrations GET /api/integrations · POST /api/integrations/{key}/
//             request-enable|approve|enable|disable
//   Billing   GET /api/billing/plans|subscription|usage · POST /api/billing/checkout
//   Setup     derived from real record counts (no backend endpoint yet);
//             sample-data clear has no backend endpoint yet (honest message)
//   Workspace PATCH /api/settings {business_mode, default_currency}
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { messages } from './i18n.js';
import { API_BASE, api, resourceCreate, resourceList } from './api.js';
import {
  currencyOptions, flattenObject, fmtDate, fmtDateTime, fmtMoney,
  fmtNumber, fmtPercent, isAdmin, pick, recordAmount, recordName, userRole,
} from './utils.js';
import {
  AUTOMATION_ACTIONS, AUTOMATION_CONDITION_FIELDS, AUTOMATION_OPERATORS,
  AUTOMATION_TRIGGERS, IMPORT_ENTITIES, INTEGRATIONS, INTEGRATION_CATEGORIES,
  autoMapColumns, creditBalance, creditCost, embedSnippet, forecastDeals,
  groupByCurrency, integrationStatus, leadScore, mapImportRows, parseCsv,
  rankScored, scoringDistribution, targetProgress, toCsv,
} from './enhancements.js';
import {
  Badge, FormModal, Icon, KpiCard, Modal, NotAvailable, PageHead,
  Pagination, ProgressBar, ScoreBadge, StateView, Toggle, Toolbar, act, errText,
  statusLabel, useEndpoint, useListControls, useResource,
} from './ui.jsx';

const asList = (data, ...keys) => {
  if (Array.isArray(data)) return data;
  for (const k of keys) if (Array.isArray(data?.[k])) return data[k];
  return [];
};
const isManager = (user) => isAdmin(user) || userRole(user) === 'sales_manager';

function useCredits() {
  const ep = useEndpoint('/api/ai/credits');
  return { ...ep, balance: creditBalance(ep.data), cost: (a) => creditCost(ep.data, a) };
}

export function CreditsPill({ ctx, credits }) {
  const { t, locale } = ctx;
  const cost = credits.cost('ask');
  return (
    <span className="credits-pill" title={t('aiCredits')}>
      <Icon name="ai" size={15} />
      <strong>{credits.balance === null ? '—' : fmtNumber(locale, credits.balance, 0)}</strong>
      <span>{t('aiCredits')}</span>
      {cost !== null && <span className="muted">· {fmtNumber(locale, cost, 0)} {t('perMessage')}</span>}
    </span>
  );
}

// ---------------------------------------------------------------- AI chat
export function AiChat({ ctx, compact = false }) {
  const { t, locale } = ctx;
  const credits = useCredits();
  const [messagesList, setMessagesList] = useState([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [actionsEnabled, setActionsEnabled] = useState(true);
  const [proposed, setProposed] = useState([]);
  const scrollRef = useRef(null);

  useEffect(() => {
    let live = true;
    api.get('/api/ai/proposals').then((d) => {
      if (live) setProposed(asList(d, 'proposals', 'items')
        .filter((a) => !a.status || ['pending', 'pending_approval'].includes(a.status)));
    }).catch(() => { /* proposals unavailable */ });
    api.get('/api/ai/config').then((d) => {
      if (live && typeof d?.actions_enabled === 'boolean') setActionsEnabled(d.actions_enabled);
    }).catch(() => { /* default on, approval still required */ });
    return () => { live = false; };
  }, []);
  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [messagesList, busy]);

  const toggleActions = async (value) => {
    setActionsEnabled(value);
    try { await api.patch('/api/settings', { ai_actions_enabled: value }); }
    catch (e) { ctx.notify(errText(e, t), 'error'); setActionsEnabled(!value); }
  };

  const send = async (text) => {
    const message = (text ?? input).trim();
    if (!message || busy) return;
    setInput('');
    setMessagesList((m) => [...m, { role: 'user', text: message }]);
    setBusy(true);
    try {
      const data = await api.post('/api/ai/ask', { prompt: message });
      const reply = pick(data || {}, 'answer', 'response', 'reply', 'message', 'text', 'content');
      const used = pick(data || {}, 'credits_charged', 'credits_used', 'cost');
      setMessagesList((m) => [...m, {
        role: 'assistant',
        text: reply ? String(reply) : t('aiEmpty'),
        meta: used !== undefined ? `${fmtNumber(locale, used, 0)} ${t('creditsUsed')}` : null,
      }]);
      credits.reload();
    } catch (e) {
      setMessagesList((m) => [...m, {
        role: 'assistant',
        text: e.kind === 'not_found' ? t('notAvailableSub') : errText(e, t),
      }]);
    } finally { setBusy(false); }
  };

  const decide = (action, verb, key) => act(ctx, async () => {
    await api.post(`/api/ai/proposals/${action.id}/${verb}`, {});
    setProposed((p) => p.filter((a) => a.id !== action.id));
  }, key).catch(() => {});

  const suggestions = ['aiSug1', 'aiSug2', 'aiSug3', 'aiSug4'];
  return (
    <div className={`ai-chat${compact ? ' ai-chat-compact' : ''}`}>
      <div className="ai-chat-head">
        <CreditsPill ctx={ctx} credits={credits} />
        <Toggle checked={actionsEnabled} onChange={toggleActions} label={t('aiActionsToggle')} />
      </div>
      <p className="muted small">{t('aiActionsHint')}</p>
      {proposed.length > 0 && (
        <section className="approval-list" aria-label={t('aiProposed')}>
          <h3>{t('aiProposed')}</h3>
          {proposed.map((a, i) => (
            <article key={a.id ?? i} className="approval-card">
              <div>
                <strong>{pick(a, 'summary', 'title', 'action_type', 'type') || t('aiProposed')}</strong>
                {a.params && Object.keys(a.params).length > 0 && (
                  <p className="muted small">{Object.entries(a.params)
                    .map(([k, v]) => `${k}: ${v}`).join(' · ')}</p>
                )}
                {a.cost !== undefined && <span className="badge badge-info">{t('aiCost')}: {fmtNumber(locale, a.cost, 0)}</span>}
              </div>
              <div className="row-actions">
                <button type="button" className="btn btn-primary btn-sm" disabled={!a.id}
                  onClick={() => decide(a, 'approve', 'aiApproved')}>{t('approve')}</button>
                <button type="button" className="btn btn-danger btn-sm" disabled={!a.id}
                  onClick={() => decide(a, 'reject', 'aiRejected')}>{t('reject')}</button>
              </div>
            </article>
          ))}
        </section>
      )}
      <div className="ai-messages" ref={scrollRef} aria-live="polite">
        {messagesList.length === 0 && (
          <div className="ai-empty">
            <p className="muted">{t('aiEmpty')}</p>
            <p className="eyebrow eyebrow-dark">{t('aiSuggestions')}</p>
            <div className="suggestion-grid">
              {suggestions.map((k) => (
                <button key={k} type="button" className="suggestion-card" onClick={() => send(t(k))}>
                  <Icon name="ai" size={16} /><span>{t(k)}</span>
                </button>
              ))}
            </div>
          </div>
        )}
        {messagesList.map((m, i) => (
          <div key={i} className={`ai-msg ai-msg-${m.role}`}>
            <p>{m.text}</p>
            {m.meta && <small className="muted">{m.meta}</small>}
          </div>
        ))}
        {busy && <div className="ai-msg ai-msg-assistant"><p className="muted">{t('aiThinking')}</p></div>}
      </div>
      <form className="ai-composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <label className="sr-only" htmlFor={compact ? 'ai-input-compact' : 'ai-input'}>{t('aiChatPlaceholder')}</label>
        <input id={compact ? 'ai-input-compact' : 'ai-input'} value={input}
          onChange={(e) => setInput(e.target.value)} placeholder={t('aiChatPlaceholder')} />
        <button type="submit" className="btn btn-primary" disabled={busy || !input.trim()}>
          <Icon name="send" size={16} /> {t('aiSend')}
        </button>
      </form>
    </div>
  );
}

export function AiAssistant({ ctx }) {
  const { t } = ctx;
  return (
    <>
      <PageHead t={t} page="ai" />
      <section className="card"><AiChat ctx={ctx} /></section>
    </>
  );
}

// Floating assistant: button sits above the mobile nav; when the panel is
// open the button hides, so it never overlaps the composer.
export function FloatingAi({ ctx }) {
  const { t } = ctx;
  const [open, setOpen] = useState(false);
  if (!open) {
    return (
      <button type="button" className="ai-fab" aria-label={t('aiOpen')} title={t('aiOpen')}
        onClick={() => setOpen(true)}>
        <Icon name="ai" size={24} />
      </button>
    );
  }
  return (
    <section className="ai-panel" role="dialog" aria-label={t('nav_ai')}>
      <header className="ai-panel-head">
        <strong><Icon name="ai" size={17} /> {t('nav_ai')}</strong>
        <button type="button" className="icon-btn" aria-label={t('close')} onClick={() => setOpen(false)}>
          <Icon name="x" size={17} />
        </button>
      </header>
      <AiChat ctx={ctx} compact />
    </section>
  );
}

// Lead/deal detail with AI briefing tab; cost is shown before generating.
export function BriefingModal({ ctx, entityType, record, onClose }) {
  const { t, locale } = ctx;
  const credits = useCredits();
  const [tab, setTab] = useState('details');
  const [briefing, setBriefing] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const cost = credits.cost('briefing');
  const generate = async () => {
    setBusy(true); setError(null);
    try {
      const data = await api.post('/api/ai/briefing', entityType === 'lead' ? { lead_id: record.id } : { deal_id: record.id });
      setBriefing(data);
      credits.reload();
    } catch (e) { setError(e); } finally { setBusy(false); }
  };
  const text = briefing && pick(briefing, 'briefing', 'summary', 'text', 'content', 'reply');
  return (
    <Modal title={recordName(record)} onClose={onClose} wide>
      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={tab === 'details'}
          className={tab === 'details' ? 'active' : ''} onClick={() => setTab('details')}>{t('detailsTab')}</button>
        <button type="button" role="tab" aria-selected={tab === 'briefing'}
          className={tab === 'briefing' ? 'active' : ''} onClick={() => setTab('briefing')}>{t('briefingTab')}</button>
      </div>
      {tab === 'details' && (
        <dl className="detail-list">
          {flattenObject(record).slice(0, 24).map(([k, v]) => (
            <div key={k}><dt>{k.replace(/_/g, ' ')}</dt><dd>{String(v ?? '—')}</dd></div>
          ))}
        </dl>
      )}
      {tab === 'briefing' && (
        <div>
          <div className="ai-chat-head">
            <CreditsPill ctx={ctx} credits={credits} />
            <span className="badge badge-info">
              {t('briefingCostLabel')}: {cost === null ? '—' : `${fmtNumber(locale, cost, 0)} ${t('creditsPack')}`}
            </span>
          </div>
          {cost === null && <p className="muted small">{t('aiCostUnknown')}</p>}
          {!briefing && !error && <p className="muted">{t('briefingEmpty')}</p>}
          {error && (error.kind === 'not_found'
            ? <NotAvailable t={t} onRetry={generate} />
            : <p className="form-error" role="alert">{errText(error, t)}</p>)}
          {briefing && (
            <div className="briefing-body">
              <p>{text ? String(text) : JSON.stringify(briefing)}</p>
              {(briefing.credits_charged ?? briefing.credits_used) !== undefined && (
                <small className="muted">{fmtNumber(locale, briefing.credits_charged ?? briefing.credits_used, 0)} {t('creditsUsed')}</small>
              )}
            </div>
          )}
          <div className="form-actions">
            <button type="button" className="btn btn-primary" disabled={busy} onClick={generate}>
              <Icon name="ai" size={16} /> {busy ? t('aiThinking') : t('briefingGenerate')}
            </button>
          </div>
        </div>
      )}
    </Modal>
  );
}

// ---------------------------------------------------------------- scoring
export function LeadScoring({ ctx }) {
  const { t, locale, currency } = ctx;
  const leads = useResource('leads');
  const settings = useEndpoint('/api/settings');
  const [auto, setAuto] = useState(null);
  const rows = leads.rows;
  const dist = scoringDistribution(rows);
  const ranked = rankScored(rows);
  const autoValue = auto ?? settings.data?.auto_score ?? true;
  const toggleAuto = async (value) => {
    setAuto(value);
    try { await api.patch('/api/settings', { auto_score: value }); }
    catch (e) { ctx.notify(errText(e, t), 'error'); setAuto(!value); }
  };
  const ctl = useListControls(ranked.map((r) => r.row));
  const visible = ranked.filter((r) => ctl.filtered.includes(r.row));
  return (
    <>
      <PageHead t={t} page="scoring">
        <button type="button" className="btn btn-primary"
          onClick={() => act(ctx, () => api.post('/api/leads/score-all', {}), 'scoreAllDone', leads.reload).catch(() => {})}>
          <Icon name="scoring" size={16} /> {t('scoreAll')}
        </button>
      </PageHead>
      <div className="kpi-grid">
        <KpiCard icon="flame" tone="hot" label={t('score_hot')} value={fmtNumber(locale, dist.hot, 0)} />
        <KpiCard icon="scoring" tone="warm" label={t('score_warm')} value={fmtNumber(locale, dist.warm, 0)} />
        <KpiCard icon="leads" tone="cold" label={t('score_cold')} value={fmtNumber(locale, dist.cold, 0)} />
        <KpiCard icon="leads" label={t('unscored')} value={fmtNumber(locale, dist.unscored, 0)} />
      </div>
      <section className="card">
        <div className="card-head-row">
          <h2>{t('distribution')}</h2>
          <Toggle checked={autoValue} onChange={toggleAuto} label={t('autoScoring')} />
        </div>
        <p className="muted small">{t('autoScoringHint')}</p>
        <div className="dist-bar" role="img" aria-label={t('distribution')}>
          {['hot', 'warm', 'cold'].map((band) => {
            const total = Math.max(1, dist.hot + dist.warm + dist.cold);
            return <i key={band} className={`dist-${band}`} style={{ width: `${dist[band] / total * 100}%` }} />;
          })}
        </div>
      </section>
      <Toolbar t={t} ctl={ctl} statuses={null} />
      {leads.loading
        ? <StateView t={t} loading />
        : leads.error ? <StateView t={t} error={leads.error} onRetry={leads.reload} />
          : visible.length === 0
            ? <StateView t={t} empty emptyText={ctl.q ? t('noResults') : undefined} />
            : (
              <div className="card table-card">
                <h2 className="card-title">{t('rankedLeads')}</h2>
                <table className="table">
                  <thead><tr><th>{t('leadName')}</th><th>{t('score')}</th><th>{t('signals')}</th>
                    <th>{t('expectedValue')}</th><th>{t('status')}</th></tr></thead>
                  <tbody>
                    {visible.slice(0, 50).map(({ row, score }) => (
                      <tr key={row.id}>
                        <td><strong>{recordName(row)}</strong>
                          {row.company_name && <div className="muted small">{row.company_name}</div>}</td>
                        <td>
                          <ScoreBadge t={t} score={score} />
                          <ProgressBar percent={score} label={t('score')} />
                        </td>
                        <td>{asList(row, 'score_signals', 'signals').length
                          ? asList(row, 'score_signals', 'signals').map((sig, i) => (
                            <span key={i} className="badge badge-info signal-chip">
                              {typeof sig === 'string' ? sig
                                : `${sig.signal || sig.label || ''}${sig.points !== undefined ? ` ${sig.points >= 0 ? '+' : ''}${sig.points}` : ''}`}
                            </span>))
                          : <span className="muted small">—</span>}</td>
                        <td>{fmtMoney(locale, pick(row, 'amount', 'expected_value', 'value'), row.currency || currency)}</td>
                        <td>{row.status ? <Badge t={t} value={row.status} /> : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
    </>
  );
}

// ---------------------------------------------------------------- forecast
export function ForecastSection({ ctx, deals }) {
  const { t, locale, currency } = ctx;
  const server = useEndpoint('/api/forecast');
  const own = useResource('deals', undefined, !deals && server.notAvailable);
  const rows = deals || own.rows;
  const computed = useMemo(() => forecastDeals(rows, { fallbackCurrency: currency }), [rows, currency]);
  const fc = useMemo(() => {
    if (!server.data) return computed;
    const groups = Object.values(server.data.by_currency || {}).map((g) => ({
      currency: g.currency, openValue: Number(g.pipeline_value) || 0,
      weightedValue: Number(g.weighted_value) || 0, projectedValue: null,
      count: g.open_deals || 0, missingProbability: 0,
    }));
    return {
      groups,
      atRisk: asList(server.data, 'at_risk').map((deal) => ({
        deal, idleDays: deal.idle_days ?? null, closeInDays: null,
        reasons: deal.risk_reasons || [],
      })),
      stale: asList(server.data, 'stale_deals').map((deal) => ({
        deal, idleDays: deal.idle_days ?? '—',
      })),
      openCount: server.data.open_deals || 0,
    };
  }, [server.data, computed]);
  return (
    <section className="card">
      <div className="card-head-row">
        <div>
          <span className="eyebrow eyebrow-dark">{t('forecast')}</span>
          <h2>{t('weightedPipeline')}</h2>
          <p className="muted small">{t('forecastHint')}</p>
        </div>
      </div>
      {server.loading || (own.loading && !deals) ? <StateView t={t} loading /> : fc.groups.length === 0
        ? <p className="muted">{t('noReportData')}</p>
        : (
          <>
            <div className="forecast-grid">
              {fc.groups.map((g) => (
                <article key={g.currency} className="forecast-card">
                  <span className="badge badge-info">{g.currency}</span>
                  <dl className="totals">
                    <div><dt>{t('openPipeline')}</dt><dd>{fmtMoney(locale, g.openValue, g.currency)}</dd></div>
                    <div><dt>{t('weightedPipeline')}</dt><dd>{fmtMoney(locale, g.weightedValue, g.currency)}</dd></div>
                    {g.projectedValue !== null && g.projectedValue !== undefined && (
                      <div><dt>{t('projectedClose')}</dt><dd>{fmtMoney(locale, g.projectedValue, g.currency)}</dd></div>
                    )}
                  </dl>
                  {g.missingProbability > 0 && (
                    <small className="muted">{fmtNumber(locale, g.missingProbability, 0)} {t('missingProbability')}</small>
                  )}
                </article>
              ))}
            </div>
            <div className="dash-grid">
              <div>
                <h3>{t('atRisk')}</h3>
                {fc.atRisk.length ? (
                  <ul className="mini-list">
                    {fc.atRisk.slice(0, 8).map(({ deal, idleDays, closeInDays, reasons }) => (
                      <li key={deal.id}>
                        <span><strong>{recordName(deal)}</strong>
                          <span className="muted small"> · {reasons?.length ? reasons.join(' · ')
                            : closeInDays !== null && closeInDays < 0
                              ? t('closeOverdue') : `${idleDays ?? '—'} ${t('idleDays')}`}</span></span>
                        <span>{fmtMoney(locale, recordAmount(deal), deal.currency || currency)}</span>
                      </li>
                    ))}
                  </ul>
                ) : <p className="muted">{t('noAtRisk')}</p>}
              </div>
              <div>
                <h3>{t('staleDeals')}</h3>
                {fc.stale.length ? (
                  <ul className="mini-list">
                    {fc.stale.slice(0, 8).map(({ deal, idleDays }) => (
                      <li key={deal.id}>
                        <span><strong>{recordName(deal)}</strong>
                          <span className="muted small"> · {idleDays} {t('idleDays')}</span></span>
                        <span>{fmtMoney(locale, recordAmount(deal), deal.currency || currency)}</span>
                      </li>
                    ))}
                  </ul>
                ) : <p className="muted">{t('noStale')}</p>}
              </div>
            </div>
          </>
        )}
    </section>
  );
}

// ---------------------------------------------------------------- targets
export function Targets({ ctx }) {
  const { t, locale, currency } = ctx;
  const ep = useEndpoint('/api/targets/progress', { fallbackPath: '/api/targets' });
  const suggestedEp = useEndpoint('/api/targets/suggested');
  const deals = useResource('deals', undefined, suggestedEp.notAvailable);
  const [editing, setEditing] = useState(null);
  const rows = asList(ep.data, 'targets', 'items');
  const derived = useMemo(() => {
    if (!suggestedEp.notAvailable) return [];
    const won = deals.rows.filter((d) => d.status === 'won');
    return groupByCurrency(won, recordAmount, currency).map((g) => ({
      id: `derived-${g.currency}`, metric: 'revenue', period: 'quarterly',
      currency: g.currency, target_value: Math.round(g.total * 1.2), derived: true,
    }));
  }, [suggestedEp.notAvailable, deals.rows, currency]);
  const suggested = suggestedEp.data ? asList(suggestedEp.data, 'suggested', 'targets', 'items') : derived;
  const fields = [
    { name: 'name', label: t('name'), required: true, wide: true },
    { name: 'metric', label: t('targetMetric'), type: 'select', default: 'revenue',
      options: ['revenue', 'won_deals_value'].map((m) => ({ value: m, label: t(`metric_${m}`) })) },
    { name: 'period', label: t('period'), default: new Date().toISOString().slice(0, 7) },
    { name: 'target_amount', label: t('targetValue'), type: 'number', step: '0.01', min: '0', required: true },
    { name: 'currency', label: t('currency'), type: 'select', default: currency,
      options: currencyOptions(locale, currency) },
  ];
  const save = (body) => act(ctx, () => (editing?.id && !String(editing.id).startsWith('derived')
    ? api.patch(`/api/targets/${editing.id}`, body) : api.post('/api/targets', body)),
  editing?.id ? 'saved' : 'created', ep.reload);
  const moneyish = () => true;
  return (
    <>
      <PageHead t={t} page="targets">
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('newTarget')}
        </button>
      </PageHead>
      {ep.loading ? <StateView t={t} loading />
        : ep.notAvailable ? <NotAvailable t={t} onRetry={ep.reload} />
          : ep.error ? <StateView t={t} error={ep.error} onRetry={ep.reload} />
            : rows.length === 0 ? <StateView t={t} empty emptyText={t('noTargets')} />
              : (
                <div className="feature-grid">
                  {rows.map((row) => {
                    const prog = targetProgress(row);
                    const fmt = (v) => (v === null ? '—'
                      : moneyish(row) ? fmtMoney(locale, v, row.currency || currency) : fmtNumber(locale, v));
                    return (
                      <article key={row.id} className="feature-card target-card">
                        <span className="eyebrow eyebrow-dark">
                          {messages.en[`metric_${row.metric}`] ? t(`metric_${row.metric}`) : row.metric} · {row.period || '—'}
                        </span>
                        <h3>{row.name || recordName(row)}</h3>
                        <p><strong>{fmt(prog.current)}</strong> <span className="muted">/ {fmt(prog.goal)}</span></p>
                        <ProgressBar percent={prog.percent} label={t('progress')} />
                        <p className="muted small">{t('progress')}: {prog.percent === null ? '—' : fmtPercent(locale, prog.percent)}</p>
                        <div className="row-actions">
                          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(row)}>{t('edit')}</button>
                          <button type="button" className="btn btn-danger btn-sm"
                            onClick={() => window.confirm(t('confirmDelete'))
                              && act(ctx, () => api.del(`/api/targets/${row.id}`), 'deleted', ep.reload).catch(() => {})}>{t('delete')}</button>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
      <section className="card">
        <h2>{t('suggestedTargets')}</h2>
        <p className="muted small">{t('suggestedHint')}</p>
        {suggested.length === 0 ? <p className="muted">{t('noTargets')}</p> : (
          <ul className="mini-list">
            {suggested.map((s, i) => (
              <li key={s.id ?? i}>
                <span><strong>{s.name || (messages.en[`metric_${s.metric}`] ? t(`metric_${s.metric}`) : s.metric)}</strong>
                  {' · '}{fmtMoney(locale, pick(s, 'suggested_amount', 'target_amount', 'target_value', 'goal', 'target'), s.currency || currency)}
                  {s.period && <span className="muted small"> · {s.period}</span>}
                  {s.basis && <span className="muted small block">{s.basis}</span>}
                  {s.derived && <span className="badge badge-warn signal-chip">{t('derivedFromWon')}</span>}</span>
                <button type="button" className="btn btn-soft btn-sm" onClick={() => setEditing({
                  name: s.name || '', metric: s.metric || 'revenue',
                  period: s.period || new Date().toISOString().slice(0, 7),
                  target_amount: pick(s, 'suggested_amount', 'target_amount', 'target_value', 'goal', 'target'),
                  currency: s.currency || currency,
                })}>{t('adoptSuggestion')}</button>
              </li>
            ))}
          </ul>
        )}
      </section>
      {editing && (
        <FormModal t={t} title={editing.id ? t('editTarget') : t('newTarget')} fields={fields}
          initial={{ ...editing, target_amount: editing.target_amount ?? editing.amount ?? '' }}
          onClose={() => setEditing(null)} onSubmit={save} />
      )}
    </>
  );
}

// ---------------------------------------------------------------- automations
export function Automations({ ctx }) {
  const { t, locale } = ctx;
  const ep = useEndpoint('/api/automations');
  const [editing, setEditing] = useState(null);
  const [logFor, setLogFor] = useState(null);
  const rows = asList(ep.data, 'automations', 'items');
  const ctl = useListControls(rows);
  const fields = [
    { name: 'name', label: t('name'), required: true, wide: true },
    { name: 'trigger', label: t('trigger'), type: 'select', required: true, default: 'lead_created',
      options: AUTOMATION_TRIGGERS.map((v) => ({ value: v, label: t(`trigger_${v}`) })) },
    { name: 'condition_field', label: `${t('condition')} · ${t('conditionField')}`, type: 'select',
      options: AUTOMATION_CONDITION_FIELDS.map((v) => ({ value: v, label: v })) },
    { name: 'condition_operator', label: t('operator'), type: 'select', default: 'eq',
      options: AUTOMATION_OPERATORS.map((v) => ({ value: v, label: t(`operator_${v}`) })) },
    { name: 'condition_value', label: t('conditionValue') },
    { name: 'action', label: t('autoAction'), type: 'select', required: true, default: 'create_activity',
      options: AUTOMATION_ACTIONS.map((v) => ({ value: v, label: t(`autoaction_${v}`) })) },
    { name: 'action_value', label: t('actionValue'), wide: true },
  ];
  const normalize = (row) => {
    const condition = (Array.isArray(row.conditions) ? row.conditions[0] : row.condition) || {};
    const action = (Array.isArray(row.actions) ? row.actions[0] : null) || {};
    return {
      ...row,
      trigger: pick(row, 'trigger', 'trigger_type') || '',
      condition_field: condition.field || '',
      condition_operator: condition.operator || 'eq',
      condition_value: condition.value ?? '',
      action: action.type || pick(row, 'action', 'action_type') || '',
      action_value: action.value ?? action.message ?? action.stage ?? action.tag ?? '',
    };
  };
  const save = (body) => {
    const payload = {
      name: body.name,
      trigger: body.trigger,
      conditions: body.condition_field
        ? [{ field: body.condition_field, operator: body.condition_operator, value: body.condition_value }]
        : [],
      actions: [{ type: body.action, value: body.action_value || undefined,
        message: body.action_value || undefined, stage: body.action_value || undefined,
        tag: body.action_value || undefined }],
    };
    return act(ctx, () => (editing?.id
      ? api.patch(`/api/automations/${editing.id}`, payload)
      : api.post('/api/automations', payload)), editing?.id ? 'saved' : 'created', ep.reload);
  };
  const toggle = (row, value) => act(ctx, async () => {
    try { await api.patch(`/api/automations/${row.id}`, { enabled: value }); }
    catch (e) {
      if (e.kind === 'not_found' || e.kind === 'validation') {
        await api.post(`/api/automations/${row.id}/${value ? 'enable' : 'disable'}`, {});
      } else throw e;
    }
  }, 'saved', ep.reload).catch(() => {});
  return (
    <>
      <PageHead t={t} page="automations">
        <button type="button" className="btn btn-ghost"
          onClick={() => act(ctx, () => api.post('/api/automations/evaluate', { trigger: 'stale_check' }), 'saved', ep.reload).catch(() => {})}>
          {t('evaluateStale')}</button>
        <button type="button" className="btn btn-ghost"
          onClick={() => act(ctx, () => api.post('/api/automations/evaluate', { trigger: 'followup_due' }), 'saved', ep.reload).catch(() => {})}>
          {t('evaluateFollowups')}</button>
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('newAutomation')}
        </button>
      </PageHead>
      <Toolbar t={t} ctl={ctl} statuses={null} />
      {ep.loading ? <StateView t={t} loading />
        : ep.notAvailable ? <NotAvailable t={t} onRetry={ep.reload} />
          : ep.error ? <StateView t={t} error={ep.error} onRetry={ep.reload} />
            : ctl.filtered.length === 0
              ? <StateView t={t} empty emptyText={ctl.q ? t('noResults') : undefined} />
              : (
                <div className="card table-card">
                  <table className="table">
                    <thead><tr><th>{t('name')}</th><th>{t('trigger')}</th><th>{t('condition')}</th>
                      <th>{t('autoAction')}</th><th>{t('status')}</th><th>{t('actions')}</th></tr></thead>
                    <tbody>
                      {ctl.paged.items.map((raw) => {
                        const row = normalize(raw);
                        const enabled = raw.enabled === true || raw.status === 'enabled' || raw.status === 'active';
                        return (
                          <tr key={raw.id}>
                            <td><strong>{recordName(raw)}</strong></td>
                            <td>{messages.en[`trigger_${row.trigger}`] ? t(`trigger_${row.trigger}`) : row.trigger || '—'}</td>
                            <td className="muted small">{row.condition_field
                              ? `${row.condition_field} ${messages.en[`operator_${row.condition_operator}`] ? t(`operator_${row.condition_operator}`) : row.condition_operator} ${row.condition_value}`
                              : '—'}</td>
                            <td>{messages.en[`autoaction_${row.action}`] ? t(`autoaction_${row.action}`) : row.action || '—'}</td>
                            <td><Badge t={t} value={enabled ? 'enabled' : 'disabled'} /></td>
                            <td><div className="row-actions">
                              <Toggle checked={enabled} label={t('enable')}
                                onChange={(v) => toggle(raw, v)} />
                              <button type="button" className="btn btn-ghost btn-sm"
                                onClick={() => setLogFor(logFor === raw.id ? null : raw.id)}>{t('executions')}</button>
                              <button type="button" className="btn btn-ghost btn-sm"
                                onClick={() => setEditing(row)}>{t('edit')}</button>
                              <button type="button" className="btn btn-danger btn-sm"
                                onClick={() => window.confirm(t('confirmDelete'))
                                  && act(ctx, () => api.del(`/api/automations/${raw.id}`), 'deleted', ep.reload).catch(() => {})}>{t('delete')}</button>
                            </div></td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  <Pagination t={t} ctl={ctl} />
                </div>
              )}
      {logFor !== null && <ExecutionLog ctx={ctx} automationId={logFor} />}
      {editing && (
        <FormModal t={t} title={editing.id ? t('editAutomation') : t('newAutomation')} fields={fields}
          initial={editing} onClose={() => setEditing(null)} onSubmit={save} />
      )}
    </>
  );
}

function ExecutionLog({ ctx, automationId }) {
  const { t, locale } = ctx;
  const ep = useEndpoint('/api/automations/executions');
  const rows = asList(ep.data, 'executions', 'items', 'logs')
    .filter((r) => String(r.rule_id ?? r.parent_id ?? automationId) === String(automationId));
  return (
    <section className="card">
      <h2>{t('executions')}</h2>
      {ep.loading ? <StateView t={t} loading />
        : ep.notAvailable ? <NotAvailable t={t} onRetry={ep.reload} />
          : rows.length === 0 ? <p className="muted">{t('noExecutions')}</p>
            : (
              <ul className="mini-list">
                {rows.slice(0, 20).map((r, i) => (
                  <li key={r.id ?? i}>
                    <span>{pick(r, 'message', 'result', 'action', 'trigger') || recordName(r)}
                      {r.status && <> · <Badge t={t} value={r.status} /></>}</span>
                    <span className="muted small">{fmtDateTime(locale, pick(r, 'created_at', 'executed_at', 'timestamp'))}</span>
                  </li>
                ))}
              </ul>
            )}
    </section>
  );
}

// ---------------------------------------------------------------- import wizard
export function ImportWizard({ ctx, defaultEntity = 'leads', onClose, onDone }) {
  const { t, locale } = ctx;
  const [entity, setEntity] = useState(defaultEntity);
  const [parsed, setParsed] = useState(null);
  const [mapping, setMapping] = useState({});
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [csvText, setCsvText] = useState('');
  const [serverPreview, setServerPreview] = useState(null);
  const fields = IMPORT_ENTITIES[entity] || [];
  const { records, errors } = useMemo(
    () => (parsed ? mapImportRows(parsed.rows, mapping, entity) : { records: [], errors: [] }),
    [parsed, mapping, entity],
  );
  const badRows = new Set(errors.map((e) => e.row));
  const valid = records.filter((_, i) => !badRows.has(i + 2));
  const onFile = async (file) => {
    if (!file) return;
    const text = await file.text();
    setCsvText(text);
    const data = parseCsv(text);
    setParsed(data);
    setMapping(autoMapColumns(data.headers, entity));
    setResult(null);
  };
  useEffect(() => {
    if (!parsed || !csvText || !['leads', 'contacts'].includes(entity)) {
      setServerPreview(null);
      return undefined;
    }
    let live = true;
    const serverMapping = Object.fromEntries(
      Object.entries(mapping).filter(([, header]) => header)
        .map(([field, header]) => [header, field]),
    );
    api.post('/api/imports/preview', { resource: entity, csv_text: csvText, mapping: serverMapping })
      .then((d) => { if (live) setServerPreview(d); })
      .catch(() => { if (live) setServerPreview(null); });
    return () => { live = false; };
  }, [parsed, csvText, entity, mapping]);
  const changeEntity = (value) => {
    setEntity(value);
    if (parsed) setMapping(autoMapColumns(parsed.headers, value));
  };
  const commit = async () => {
    setBusy(true);
    let imported = 0;
    const failures = [];
    try {
      if (!['leads', 'contacts'].includes(entity)) throw Object.assign(new Error('fallback'), { kind: 'not_found' });
      const serverMapping = Object.fromEntries(
        Object.entries(mapping).filter(([, header]) => header)
          .map(([field, header]) => [header, field]),
      );
      const data = await api.post('/api/imports/commit', {
        resource: entity, csv_text: csvText, mapping: serverMapping,
      });
      imported = Number(pick(data || {}, 'created', 'imported', 'count')) || 0;
      asList(data, 'errors', 'failures').forEach((e) => failures.push(
        typeof e === 'string' ? e : `${t('rowLabel')} ${e.row}: ${(e.errors || [e.message]).join(', ')}`,
      ));
    } catch (e) {
      if (e.kind !== 'not_found') {
        ctx.notify(errText(e, t), 'error');
        setBusy(false);
        return;
      }
      // Fallback: create rows one by one through the generic resource API.
      for (const record of valid) {
        try { await resourceCreate(entity, record); imported += 1; }
        catch (err) { failures.push(`${recordName(record)}: ${errText(err, t)}`); }
      }
    }
    setResult({ imported, failures });
    setBusy(false);
    if (onDone) onDone();
  };
  return (
    <Modal title={t('importTitle')} onClose={onClose} wide>
      <ol className="wizard-steps">
        <li className={!parsed ? 'active' : ''}>{t('importStepUpload')}</li>
        <li className={parsed && !result ? 'active' : ''}>{t('importStepMap')} · {t('importStepPreview')}</li>
        <li className={result ? 'active' : ''}>{t('importResult')}</li>
      </ol>
      <div className="form-grid">
        <label className="field"><span>{t('importEntity')}</span>
          <select value={entity} onChange={(e) => changeEntity(e.target.value)}>
            {Object.keys(IMPORT_ENTITIES).map((k) => (
              <option key={k} value={k}>{t(`entity_${k}`)}</option>
            ))}
          </select></label>
        <label className="field"><span>{t('importChooseFile')}</span>
          <input type="file" accept=".csv,text/csv" onChange={(e) => onFile(e.target.files?.[0])} /></label>
      </div>
      {parsed && (
        <>
          <p className="muted">{fmtNumber(locale, parsed.rows.length, 0)} {t('importRows')}</p>
          <div className="form-grid">
            {fields.map((field) => (
              <label key={field} className="field">
                <span>{field} ← {t('mapColumn')}</span>
                <select value={mapping[field] || ''}
                  onChange={(e) => setMapping({ ...mapping, [field]: e.target.value })}>
                  <option value="">{t('skipColumn')}</option>
                  {parsed.headers.map((h) => <option key={h} value={h}>{h}</option>)}
                </select>
              </label>
            ))}
          </div>
          {serverPreview && (
            <p className="muted small">{t('serverPreview')}: {fmtNumber(locale, serverPreview.valid_rows ?? 0, 0)} {t('validRows')}
              {' · '}{fmtNumber(locale, serverPreview.invalid_rows ?? 0, 0)} {t('invalidRows')}</p>
          )}
          {errors.length > 0 && (
            <div className="notice" role="alert">
              <strong>{t('importErrors')} ({fmtNumber(locale, errors.length, 0)})</strong>
              <ul>
                {errors.slice(0, 10).map((e, i) => (
                  <li key={i}>{t('rowLabel')} {e.row} · {e.field}: {t(`importErr_${e.code}`)}</li>
                ))}
              </ul>
            </div>
          )}
          <div className="table-scroll">
            <table className="table">
              <thead><tr>{fields.filter((f) => mapping[f]).map((f) => <th key={f}>{f}</th>)}</tr></thead>
              <tbody>
                {records.slice(0, 5).map((r, i) => (
                  <tr key={i} className={badRows.has(i + 2) ? 'row-overdue' : ''}>
                    {fields.filter((f) => mapping[f]).map((f) => <td key={f}>{String(r[f] ?? '—')}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {result && (
        <p className="notice" role="status">
          {t('importResult')}: {fmtNumber(locale, result.imported, 0)} {t('importImported')}
          {result.failures.length > 0 && <> · {fmtNumber(locale, result.failures.length, 0)} {t('importFailed')}</>}
          {result.failures.slice(0, 5).map((f, i) => <span key={i} className="block small">{f}</span>)}
        </p>
      )}
      <div className="form-actions">
        <button type="button" className="btn btn-ghost" onClick={onClose}>{t('close')}</button>
        <button type="button" className="btn btn-primary" disabled={!parsed || busy || valid.length === 0}
          onClick={commit}>
          <Icon name="upload" size={15} /> {busy ? t('loading') : `${t('importCommit')} (${fmtNumber(locale, valid.length, 0)})`}
        </button>
      </div>
    </Modal>
  );
}

function downloadCsv(filename, text) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

// ---------------------------------------------------------------- contacts/accounts
function EntityPage({ ctx, resource, page, title, fields, columns, importEntity }) {
  const { t, locale } = ctx;
  const ep = useEndpoint(`/api/${resource}`);
  const res = {
    rows: asList(ep.data, 'items', resource), loading: ep.loading,
    error: ep.error, reload: ep.reload,
  };
  const ctl = useListControls(res.rows);
  const [editing, setEditing] = useState(null);
  const [importing, setImporting] = useState(false);
  const save = (body) => act(ctx, () => (editing?.id
    ? api.patch(`/api/${resource}/${editing.id}`, body)
    : api.post(`/api/${resource}`, body)),
  editing?.id ? 'saved' : 'created', res.reload);
  return (
    <>
      <PageHead t={t} page={page} title={title}>
        <button type="button" className="btn btn-ghost" disabled={!res.rows.length}
          onClick={() => downloadCsv(`${resource}.csv`, toCsv(res.rows, columns.map((c) => c.key)))}>
          <Icon name="download" size={15} /> {t('exportData')}
        </button>
        <button type="button" className="btn btn-ghost" onClick={() => setImporting(true)}>
          <Icon name="upload" size={15} /> {t('importData')}
        </button>
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('add')}
        </button>
      </PageHead>
      <Toolbar t={t} ctl={ctl} statuses={['active', 'disabled']} />
      {res.loading ? <StateView t={t} loading />
        : res.error?.kind === 'not_found' ? <NotAvailable t={t} onRetry={res.reload} />
          : res.error ? <StateView t={t} error={res.error} onRetry={res.reload} />
            : ctl.filtered.length === 0
              ? <StateView t={t} empty emptyText={ctl.q || ctl.status ? t('noResults') : undefined} />
              : (
                <div className="card table-card">
                  <table className="table">
                    <thead><tr>{columns.map((c) => <th key={c.key}>{c.label}</th>)}<th>{t('actions')}</th></tr></thead>
                    <tbody>
                      {ctl.paged.items.map((row) => (
                        <tr key={row.id}>
                          {columns.map((c) => (
                            <td key={c.key}>{c.render ? c.render(row) : (row[c.key] || '—')}</td>
                          ))}
                          <td><div className="row-actions">
                            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(row)}>{t('edit')}</button>
                            <button type="button" className="btn btn-danger btn-sm"
                              onClick={() => window.confirm(t('confirmDelete'))
                                && act(ctx, () => api.del(`/api/${resource}/${row.id}`), 'deleted', res.reload).catch(() => {})}>{t('delete')}</button>
                          </div></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <Pagination t={t} ctl={ctl} />
                </div>
              )}
      {editing && (
        <FormModal t={t} title={editing.id ? t('edit') : t('add')} fields={fields}
          initial={editing} onClose={() => setEditing(null)} onSubmit={save} />
      )}
      {importing && (
        <ImportWizard ctx={ctx} defaultEntity={importEntity}
          onClose={() => setImporting(false)} onDone={res.reload} />
      )}
    </>
  );
}

export function Contacts({ ctx }) {
  const { t } = ctx;
  return (
    <EntityPage ctx={ctx} resource="contacts" page="contacts" importEntity="contacts"
      fields={[
        { name: 'name', label: t('name'), required: true },
        { name: 'company_name', label: ctx.ent.account },
        { name: 'email', label: t('email'), type: 'email' },
        { name: 'phone', label: t('phone'), type: 'tel' },
        { name: 'job_title', label: t('jobTitle') },
        { name: 'status', label: t('status'), type: 'select', default: 'active',
          options: ['active', 'disabled'].map((s) => ({ value: s, label: statusLabel(t, s) })) },
        { name: 'notes', label: t('notes'), type: 'textarea', wide: true },
      ]}
      columns={[
        { key: 'name', label: t('name'), render: (r) => <strong>{recordName(r)}</strong> },
        { key: 'company_name', label: ctx.ent.account },
        { key: 'email', label: t('email') },
        { key: 'phone', label: t('phone') },
        { key: 'job_title', label: t('jobTitle') },
        { key: 'status', label: t('status'), render: (r) => (r.status ? <Badge t={t} value={r.status} /> : '—') },
      ]} />
  );
}

export function Accounts({ ctx }) {
  const { t } = ctx;
  return (
    <EntityPage ctx={ctx} resource="accounts" page="accounts" title={ctx.ent.accounts} importEntity="accounts"
      fields={[
        { name: 'name', label: t('name'), required: true },
        { name: 'industry', label: t('industry') },
        { name: 'website', label: t('website') },
        { name: 'email', label: t('email'), type: 'email' },
        { name: 'phone', label: t('phone'), type: 'tel' },
        { name: 'city', label: t('city') },
        { name: 'country', label: t('country') },
        { name: 'status', label: t('status'), type: 'select', default: 'active',
          options: ['active', 'disabled'].map((s) => ({ value: s, label: statusLabel(t, s) })) },
        { name: 'notes', label: t('notes'), type: 'textarea', wide: true },
      ]}
      columns={[
        { key: 'name', label: t('name'), render: (r) => <strong>{recordName(r)}</strong> },
        { key: 'industry', label: t('industry') },
        { key: 'email', label: t('email') },
        { key: 'phone', label: t('phone') },
        { key: 'city', label: t('city') },
        { key: 'status', label: t('status'), render: (r) => (r.status ? <Badge t={t} value={r.status} /> : '—') },
      ]} />
  );
}

// ---------------------------------------------------------------- lead forms
const FORM_FIELD_OPTIONS = ['name', 'email', 'phone', 'company_name', 'message'];
export function LeadForms({ ctx }) {
  const { t, locale } = ctx;
  const ep = useEndpoint('/api/lead-forms');
  const [editing, setEditing] = useState(null);
  const [snippetFor, setSnippetFor] = useState(null);
  const rows = asList(ep.data, 'forms', 'lead_forms', 'items');
  const fieldLabel = (f) => ({ name: t('name'), email: t('email'), phone: t('phone'),
    company_name: t('leadCompany'), message: t('message') }[f] || f);
  return (
    <>
      <PageHead t={t} page="leadforms">
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('newLeadForm')}
        </button>
      </PageHead>
      {ep.loading ? <StateView t={t} loading />
        : ep.notAvailable ? <NotAvailable t={t} onRetry={ep.reload} />
          : ep.error ? <StateView t={t} error={ep.error} onRetry={ep.reload} />
            : rows.length === 0 ? <StateView t={t} empty />
              : (
                <div className="feature-grid">
                  {rows.map((form) => (
                    <article key={form.id} className="feature-card">
                      <span className="eyebrow eyebrow-dark">{t('nav_leadforms')}</span>
                      <h3>{recordName(form)}</h3>
                      <p className="muted small">
                        {asList(form, 'fields').map((f) => fieldLabel(typeof f === 'string' ? f : f.key || f.name)).join(' · ') || '—'}
                      </p>
                      <p>{form.status && <Badge t={t} value={form.status} />}{' '}
                        <span className="muted small">{t('submissions')}: {fmtNumber(locale, pick(form, 'submissions', 'submission_count') ?? 0, 0)}</span></p>
                      <div className="row-actions">
                        <button type="button" className="btn btn-soft btn-sm"
                          onClick={() => setSnippetFor(snippetFor === form.id ? null : form.id)}>{t('embedCode')}</button>
                        <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(form)}>{t('edit')}</button>
                        <button type="button" className="btn btn-danger btn-sm"
                          onClick={() => window.confirm(t('confirmDelete'))
                            && act(ctx, () => api.del(`/api/lead-forms/${form.id}`), 'deleted', ep.reload).catch(() => {})}>{t('delete')}</button>
                      </div>
                      {snippetFor === form.id && (
                        <div className="snippet-box">
                          <pre dir="ltr">{embedSnippet(form, API_BASE)}</pre>
                          <button type="button" className="btn btn-ghost btn-sm"
                            onClick={async () => {
                              try { await navigator.clipboard.writeText(embedSnippet(form, API_BASE)); ctx.notify(t('copied')); }
                              catch { ctx.notify(t('errorTitle'), 'error'); }
                            }}><Icon name="copy" size={14} /> {t('copy')}</button>
                        </div>
                      )}
                    </article>
                  ))}
                </div>
              )}
      <section className="card">
        <CustomFields ctx={ctx} />
      </section>
      {editing && (
        <LeadFormEditor ctx={ctx} initial={editing} fieldLabel={fieldLabel}
          onClose={() => setEditing(null)} onSaved={ep.reload} />
      )}
    </>
  );
}

function LeadFormEditor({ ctx, initial, fieldLabel, onClose, onSaved }) {
  const { t } = ctx;
  const [name, setName] = useState(initial.name || initial.title || '');
  const [status, setStatus] = useState(initial.status || 'active');
  const [selected, setSelected] = useState(() => {
    const existing = asList(initial, 'fields').map((f) => (typeof f === 'string' ? f : f.key || f.name));
    return existing.length ? existing : ['name', 'email', 'phone'];
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const submit = async (e) => {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const body = { name, title: name, status,
        fields: selected.map((key) => ({ key, label: fieldLabel(key), required: key === 'name' || key === 'email' })) };
      if (initial.id) await api.patch(`/api/lead-forms/${initial.id}`, body);
      else await api.post('/api/lead-forms', body);
      ctx.notify(t(initial.id ? 'saved' : 'created'));
      onSaved(); onClose();
    } catch (err) { setError(errText(err, t)); } finally { setBusy(false); }
  };
  return (
    <Modal title={initial.id ? t('editLeadForm') : t('newLeadForm')} onClose={onClose}>
      <form onSubmit={submit} className="form-grid">
        <label className="field field-wide"><span>{t('name')} *</span>
          <input required value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label className="field"><span>{t('status')}</span>
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            {['active', 'disabled', 'draft'].map((s) => (
              <option key={s} value={s}>{statusLabel(t, s)}</option>
            ))}
          </select></label>
        <fieldset className="field field-wide hosting-fieldset">
          <legend>{t('formFields')}</legend>
          {FORM_FIELD_OPTIONS.map((f) => (
            <label key={f} className="check-row">
              <input type="checkbox" checked={selected.includes(f)}
                onChange={(e) => setSelected(e.target.checked
                  ? [...selected, f] : selected.filter((x) => x !== f))} />
              <span>{fieldLabel(f)}</span>
            </label>
          ))}
        </fieldset>
        {error && <p className="form-error field-wide" role="alert">{error}</p>}
        <div className="form-actions field-wide">
          <button type="button" className="btn btn-ghost" onClick={onClose}>{t('cancel')}</button>
          <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? t('loading') : t('save')}</button>
        </div>
      </form>
    </Modal>
  );
}

export function CustomFields({ ctx }) {
  const { t } = ctx;
  const ep = useEndpoint('/api/custom-fields?entity=lead');
  const [form, setForm] = useState({ label: '', key: '', type: 'text', required: false });
  const rows = asList(ep.data, 'fields', 'custom_fields', 'items');
  const add = async (e) => {
    e.preventDefault();
    await act(ctx, () => api.post('/api/custom-fields', { label: form.label, key: form.key, field_type: form.type, required: form.required }), 'created', ep.reload)
      .then(() => setForm({ label: '', key: '', type: 'text', required: false }))
      .catch(() => {});
  };
  return (
    <div>
      <h2>{t('customFields')}</h2>
      {ep.loading ? <StateView t={t} loading />
        : ep.notAvailable ? <NotAvailable t={t} onRetry={ep.reload} />
          : rows.length === 0 ? <p className="muted">{t('noCustomFields')}</p>
            : (
              <ul className="mini-list">
                {rows.map((f) => (
                  <li key={f.id ?? f.key}>
                    <span><strong>{f.label || f.name || f.key}</strong>{' '}
                      <code>{f.key}</code>{' '}
                      <span className="badge badge-info">
                        {messages.en[`fieldtype_${f.field_type || f.type}`]
                          ? t(`fieldtype_${f.field_type || f.type}`) : (f.field_type || f.type)}
                      </span>
                      {f.required && <span className="badge badge-warn signal-chip">{t('requiredField')}</span>}</span>
                    <button type="button" className="btn btn-danger btn-sm"
                      onClick={() => window.confirm(t('confirmDelete'))
                        && act(ctx, () => api.del(`/api/custom-fields/${f.id ?? f.key}`), 'deleted', ep.reload).catch(() => {})}>{t('delete')}</button>
                  </li>
                ))}
              </ul>
            )}
      <form onSubmit={add} className="form-grid">
        <label className="field"><span>{t('customFieldLabel')} *</span>
          <input required value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} /></label>
        <label className="field"><span>{t('customFieldKey')} *</span>
          <input required dir="ltr" value={form.key}
            onChange={(e) => setForm({ ...form, key: e.target.value.replace(/[^a-z0-9_]/gi, '_').toLowerCase() })} /></label>
        <label className="field"><span>{t('fieldType')}</span>
          <select value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })}>
            {['text', 'number', 'date', 'select', 'boolean', 'email', 'phone', 'url'].map((v) => (
              <option key={v} value={v}>{t(`fieldtype_${v}`)}</option>
            ))}
          </select></label>
        <label className="check-row field">
          <input type="checkbox" checked={form.required}
            onChange={(e) => setForm({ ...form, required: e.target.checked })} />
          <span>{t('requiredField')}</span>
        </label>
        <div className="form-actions field-wide">
          <button type="submit" className="btn btn-soft"><Icon name="plus" size={15} /> {t('addCustomField')}</button>
        </div>
      </form>
    </div>
  );
}

// ---------------------------------------------------------------- integrations
export function Integrations({ ctx }) {
  const { t, user } = ctx;
  const ep = useEndpoint('/api/integrations');
  const [q, setQ] = useState('');
  const [category, setCategory] = useState('');
  const serverRows = asList(ep.data, 'integrations', 'items', 'catalog', 'apps');
  const source = serverRows.length
    ? serverRows.map((r) => ({ key: r.key, name: r.name || r.key, category: r.category || 'nova',
        description: r.description, statusNote: r.status_note }))
    : INTEGRATIONS;
  const categories = [...new Set(source.map((a) => a.category))];
  const catalog = source.filter((app) => (!category || app.category === category)
    && app.name.toLowerCase().includes(q.trim().toLowerCase()));
  const manager = isManager(user);
  const actOn = (app, verbs, key) => act(ctx, async () => {
    let lastError = null;
    for (const verb of verbs) {
      try { await api.post(`/api/integrations/${app.key}/${verb}`, {}); return; }
      catch (e) { lastError = e; if (e.kind !== 'not_found') throw e; }
    }
    throw lastError;
  }, key, ep.reload).catch(() => {});
  return (
    <>
      <PageHead t={t} page="integrations" />
      <p className="notice" role="note">{t('managerApprovalHint')}</p>
      {ep.notAvailable && <NotAvailable t={t} onRetry={ep.reload} />}
      <div className="toolbar">
        <label className="search-box">
          <Icon name="search" size={17} />
          <input value={q} onChange={(e) => setQ(e.target.value)}
            placeholder={t('searchPlaceholder')} aria-label={t('search')} />
        </label>
        <select value={category} onChange={(e) => setCategory(e.target.value)} aria-label={t('allCategories')}>
          <option value="">{t('allCategories')}</option>
          {categories.map((c) => (
            <option key={c} value={c}>{messages.en[`cat_${c}`] ? t(`cat_${c}`) : c}</option>
          ))}
        </select>
      </div>
      {ep.loading ? <StateView t={t} loading /> : catalog.length === 0
        ? <StateView t={t} empty emptyText={t('noResults')} />
        : (
          <div className="feature-grid">
            {catalog.map((app) => {
              const { status } = integrationStatus(serverRows, app.key);
              const unavailable = ep.notAvailable;
              return (
                <article key={app.key} className="feature-card integration-card">
                  <span className="feature-icon"><Icon name={app.category === 'nova' ? 'dashboard' : 'integrations'} size={20} /></span>
                  <h3>{app.name}</h3>
                  <p className="muted small">{messages.en[`cat_${app.category}`] ? t(`cat_${app.category}`) : app.category}</p>
                  {app.description && <p className="muted small">{app.description}</p>}
                  {unavailable
                    ? <span className="badge badge-warn">{t('notAvailableTitle')}</span>
                    : <Badge t={t} value={status} />}
                  <div className="row-actions integration-actions">
                    {!unavailable && status === 'not_connected' && (
                      <button type="button" className="btn btn-soft btn-sm"
                        onClick={() => actOn(app, ['request-enable'], 'integrationRequested')}>{t('requestEnable')}</button>
                    )}
                    {!unavailable && status === 'pending_approval' && manager && (
                      <button type="button" className="btn btn-primary btn-sm"
                        onClick={() => actOn(app, ['approve'], 'integrationEnabled')}>{t('approveEnable')}</button>
                    )}
                    {app.statusNote && !unavailable && (
                      <p className="muted small integration-note">{app.statusNote}</p>
                    )}
                    {!unavailable && ['connected', 'mock'].includes(status) && (
                      <button type="button" className="btn btn-danger btn-sm"
                        onClick={() => actOn(app, ['disable'], 'integrationDisabled')}>{t('disable')}</button>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )}
    </>
  );
}

// ---------------------------------------------------------------- developer
export function Developer({ ctx }) {
  const { t } = ctx;
  const [tab, setTab] = useState('keys');
  return (
    <>
      <PageHead t={t} page="developer" />
      <div className="tabs tabs-scroll" role="tablist">
        {[['keys', 'apiKeys'], ['webhooks', 'webhooks'], ['apps', 'connectedApps']].map(([id, k]) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id}
            className={tab === id ? 'active' : ''} onClick={() => setTab(id)}>{t(k)}</button>
        ))}
      </div>
      {tab === 'keys' && <ApiKeys ctx={ctx} />}
      {tab === 'webhooks' && <Webhooks ctx={ctx} />}
      {tab === 'apps' && <ConnectedApps ctx={ctx} />}
    </>
  );
}

function ApiKeys({ ctx }) {
  const { t, locale } = ctx;
  const ep = useEndpoint('/api/developer/api-keys');
  const [creating, setCreating] = useState(false);
  const [shownKey, setShownKey] = useState(null);
  const rows = asList(ep.data, 'keys', 'api_keys', 'items');
  return (
    <section className="card">
      <div className="card-head-row">
        <h2>{t('apiKeys')}</h2>
        <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
          <Icon name="plus" size={16} /> {t('newApiKey')}
        </button>
      </div>
      {shownKey && (
        <div className="notice" role="alert">
          <strong>{t('keyShownOnce')}</strong>
          <div className="snippet-box"><pre dir="ltr">{shownKey}</pre></div>
          <div className="row-actions">
            <button type="button" className="btn btn-soft btn-sm"
              onClick={async () => {
                try { await navigator.clipboard.writeText(shownKey); ctx.notify(t('copied')); }
                catch { ctx.notify(t('errorTitle'), 'error'); }
              }}><Icon name="copy" size={14} /> {t('copy')}</button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setShownKey(null)}>{t('close')}</button>
          </div>
        </div>
      )}
      {ep.loading ? <StateView t={t} loading />
        : ep.notAvailable ? <NotAvailable t={t} onRetry={ep.reload} />
          : rows.length === 0 ? <p className="muted">{t('noKeys')}</p>
            : (
              <div className="table-scroll"><table className="table">
                <thead><tr><th>{t('keyName')}</th><th>{t('keyPrefix')}</th><th>{t('scopes')}</th>
                  <th>{t('lastUsed')}</th><th>{t('status')}</th><th>{t('actions')}</th></tr></thead>
                <tbody>
                  {rows.map((k) => (
                    <tr key={k.id}>
                      <td><strong>{recordName(k)}</strong></td>
                      <td><code dir="ltr">{pick(k, 'prefix', 'key_prefix', 'masked_key') || '••••'}</code></td>
                      <td>{(Array.isArray(k.scopes) ? k.scopes : []).map((s) => (
                        <span key={s} className="badge badge-info signal-chip"><code dir="ltr">{s}</code></span>))}</td>
                      <td>{fmtDateTime(locale, pick(k, 'last_used_at', 'last_used'))}</td>
                      <td>{k.status ? <Badge t={t} value={k.status} /> : <Badge t={t} value="active" />}</td>
                      <td><button type="button" className="btn btn-danger btn-sm"
                        onClick={() => window.confirm(t('confirmDelete'))
                          && act(ctx, async () => {
                            try { await api.del(`/api/developer/api-keys/${k.id}`); }
                            catch (e) {
                              if (e.kind === 'not_found') await api.post(`/api/developer/api-keys/${k.id}/revoke`, {});
                              else throw e;
                            }
                          }, 'revokedMsg', ep.reload).catch(() => {})}>{t('revoke')}</button></td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            )}
      {creating && (
        <ApiKeyCreator ctx={ctx} onClose={() => setCreating(false)}
          onCreated={(key) => { setShownKey(key); ep.reload(); }} />
      )}
    </section>
  );
}

function ApiKeyCreator({ ctx, onClose, onCreated }) {
  const { t } = ctx;
  const [name, setName] = useState('');
  const [scopes, setScopes] = useState(['leads:read']);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const submit = async (e) => {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const data = await api.post('/api/developer/api-keys', { name, scopes });
      const key = pick(data || {}, 'key', 'api_key', 'secret', 'token');
      if (key) onCreated(String(key));
      ctx.notify(t('created'));
      onClose();
    } catch (err) { setError(errText(err, t)); } finally { setBusy(false); }
  };
  return (
    <Modal title={t('newApiKey')} onClose={onClose}>
      <form onSubmit={submit} className="form-grid">
        <label className="field field-wide"><span>{t('keyName')} *</span>
          <input required value={name} onChange={(e) => setName(e.target.value)} /></label>
        <fieldset className="field field-wide hosting-fieldset">
          <legend>{t('scopes')}</legend>
          {['leads:read', 'leads:write', 'contacts:read', 'contacts:write',
            'deals:read', 'deals:write', 'invoices:read', 'reports:read'].map((s) => (
            <label key={s} className="check-row">
              <input type="checkbox" checked={scopes.includes(s)}
                onChange={(e) => setScopes(e.target.checked
                  ? [...scopes, s] : scopes.filter((x) => x !== s))} />
              <span><code dir="ltr">{s}</code></span>
            </label>
          ))}
        </fieldset>
        {error && <p className="form-error field-wide" role="alert">{error}</p>}
        <div className="form-actions field-wide">
          <button type="button" className="btn btn-ghost" onClick={onClose}>{t('cancel')}</button>
          <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? t('loading') : t('create')}</button>
        </div>
      </form>
    </Modal>
  );
}

function Webhooks({ ctx }) {
  const { t } = ctx;
  const ep = useEndpoint('/api/developer/webhooks');
  const [editing, setEditing] = useState(null);
  const [shownSecret, setShownSecret] = useState(null);
  const rows = asList(ep.data, 'webhooks', 'items');
  const fields = [
    { name: 'name', label: t('name') },
    { name: 'url', label: t('webhookUrl'), required: true, wide: true },
    { name: 'events', label: t('webhookEvents'), wide: true },
  ];
  const save = (body) => {
    const payload = {
      ...body,
      events: typeof body.events === 'string'
        ? body.events.split(',').map((s) => s.trim()).filter(Boolean) : body.events,
    };
    return act(ctx, async () => {
      if (editing?.id) return api.patch(`/api/developer/webhooks/${editing.id}`, payload);
      const data = await api.post('/api/developer/webhooks', payload);
      if (data?.signing_secret) setShownSecret(data.signing_secret);
      return data;
    }, editing?.id ? 'saved' : 'created', ep.reload);
  };
  return (
    <section className="card">
      <div className="card-head-row">
        <h2>{t('webhooks')}</h2>
        <button type="button" className="btn btn-primary" onClick={() => setEditing({})}>
          <Icon name="plus" size={16} /> {t('newWebhook')}
        </button>
      </div>
      {shownSecret && (
        <div className="notice" role="alert">
          <strong>{t('signingSecret')} — {t('keyShownOnce')}</strong>
          <div className="snippet-box"><pre dir="ltr">{shownSecret}</pre></div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setShownSecret(null)}>{t('close')}</button>
        </div>
      )}
      {ep.loading ? <StateView t={t} loading />
        : ep.notAvailable ? <NotAvailable t={t} onRetry={ep.reload} />
          : rows.length === 0 ? <p className="muted">{t('noWebhooks')}</p>
            : (
              <ul className="mini-list">
                {rows.map((w) => (
                  <li key={w.id}>
                    <span><strong>{recordName(w)}</strong>{' '}
                      <code dir="ltr">{w.url}</code>{' '}
                      <span className="muted small">
                        {(Array.isArray(w.events) ? w.events : []).join(', ')}
                      </span>{' '}
                      {w.status ? <Badge t={t} value={w.status} />
                        : <Badge t={t} value={w.enabled === false ? 'disabled' : 'enabled'} />}</span>
                    <span className="row-actions">
                      <button type="button" className="btn btn-ghost btn-sm"
                        onClick={() => act(ctx, () => api.post(`/api/developer/webhooks/${w.id}/test`, {}), 'saved').catch(() => {})}>
                        {t('testWebhook')}</button>
                      <button type="button" className="btn btn-ghost btn-sm"
                        onClick={() => setEditing({ ...w, events: (w.events || []).join(', ') })}>{t('edit')}</button>
                      <button type="button" className="btn btn-danger btn-sm"
                        onClick={() => window.confirm(t('confirmDelete'))
                          && act(ctx, () => api.del(`/api/developer/webhooks/${w.id}`), 'deleted', ep.reload).catch(() => {})}>{t('delete')}</button>
                    </span>
                  </li>
                ))}
              </ul>
            )}
      {editing && (
        <FormModal t={t} title={editing.id ? t('edit') : t('newWebhook')} fields={fields}
          initial={editing} onClose={() => setEditing(null)} onSubmit={save} />
      )}
    </section>
  );
}

function ConnectedApps({ ctx }) {
  const { t } = ctx;
  const ep = useEndpoint('/api/developer/connected-apps');
  const [creating, setCreating] = useState(false);
  const [shownSecret, setShownSecret] = useState(null);
  const rows = asList(ep.data, 'apps', 'connected_apps', 'items');
  const decide = (app, verb, key) => act(ctx, async () => {
    const data = await api.post(`/api/developer/connected-apps/${app.id}/${verb}`,
      verb === 'approve' ? { scopes: app.scopes || app.requested_scopes || [] } : {});
    if (data?.access_token) setShownSecret({ labelKey: 'accessToken', value: data.access_token });
    return data;
  }, key, ep.reload).catch(() => {});
  return (
    <section className="card">
      <div className="card-head-row">
        <h2>{t('connectedApps')}</h2>
        <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
          <Icon name="plus" size={16} /> {t('newConnectedApp')}
        </button>
      </div>
      <p className="muted">{t('connectedAppsHint')}</p>
      {shownSecret && (
        <div className="notice" role="alert">
          <strong>{t(shownSecret.labelKey)} — {t('keyShownOnce')}</strong>
          <div className="snippet-box"><pre dir="ltr">{shownSecret.value}</pre></div>
          <div className="row-actions">
            <button type="button" className="btn btn-soft btn-sm"
              onClick={async () => {
                try { await navigator.clipboard.writeText(shownSecret.value); ctx.notify(t('copied')); }
                catch { ctx.notify(t('errorTitle'), 'error'); }
              }}><Icon name="copy" size={14} /> {t('copy')}</button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setShownSecret(null)}>{t('close')}</button>
          </div>
        </div>
      )}
      {ep.loading ? <StateView t={t} loading />
        : ep.notAvailable ? <NotAvailable t={t} onRetry={ep.reload} />
          : rows.length === 0 ? <p className="muted">{t('noConnectedApps')}</p>
            : (
              <ul className="mini-list">
                {rows.map((app) => {
                  const scopes = app.scopes || app.requested_scopes || [];
                  const pending = ['pending', 'pending_approval', 'requested'].includes(app.status);
                  return (
                    <li key={app.id}>
                      <span><strong>{recordName(app)}</strong>{' '}
                        {(Array.isArray(scopes) ? scopes : []).map((s) => (
                          <span key={s} className="badge badge-info signal-chip"><code dir="ltr">{s}</code></span>))}{' '}
                        {app.status && <Badge t={t} value={app.status} />}</span>
                      <span className="row-actions">
                        {pending && (
                          <button type="button" className="btn btn-primary btn-sm"
                            onClick={() => decide(app, 'approve', 'aiApproved')}>{t('approve')}</button>
                        )}
                        <button type="button" className="btn btn-danger btn-sm"
                          onClick={() => decide(app, 'revoke', 'revokedMsg')}>{t('revoke')}</button>
                      </span>
                    </li>
                  );
                })}
              </ul>
            )}
      {creating && (
        <ConnectedAppCreator ctx={ctx} onClose={() => setCreating(false)}
          onCreated={(secret) => {
            if (secret) setShownSecret({ labelKey: 'clientSecret', value: secret });
            ep.reload();
          }} />
      )}
    </section>
  );
}

function ConnectedAppCreator({ ctx, onClose, onCreated }) {
  const { t } = ctx;
  const [name, setName] = useState('');
  const [scopes, setScopes] = useState(['leads:read']);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const submit = async (e) => {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const data = await api.post('/api/developer/connected-apps', { name, scopes });
      onCreated(data?.client_secret || null);
      ctx.notify(t('created'));
      onClose();
    } catch (err) { setError(errText(err, t)); } finally { setBusy(false); }
  };
  return (
    <Modal title={t('newConnectedApp')} onClose={onClose}>
      <form onSubmit={submit} className="form-grid">
        <label className="field field-wide"><span>{t('appName')} *</span>
          <input required value={name} onChange={(e) => setName(e.target.value)} /></label>
        <fieldset className="field field-wide hosting-fieldset">
          <legend>{t('scopes')}</legend>
          {['leads:read', 'leads:write', 'contacts:read', 'contacts:write',
            'deals:read', 'deals:write', 'invoices:read', 'reports:read'].map((scope) => (
            <label key={scope} className="check-row">
              <input type="checkbox" checked={scopes.includes(scope)}
                onChange={(e) => setScopes(e.target.checked
                  ? [...scopes, scope] : scopes.filter((x) => x !== scope))} />
              <span><code dir="ltr">{scope}</code></span>
            </label>
          ))}
        </fieldset>
        {error && <p className="form-error field-wide" role="alert">{error}</p>}
        <div className="form-actions field-wide">
          <button type="button" className="btn btn-ghost" onClick={onClose}>{t('cancel')}</button>
          <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? t('loading') : t('create')}</button>
        </div>
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------- billing
export function Billing({ ctx }) {
  const { t, locale, currency } = ctx;
  const plansEp = useEndpoint('/api/billing/plans');
  const subEp = useEndpoint('/api/billing/subscription');
  const usageEp = useEndpoint('/api/billing/usage');
  const credits = useCredits();
  const [notice, setNotice] = useState(null);
  const plans = asList(plansEp.data, 'plans', 'items');
  const packs = asList(plansEp.data, 'credit_packs');
  const sub = subEp.data || {};
  const usage = usageEp.data?.usage || {};
  const meters = [
    ['seats', usage.seats, usage.seats_included],
    ['leads', usage.leads, usage.leads_included],
    ['contacts', usage.contacts, null],
    ['accounts', usage.accounts, null],
    ['deals', usage.deals, null],
    ['invoices', usage.invoices, null],
    ['ai_credits_balance', usage.ai_credits_balance, usage.ai_credits_monthly_included],
    ['ai_credits_used', usage.ai_credits_used, null],
  ].filter(([, used]) => used !== undefined && used !== null);
  const checkout = async (body) => {
    setNotice(null);
    try {
      const result = await api.post('/api/billing/checkout', body);
      const url = pick(result || {}, 'checkout_url', 'url');
      if (url) window.open(url, '_blank', 'noopener');
      else setNotice(result?.message || t('checkoutNotConfigured'));
    } catch (e) {
      if (['not_found', 'validation', 'server'].includes(e.kind)) setNotice(t('checkoutNotConfigured'));
      else ctx.notify(errText(e, t), 'error');
    }
  };
  const loading = plansEp.loading || subEp.loading || usageEp.loading;
  const notAvailable = plansEp.notAvailable && subEp.notAvailable;
  return (
    <>
      <PageHead t={t} page="billing">
        <CreditsPill ctx={ctx} credits={credits} />
      </PageHead>
      <p className="muted small">{t('billingHint')}</p>
      {notice && <p className="notice" role="alert">{notice}</p>}
      {loading ? <StateView t={t} loading /> : (
        <>
          {notAvailable && <NotAvailable t={t} onRetry={() => { plansEp.reload(); subEp.reload(); }} />}
          <div className="kpi-grid">
            <KpiCard icon="billing" label={t('currentPlan')}
              value={sub.plan_detail?.name || sub.plan || '—'}
              hint={sub.trial_ends_at ? `${t('trialEnds')}: ${fmtDate(locale, sub.trial_ends_at)}` : undefined} />
            <KpiCard icon="ai" label={t('aiBalance')}
              value={credits.balance === null ? '—' : fmtNumber(locale, credits.balance, 0)} />
          </div>
          {meters.length > 0 && (
            <section className="card">
              <h2>{t('usage')}</h2>
              <div className="usage-grid">
                {meters.map(([key, used, limit]) => (
                  <div key={key} className="usage-meter">
                    <span>{messages.en[`usage_${key}`] ? t(`usage_${key}`) : key}</span>
                    <ProgressBar percent={limit ? (Number(used) / Number(limit)) * 100 : null} label={key} />
                    <small className="muted">
                      {fmtNumber(locale, used ?? 0, 0)}{limit ? ` / ${fmtNumber(locale, limit, 0)}` : ''}
                    </small>
                  </div>
                ))}
              </div>
            </section>
          )}
          <section className="card">
            <h2>{t('plans')}</h2>
            {plans.length === 0 ? <p className="muted">{t('noPlans')}</p> : (
              <div className="feature-grid">
                {plans.map((plan, i) => (
                  <article key={plan.key ?? plan.id ?? i} className="feature-card">
                    <h3>{messages.en[`plan_${plan.key}`] ? t(`plan_${plan.key}`) : plan.name}</h3>
                    <p><strong>{fmtMoney(locale, pick(plan, 'price_monthly', 'price', 'amount'),
                      plan.currency || currency)}</strong> <span className="muted">{t('perMonth')}</span></p>
                    <ul className="mini-list">
                      <li><span>{plan.seats_included === null || plan.seats_included === undefined
                        ? t('unlimited') : fmtNumber(locale, plan.seats_included, 0)} {t('seatsIncluded')}</span></li>
                      <li><span>{plan.leads_included === null || plan.leads_included === undefined
                        ? t('unlimited') : fmtNumber(locale, plan.leads_included, 0)} {t('leadsIncluded')}</span></li>
                      {plan.ai_credits_monthly !== undefined && (
                        <li><span>{fmtNumber(locale, plan.ai_credits_monthly, 0)} {t('aiCreditsMonthly')}</span></li>
                      )}
                    </ul>
                    <button type="button" className="btn btn-primary btn-sm"
                      onClick={() => checkout({ plan: plan.key || plan.id })}>
                      {t('checkout')}</button>
                  </article>
                ))}
              </div>
            )}
          </section>
          <section className="card">
            <h2>{t('topUpPacks')}</h2>
            {packs.length === 0 ? <p className="muted">{t('noPlans')}</p> : (
              <div className="feature-grid">
                {packs.map((pack, i) => (
                  <article key={pack.key ?? pack.id ?? i} className="feature-card">
                    <h3>{pack.name || `${fmtNumber(locale, pack.credits ?? 0, 0)} ${t('creditsPack')}`}</h3>
                    <p><strong>{fmtMoney(locale, pack.price, pack.currency || currency)}</strong></p>
                    <button type="button" className="btn btn-soft btn-sm"
                      onClick={() => checkout({ credit_pack: pack.key || pack.id })}>
                      {t('topUp')}</button>
                  </article>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </>
  );
}

// ---------------------------------------------------------------- setup / sample
const SETUP_STEPS = [
  ['company', 'settings'], ['team', 'settings'], ['lead', 'leads'], ['deal', 'deals'],
  ['stages', 'settings'], ['integrations', 'integrations'], ['ai', 'ai'], ['billing', 'billing'],
];
export function SetupGuide({ ctx }) {
  const { t, locale, go } = ctx;
  const ep = useEndpoint('/api/setup/checklist');
  const [derived, setDerived] = useState(null);
  useEffect(() => {
    if (!ep.notAvailable || derived) return;
    let live = true;
    Promise.allSettled([resourceList('leads'), resourceList('deals'), api.get('/api/team')])
      .then(([leads, deals, team]) => {
        if (!live) return;
        const count = (r) => (r.status === 'fulfilled' ? asList(r.value, 'items', 'members').length : 0);
        setDerived({
          lead: count(leads) > 0, deal: count(deals) > 0, team: count(team) > 1,
        });
      });
    return () => { live = false; };
  }, [ep.notAvailable, derived]);
  const serverSteps = asList(ep.data, 'steps', 'checklist', 'items');
  const doneOf = (key) => {
    const row = serverSteps.find((s) => (s.key || s.id) === key);
    if (row) return !!(row.done ?? row.completed);
    return !!derived?.[key];
  };
  const doneCount = SETUP_STEPS.filter(([k]) => doneOf(k)).length;
  return (
    <section className="card">
      <div className="card-head-row">
        <div>
          <span className="eyebrow eyebrow-dark">{t('setupGuide')}</span>
          <h2>{doneCount === SETUP_STEPS.length ? t('setupDone') : t('setupSub')}</h2>
        </div>
        <span className="badge badge-info">
          {fmtNumber(locale, doneCount, 0)} / {fmtNumber(locale, SETUP_STEPS.length, 0)}
        </span>
      </div>
      <ProgressBar percent={(doneCount / SETUP_STEPS.length) * 100} label={t('setupGuide')} />
      <ol className="setup-list">
        {SETUP_STEPS.map(([key, page]) => (
          <li key={key} className={doneOf(key) ? 'done' : ''}>
            <span className="setup-check"><Icon name={doneOf(key) ? 'check' : 'arrow'} size={15} /></span>
            <button type="button" className="link" onClick={() => go(page)}>{t(`setup_${key}`)}</button>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function SampleBanner({ ctx, onCleared }) {
  const { t } = ctx;
  const [busy, setBusy] = useState(false);
  const clear = async () => {
    setBusy(true);
    try {
      await api.post('/api/sample-data/clear', {});
      ctx.notify(t('sampleCleared'));
      if (onCleared) onCleared();
    } catch (e) {
      ctx.notify(e.kind === 'not_found' ? t('sampleClearUnavailable') : errText(e, t), 'error');
    } finally { setBusy(false); }
  };
  return (
    <div className="notice sample-banner" role="note">
      <span><strong>{t('sampleData')}:</strong> {t('sampleDataBanner')}</span>
      <button type="button" className="btn btn-soft btn-sm" disabled={busy} onClick={clear}>
        {busy ? t('loading') : t('clearSampleData')}
      </button>
    </div>
  );
}

// ---------------------------------------------------------------- workspace settings
export function WorkspaceSettings({ ctx }) {
  const { t, locale, mode, setBusinessMode, currency } = ctx;
  const [selectedMode, setSelectedMode] = useState(mode);
  const [selectedCurrency, setSelectedCurrency] = useState(currency);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setSelectedMode(mode); }, [mode]);
  useEffect(() => { setSelectedCurrency(currency); }, [currency]);
  const save = async (e) => {
    e.preventDefault(); setBusy(true);
    try {
      await api.patch('/api/settings', {
        business_mode: selectedMode, default_currency: selectedCurrency, currency: selectedCurrency,
      });
      setBusinessMode(selectedMode);
      ctx.notify(t('saved'));
    } catch (err) {
      if (err.kind === 'not_found') {
        // Server does not persist it yet: keep the choice locally and say so.
        setBusinessMode(selectedMode, { localOnly: true });
        ctx.notify(t('notAvailableSub'), 'error');
      } else ctx.notify(errText(err, t), 'error');
    } finally { setBusy(false); }
  };
  return (
    <section className="card">
      <h2>{t('workspaceMode')}</h2>
      <p className="muted">{t('workspaceModeHint')}</p>
      <form onSubmit={save} className="form-grid">
        <fieldset className="field field-wide hosting-fieldset">
          <legend>{t('chooseMode')}</legend>
          <div className="mode-cards">
            {[['b2b', 'modeB2b', 'modeB2bHint', 'accounts'], ['b2c', 'modeB2c', 'modeB2cHint', 'contacts']]
              .map(([value, lk, hk, icon]) => (
                <label key={value} className={`mode-card${selectedMode === value ? ' selected' : ''}`}>
                  <input type="radio" name="business_mode" value={value}
                    checked={selectedMode === value} onChange={() => setSelectedMode(value)} />
                  <span className="feature-icon"><Icon name={icon} size={20} /></span>
                  <strong>{t(lk)}</strong>
                  <small>{t(hk)}</small>
                </label>
              ))}
          </div>
        </fieldset>
        <label className="field"><span>{t('defaultCurrency')}</span>
          <select value={selectedCurrency} onChange={(e) => setSelectedCurrency(e.target.value)}>
            {currencyOptions(locale, selectedCurrency).map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
          <small className="muted">{t('currencyHint')}</small>
        </label>
        <div className="form-actions field-wide">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? t('loading') : t('save')}
          </button>
        </div>
      </form>
    </section>
  );
}
