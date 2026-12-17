// Pure logic for the CRM enhancement surfaces: navigation groups, workspace
// mode labels, currency grouping, forecast math, lead-score bands, CSV import
// parsing/mapping, target progress, lead-form embed snippets and the
// integration catalog. No network, no fake data: every function derives its
// result only from records the caller actually loaded.
import { pick, recordAmount } from './utils.js';

// ---------------------------------------------------------------- navigation
// Every section is discoverable in the sidebar (grouped, scrollable); nothing
// hides behind an avatar/menu. Core eight areas stay, enhancements are added.
export const NAV_GROUPS = [
  { key: 'overview', items: ['dashboard', 'reports', 'targets'] },
  { key: 'sales', items: ['leads', 'contacts', 'accounts', 'deals', 'quotations'] },
  { key: 'finance', items: ['invoices', 'payments', 'billing'] },
  { key: 'intelligence', items: ['ai', 'scoring', 'automations'] },
  { key: 'growth', items: ['leadforms', 'integrations'] },
  { key: 'admin', items: ['developer', 'settings'] },
];
export const ALL_NAV = NAV_GROUPS.flatMap((g) => g.items);
export const CORE_NAV = ['dashboard', 'leads', 'deals', 'quotations',
  'invoices', 'payments', 'reports', 'settings'];
export function navGroupOf(page) {
  return NAV_GROUPS.find((g) => g.items.includes(page))?.key || 'overview';
}

// ---------------------------------------------------------------- workspace mode
export const BUSINESS_MODES = ['b2b', 'b2c'];
export function normalizeMode(value) {
  const v = String(value || '').toLowerCase();
  return v === 'b2c' ? 'b2c' : 'b2b';
}
// i18n keys for entity labels per mode (company/account vs individual/customer).
export function entityLabelKeys(mode) {
  return normalizeMode(mode) === 'b2c'
    ? { account: 'entityIndividual', accounts: 'entityIndividuals', customer: 'entityCustomer', customers: 'entityCustomers' }
    : { account: 'entityCompany', accounts: 'entityCompanies', customer: 'entityAccount', customers: 'entityAccounts' };
}

// ---------------------------------------------------------------- currencies
// Group money rows by their own currency. Amounts in different currencies are
// never summed together anywhere in the UI.
export function groupByCurrency(rows, amountOf = recordAmount, fallbackCurrency = 'USD') {
  const groups = new Map();
  for (const row of rows || []) {
    const currency = String(pick(row, 'currency') || fallbackCurrency || 'USD').toUpperCase();
    const g = groups.get(currency) || { currency, total: 0, count: 0 };
    g.total += Number(amountOf(row)) || 0;
    g.count += 1;
    groups.set(currency, g);
  }
  return [...groups.values()].sort((a, b) => Math.abs(b.total) - Math.abs(a.total));
}

