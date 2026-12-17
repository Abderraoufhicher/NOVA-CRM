import { LOCALE_TAGS } from './i18n.js';

export function round2(n) {
  const x = Number(n) || 0;
  return Math.sign(x) * Math.round(Math.abs(x) * 100 + 1e-9) / 100;
}

// --- Money / quotation math (minor-unit safe via round2 at each step) ------
export function lineTotal(item = {}) {
  const qty = Number(item.quantity ?? item.qty) || 0;
  const price = Number(item.unit_price ?? item.price) || 0;
  const lineDiscount = Number(item.discount) || 0;
  return round2(Math.max(0, qty * price - lineDiscount));
}

// discount: absolute amount; taxRate: percent (e.g. 15 = 15%).
export function quotationTotals(items = [], { discount = 0, taxRate = 0 } = {}) {
  const subtotal = round2(items.reduce((s, it) => s + lineTotal(it), 0));
  const disc = round2(Math.min(Math.max(Number(discount) || 0, 0), subtotal));
  const taxable = round2(subtotal - disc);
  const tax = round2(taxable * (Number(taxRate) || 0) / 100);
  return { subtotal, discount: disc, taxable, tax, total: round2(taxable + tax), count: items.length };
}

export function invoiceBalance(invoice = {}) {
  if (invoice.balance !== undefined && invoice.balance !== null) return round2(invoice.balance);
  if (invoice.balance_due !== undefined && invoice.balance_due !== null) return round2(invoice.balance_due);
  const total = Number(invoice.total ?? invoice.amount ?? invoice.grand_total) || 0;
  const paid = Number(invoice.paid_amount ?? invoice.amount_paid ?? invoice.paid) || 0;
  return round2(Math.max(0, total - paid));
}

export function isOverdue(invoice = {}, today = new Date()) {
  if (invoice.status === 'overdue') return true;
  if (['paid', 'cancelled'].includes(invoice.status)) return false;
  const due = invoice.due_date ? new Date(invoice.due_date) : null;
  return !!due && !Number.isNaN(due.getTime()) && due < startOfDay(today) && invoiceBalance(invoice) > 0;
}

export function daysOverdue(invoice = {}, today = new Date()) {
  const due = invoice.due_date ? new Date(invoice.due_date) : null;
  if (!due || Number.isNaN(due.getTime())) return 0;
  return Math.max(0, Math.floor((startOfDay(today) - startOfDay(due)) / 86400000));
}

function startOfDay(d) { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; }

// --- Formatting (Intl, locale aware) ---------------------------------------
export function fmtMoney(locale, amount, currency = 'USD') {
  const n = Number(amount) || 0;
  try {
    return new Intl.NumberFormat(LOCALE_TAGS[locale] || 'en-US', {
      style: 'currency', currency: currency || 'USD', maximumFractionDigits: 2,
    }).format(n);
  } catch {
    return `${n.toFixed(2)} ${currency || ''}`.trim();
  }
}

export function fmtNumber(locale, amount, digits = 2) {
  return new Intl.NumberFormat(LOCALE_TAGS[locale] || 'en-US', { maximumFractionDigits: digits })
    .format(Number(amount) || 0);
}

export function fmtPercent(locale, value) {
  const n = Number(value) || 0;
  return new Intl.NumberFormat(LOCALE_TAGS[locale] || 'en-US', {
    style: 'percent', maximumFractionDigits: 1,
  }).format(Math.abs(n) > 1 ? n / 100 : n);
}

export function fmtDate(locale, value) {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  return new Intl.DateTimeFormat(LOCALE_TAGS[locale] || 'en-US', { dateStyle: 'medium' }).format(d);
}

export function fmtDateTime(locale, value) {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  return new Intl.DateTimeFormat(LOCALE_TAGS[locale] || 'en-US', {
    dateStyle: 'medium', timeStyle: 'short',
  }).format(d);
}

// --- Payload normalization ---------------------------------------------------
// List payloads: bare array or {items,total} / {results|data|...:[...]}.
export function asArray(data) {
  if (Array.isArray(data)) return data;
  if (!data || typeof data !== 'object') return [];
  for (const k of ['items', 'results', 'data', 'rows', 'records', 'entries', 'list']) {
    if (Array.isArray(data[k])) return data[k];
  }
  const arrays = Object.values(data).filter(Array.isArray);
  return arrays.length === 1 ? arrays[0] : [];
}

export function listTotal(data, items) {
  if (data && typeof data === 'object' && !Array.isArray(data)) {
    const t = data.total ?? data.count ?? data.total_count;
    if (Number.isFinite(Number(t))) return Number(t);
  }
  return items.length;
}

// First present field among aliases (backend field-name tolerance).
export function pick(obj, ...keys) {
  if (!obj || typeof obj !== 'object') return undefined;
  for (const k of keys) if (obj[k] !== undefined && obj[k] !== null && obj[k] !== '') return obj[k];
  return undefined;
}

export function recordName(r = {}) {
  return pick(r, 'name', 'title', 'full_name', 'company_name', 'customer_name', 'number',
    'invoice_number', 'quotation_number', 'reference') ?? `#${r.id ?? '—'}`;
}