// ---------------------------------------------------------------- forecast
const OPEN_DEAL = (d) => !['won', 'lost'].includes(String(d.status || 'open').toLowerCase());
export function dealProbability(deal) {
  const p = Number(pick(deal, 'probability', 'win_probability'));
  if (!Number.isFinite(p)) return null;
  return p > 1 ? Math.min(100, p) / 100 : Math.max(0, p);
}
export function daysSince(value, now = new Date()) {
  if (!value) return null;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return null;
  return Math.floor((now - d) / 86400000);
}
// Weighted pipeline + projected close + at-risk/stale, grouped by currency.
// Stale = open, no update in `staleDays`; at-risk = stale OR expected close
// already passed while still open OR probability < 30% with close <= 14 days.
export function forecastDeals(deals, { now = new Date(), staleDays = 21, fallbackCurrency = 'USD' } = {}) {
  const open = (deals || []).filter(OPEN_DEAL);
  const byCurrency = new Map();
  const atRisk = [];
  const stale = [];
  for (const deal of open) {
    const currency = String(pick(deal, 'currency') || fallbackCurrency).toUpperCase();
    const amount = recordAmount(deal);
    const prob = dealProbability(deal);
    const g = byCurrency.get(currency) || {
      currency, openValue: 0, weightedValue: 0, projectedValue: 0, count: 0, missingProbability: 0,
    };
    g.openValue += amount;
    g.count += 1;
    if (prob === null) g.missingProbability += 1;
    else {
      g.weightedValue += amount * prob;
      if (prob >= 0.7) g.projectedValue += amount;
    }
    byCurrency.set(currency, g);
    const idle = daysSince(pick(deal, 'updated_at', 'last_activity_at', 'created_at'), now);
    const closeIn = deal.expected_close_date
      ? Math.ceil((new Date(deal.expected_close_date) - now) / 86400000) : null;
    const isStale = idle !== null && idle >= staleDays;
    if (isStale) stale.push({ deal, idleDays: idle });
    if (isStale || (closeIn !== null && closeIn < 0)
      || (prob !== null && prob < 0.3 && closeIn !== null && closeIn <= 14)) {
      atRisk.push({ deal, idleDays: idle, closeInDays: closeIn, probability: prob });
    }
  }
  const round = (n) => Math.round(n * 100) / 100;
  return {
    groups: [...byCurrency.values()]
      .map((g) => ({ ...g, openValue: round(g.openValue), weightedValue: round(g.weightedValue), projectedValue: round(g.projectedValue) }))
      .sort((a, b) => b.weightedValue - a.weightedValue),
    atRisk: atRisk.sort((a, b) => recordAmount(b.deal) - recordAmount(a.deal)),
    stale: stale.sort((a, b) => b.idleDays - a.idleDays),
    openCount: open.length,
  };
}

// ---------------------------------------------------------------- lead scoring
export function scoreBand(score) {
  if (score === null || score === undefined || score === '') return null;
  const s = Number(score);
  if (!Number.isFinite(s)) return null;
  if (s >= 70) return 'hot';
  if (s >= 40) return 'warm';
  return 'cold';
}
export function leadScore(lead) {
  const s = Number(pick(lead || {}, 'score', 'lead_score', 'ai_score'));
  return Number.isFinite(s) ? Math.max(0, Math.min(100, Math.round(s))) : null;
}
export function scoringDistribution(rows) {
  const dist = { hot: 0, warm: 0, cold: 0, unscored: 0 };
  for (const row of rows || []) {
    const rawBand = row.score_band || row.band;
    const band = rawBand && dist[rawBand] !== undefined ? rawBand : scoreBand(leadScore(row));
    if (band) dist[band] += 1; else dist.unscored += 1;
  }
  return dist;
}
export function rankScored(rows) {
  return [...(rows || [])]
    .map((row) => ({ row, score: leadScore(row), band: row.score_band || row.band || scoreBand(leadScore(row)) }))
    .sort((a, b) => (b.score ?? -1) - (a.score ?? -1));
}

// ---------------------------------------------------------------- CSV import
// Minimal RFC-4180-ish parser: quoted fields, embedded commas/newlines, CRLF.
export function parseCsv(text) {
  const rows = [];
  let row = [];
  let field = '';
  let quoted = false;
  const src = String(text || '').replace(/^﻿/, '');
  for (let i = 0; i < src.length; i += 1) {
    const ch = src[i];
    if (quoted) {
      if (ch === '"') {
        if (src[i + 1] === '"') { field += '"'; i += 1; } else quoted = false;
      } else field += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === ',') { row.push(field); field = ''; }
    else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && src[i + 1] === '\n') i += 1;
      row.push(field); field = '';
      if (row.some((c) => c.trim() !== '')) rows.push(row);
      row = [];
    } else field += ch;
  }
  row.push(field);
  if (row.some((c) => c.trim() !== '')) rows.push(row);
  if (!rows.length) return { headers: [], rows: [] };
  const headers = rows[0].map((h) => h.trim());
  return {
    headers,
    rows: rows.slice(1).map((cells) => Object.fromEntries(
      headers.map((h, i) => [h, (cells[i] ?? '').trim()]),
    )),
  };
}

export const IMPORT_ENTITIES = {
  leads: ['name', 'company_name', 'email', 'phone', 'source', 'status', 'amount', 'currency', 'notes'],
  contacts: ['name', 'company_name', 'email', 'phone', 'title', 'notes'],
  accounts: ['name', 'industry', 'website', 'email', 'phone', 'city', 'country', 'status', 'notes'],
  customers: ['name', 'email', 'phone', 'address', 'status', 'notes'],
  deals: ['title', 'customer_name', 'amount', 'currency', 'probability', 'expected_close_date', 'status', 'notes'],
};
export const IMPORT_REQUIRED = { leads: ['name'], contacts: ['name'], accounts: ['name'], customers: ['name'], deals: ['title'] };

const HEADER_ALIASES = {
  name: ['name', 'full_name', 'lead_name', 'contact', 'customer', 'الاسم'],
  title: ['title', 'deal', 'deal_title', 'العنوان'],
  company_name: ['company', 'company_name', 'organisation', 'organization', 'account', 'الشركة'],
  email: ['email', 'e-mail', 'mail', 'البريد'],
  phone: ['phone', 'mobile', 'telephone', 'الهاتف'],
  expected_value: ['expected_value', 'value', 'amount', 'القيمة'],
  amount: ['amount', 'value', 'المبلغ'],
  customer_name: ['customer', 'customer_name', 'client', 'العميل'],
};
export function autoMapColumns(headers, entity) {
  const fields = IMPORT_ENTITIES[entity] || [];
  const mapping = {};
  for (const field of fields) {
    const aliases = HEADER_ALIASES[field] || [field];
    const hit = (headers || []).find((h) => {
      const norm = h.trim().toLowerCase().replace(/[\s-]+/g, '_');
      return norm === field || aliases.includes(norm) || aliases.includes(h.trim());
    });
    if (hit) mapping[field] = hit;
  }
  return mapping;
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
// Returns {records, errors:[{row, field, code}]} — code: required|email|number.
export function mapImportRows(rows, mapping, entity) {
  const required = IMPORT_REQUIRED[entity] || [];
  const numeric = new Set(['expected_value', 'amount', 'probability']);
  const records = [];
  const errors = [];
  (rows || []).forEach((raw, idx) => {
    const record = {};
    for (const [field, header] of Object.entries(mapping || {})) {
      if (!header) continue;
      const value = String(raw[header] ?? '').trim();
      if (value === '') continue;
      if (numeric.has(field)) {
        const n = Number(value.replace(/[,\s]/g, ''));
        if (!Number.isFinite(n)) { errors.push({ row: idx + 2, field, code: 'number' }); continue; }
        record[field] = n;
      } else record[field] = value;
    }
    for (const field of required) {
      if (!record[field]) errors.push({ row: idx + 2, field, code: 'required' });
    }
    if (record.email && !EMAIL_RE.test(record.email)) {
      errors.push({ row: idx + 2, field: 'email', code: 'email' });
    }
    records.push(record);
  });
  return { records, errors };
}

export function toCsv(rows, columns) {
  const esc = (v) => {
    const s = v === undefined || v === null ? '' : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns.join(','), ...(rows || []).map((r) => columns.map((c) => esc(r[c])).join(','))].join('\n');
}

// ---------------------------------------------------------------- targets
export function targetProgress(target) {
  const goal = Number(pick(target || {}, 'target_amount', 'target_value', 'goal', 'target', 'amount')) || 0;
  const current = Number(pick(target || {}, 'actual_amount', 'current_value', 'achieved', 'current'));
  const serverPct = Number(pick(target || {}, 'progress_percent'));
  if (!goal) return { percent: null, current: Number.isFinite(current) ? current : null, goal: 0 };
  return {
    percent: Number.isFinite(serverPct) ? serverPct
      : Number.isFinite(current) ? Math.round((current / goal) * 1000) / 10 : null,
    current: Number.isFinite(current) ? current : null,
    goal,
  };
}

// ---------------------------------------------------------------- lead forms
export function embedSnippet(form, apiBase) {
  if (form?.embed_snippet) return form.embed_snippet;
  const slug = pick(form || {}, 'slug', 'public_key', 'id') ?? '';
  const base = String(apiBase || '').replace(/\/$/, '');
  return `<form method="post" action="${base}/api/public/forms/${slug}/submit">\n  <!-- inputs named: name, email, phone, company_name, message -->\n  <button type="submit">Submit</button>\n</form>`;
}

// ---------------------------------------------------------------- automations
export const AUTOMATION_TRIGGERS = ['lead_created', 'deal_created', 'stage_changed',
  'payment_confirmed', 'followup_due', 'stale_check'];
export const AUTOMATION_CONDITION_FIELDS = ['status', 'source', 'amount', 'expected_value', 'stage', 'score', 'currency'];
export const AUTOMATION_OPERATORS = ['eq', 'neq', 'contains', 'gt', 'gte', 'lt', 'lte', 'in', 'exists'];
export const AUTOMATION_ACTIONS = ['notify', 'assign', 'move_stage', 'add_note',
  'add_tag', 'create_task', 'webhook'];

// ---------------------------------------------------------------- integrations
// Catalog of connectable apps. Status always comes from the server; a missing
// server entry is shown as not-connected/not-available, never as live.
export const INTEGRATION_CATEGORIES = ['nova', 'identity', 'email', 'data', 'calendar',
  'payments', 'messaging', 'marketing', 'ads', 'meetings', 'automation', 'accounting'];
export const INTEGRATIONS = [
  ['nova_erp', 'NOVA ERP', 'nova'], ['nova_identity', 'NOVA Identity', 'nova'],
  ['nova_ecommerce', 'NOVA E-Commerce', 'nova'], ['nova_einvoicing', 'NOVA E-Invoicing', 'nova'],
  ['nova_construction', 'NOVA Construction', 'nova'], ['nova_people', 'NOVA People', 'nova'],
  ['nova_logistics', 'NOVA Logistics', 'nova'], ['nova_procurement', 'NOVA Procurement', 'nova'],
  ['gmail', 'Gmail', 'email'], ['outlook', 'Outlook', 'email'],
  ['dz_pass', 'DZ PASS', 'identity'],
  ['google_sheets', 'Google Sheets', 'data'], ['google_calendar', 'Google Calendar', 'calendar'],
  ['outlook_calendar', 'Outlook Calendar', 'calendar'],
  ['stripe', 'Stripe', 'payments'],
  ['whatsapp', 'WhatsApp Business', 'messaging'], ['meta_lead_ads', 'Meta Lead Ads', 'ads'],
  ['twilio', 'Twilio', 'messaging'], ['slack', 'Slack', 'messaging'],
  ['microsoft_teams', 'Microsoft Teams', 'messaging'],
  ['mailchimp', 'Mailchimp', 'marketing'],
  ['zoom', 'Zoom', 'meetings'], ['google_meet', 'Google Meet', 'meetings'],
  ['zapier', 'Zapier', 'automation'], ['make', 'Make', 'automation'],
  ['hubspot_import', 'HubSpot Import', 'data'], ['salesforce_import', 'Salesforce Import', 'data'],
  ['quickbooks', 'QuickBooks', 'accounting'], ['xero', 'Xero', 'accounting'],
].map(([key, name, category]) => ({ key, name, category }));

export function integrationStatus(serverRows, key) {
  const row = (serverRows || []).find((r) => [r.key, r.provider, r.slug, r.name]
    .some((v) => String(v || '').toLowerCase() === key));
  if (!row) return { status: 'not_connected', row: null };
  const raw = String(pick(row, 'status', 'state') || (row.enabled ? 'connected' : 'not_connected')).toLowerCase();
  const status = ['connected', 'live', 'active', 'enabled'].includes(raw) ? 'connected'
    : ['pending', 'pending_approval', 'requested', 'awaiting_approval'].includes(raw) ? 'pending_approval'
      : ['mock', 'sandbox', 'demo', 'configured_mock'].includes(raw) ? 'mock'
        : ['error', 'failed', 'rejected'].includes(raw) ? 'error' : 'not_connected';
  return { status, row };
}

// ---------------------------------------------------------------- AI credits
export function creditBalance(data) {
  const v = Number(pick(data || {}, 'balance', 'credits', 'credits_balance', 'available'));
  return Number.isFinite(v) ? v : null;
}
export function creditCost(data, action) {
  const costs = data?.costs || data?.pricing || {};
  const v = Number(costs[action] ?? pick(data || {}, `${action}_cost`, 'cost'));
  return Number.isFinite(v) ? v : null;
}