export function recordAmount(r = {}) {
  return Number(pick(r, 'amount', 'value', 'total', 'grand_total', 'expected_value', 'balance')) || 0;
}

export function initials(name) {
  const parts = String(name || '?').trim().split(/\s+/).filter(Boolean);
  return parts.slice(0, 2).map((p) => p[0]?.toUpperCase()).join('') || '?';
}

// --- Client-side search / filter / sort / paginate ---------------------------
export function filterRecords(rows, { q = '', status = '', fields } = {}) {
  const needle = q.trim().toLowerCase();
  return rows.filter((r) => {
    if (status && r.status !== status) return false;
    if (!needle) return true;
    const hay = fields
      ? fields.map((f) => r[f]).join(' ')
      : Object.values(r).filter((v) => ['string', 'number'].includes(typeof v)).join(' ');
    return hay.toLowerCase().includes(needle);
  });
}

export function sortRecords(rows, sort = 'newest') {
  const out = [...rows];
  const date = (r) => new Date(r.created_at || r.date || 0).getTime() || 0;
  switch (sort) {
    case 'oldest': out.sort((a, b) => date(a) - date(b)); break;
    case 'amount_desc': out.sort((a, b) => recordAmount(b) - recordAmount(a)); break;
    case 'amount_asc': out.sort((a, b) => recordAmount(a) - recordAmount(b)); break;
    case 'name': out.sort((a, b) => String(recordName(a)).localeCompare(String(recordName(b)))); break;
    default: out.sort((a, b) => date(b) - date(a));
  }
  return out;
}

export function paginate(rows, page = 1, perPage = 10) {
  const pages = Math.max(1, Math.ceil(rows.length / perPage));
  const safe = Math.min(Math.max(1, page), pages);
  return { page: safe, pages, total: rows.length, items: rows.slice((safe - 1) * perPage, safe * perPage) };
}

// --- Permissions --------------------------------------------------------------
export const ACCOUNTING_ROLES = ['company_manager', 'accountant'];
export const ADMIN_ROLES = ['company_manager'];

export function userRole(user) {
  return String(pick(user || {}, 'role', 'user_role') || '').toLowerCase();
}
export function canConfirmPayments(user) { return ACCOUNTING_ROLES.includes(userRole(user)); }
export function isAdmin(user) { return ADMIN_ROLES.includes(userRole(user)); }

// --- Misc ----------------------------------------------------------------------
export function flattenObject(obj, prefix = '', out = []) {
  if (!obj || typeof obj !== 'object') return out;
  for (const [k, v] of Object.entries(obj)) {
    const path = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === 'object' && !Array.isArray(v)) flattenObject(v, path, out);
    else if (!Array.isArray(v)) out.push([path, v]);
  }
  return out;
}

// World + Arab currencies (AED and DZD first-class). Display names come from
// Intl.DisplayNames at runtime, so no translation table is needed.
export const CURRENCIES = [
  'AED', 'DZD', 'SAR', 'QAR', 'KWD', 'BHD', 'OMR', 'EGP', 'MAD', 'TND', 'LYD',
  'JOD', 'LBP', 'IQD', 'YER', 'SDG', 'SYP', 'MRU', 'SOS', 'DJF', 'KMF',
  'USD', 'EUR', 'GBP', 'CHF', 'JPY', 'CNY', 'INR', 'PKR', 'TRY', 'CAD',
  'AUD', 'NZD', 'SGD', 'HKD', 'KRW', 'ZAR', 'NGN', 'KES', 'BRL', 'MXN', 'SEK',
  'NOK', 'DKK', 'PLN', 'THB', 'IDR', 'MYR', 'PHP', 'RUB',
];

export function currencyName(locale, code) {
  try {
    return new Intl.DisplayNames([LOCALE_TAGS[locale] || 'en-US'], { type: 'currency' }).of(code) || code;
  } catch { return code; }
}
export function currencyOptions(locale, current) {
  const codes = current && !CURRENCIES.includes(current) ? [current, ...CURRENCIES] : CURRENCIES;
  return codes.map((c) => ({ value: c, label: `${c} — ${currencyName(locale, c)}` }));
}
export const LEAD_STATUSES = ['new', 'contacted', 'qualified', 'converted', 'lost'];
export const QUOTATION_STATUSES = ['draft', 'sent', 'accepted', 'rejected', 'expired'];
export const INVOICE_STATUSES = ['draft', 'issued', 'partially_paid', 'paid', 'overdue', 'cancelled'];
export const PAYMENT_STATUSES = ['pending', 'confirmed', 'rejected', 'reversed'];
export const PAYMENT_METHODS = ['cash', 'bank_transfer', 'card', 'cheque', 'other'];
export const LEAD_SOURCES = ['website', 'referral', 'ads', 'social', 'event', 'other'];
export const ROLES = ['company_manager', 'sales_manager', 'sales_agent', 'accountant', 'auditor'];
export const DEFAULT_STAGES = [
  { key: 'new', name: 'New', position: 1 },
  { key: 'contacted', name: 'Contacted', position: 2 },
  { key: 'qualified', name: 'Qualified', position: 3 },
  { key: 'proposal', name: 'Proposal', position: 4 },
  { key: 'won', name: 'Won', position: 5 },
  { key: 'lost', name: 'Lost', position: 6 },
];
