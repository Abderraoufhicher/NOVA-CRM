// API client for the NOVA CRM backend.
// Base URL: VITE_API_BASE_URL (default http://127.0.0.1:8000). An explicitly
// empty value means same-origin (self-hosted behind a reverse proxy).
// Endpoints live under /api (see task contract). Bearer token in
// localStorage under nova_crm_token.

const RAW_BASE = import.meta.env?.VITE_API_BASE_URL;
export const API_BASE = (RAW_BASE ?? 'http://127.0.0.1:8000').replace(/\/$/, '');
export const TOKEN_KEY = 'nova_crm_token';
export const LANG_KEY = 'nova_crm_lang';
const TIMEOUT_MS = 20000;

// kind: network | timeout | unauthorized | forbidden | not_found |
//       validation | conflict | server | http
export class ApiError extends Error {
  constructor(message, { status = 0, kind = 'http', data = null } = {}) {
    super(message);
    this.status = status;
    this.kind = kind;
    this.data = data;
  }
}

export function kindForStatus(status) {
  if (status === 401) return 'unauthorized';
  if (status === 403) return 'forbidden';
  if (status === 404) return 'not_found';
  if (status === 409) return 'conflict';
  if (status === 400 || status === 422) return 'validation';
  if (status >= 500) return 'server';
  return 'http';
}

export function getToken() { try { return localStorage.getItem(TOKEN_KEY); } catch { return null; } }
export function setToken(t) {
  try { t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY); } catch { /* noop */ }
}

export function buildQuery(params = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : '';
}

function detailMessage(data, fallback) {
  if (!data) return fallback;
  const d = data.detail ?? data.message ?? data.error;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) {
    return d.map((e) => (typeof e === 'string' ? e : e?.msg || JSON.stringify(e))).join(' · ') || fallback;
  }
  if (d && typeof d === 'object') return d.message || JSON.stringify(d);
  return fallback;
}

async function rawFetch(path, { method = 'GET', body, auth = true } = {}) {
  const headers = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const token = getToken();
  if (auth && token) headers.Authorization = `Bearer ${token}`;
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), TIMEOUT_MS) : null;
  try {
    return await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller?.signal,
    });
  } catch (e) {
    if (e?.name === 'AbortError') throw new ApiError('timeout', { kind: 'timeout' });
    throw new ApiError('network', { kind: 'network' });
  } finally {
    if (timer) clearTimeout(timer);
  }
}

async function request(path, opts = {}) {
  const res = await rawFetch(path, opts);
  if (!res.ok) {
    let data = null;
    try {
      const text = await res.text();
      try { data = JSON.parse(text); } catch { if (text) data = { detail: text.slice(0, 300) }; }
    } catch { /* keep null */ }
    throw new ApiError(detailMessage(data, `HTTP ${res.status}`), {
      status: res.status, kind: kindForStatus(res.status), data,
    });
  }
  if (res.status === 204) return null;
  const text = await res.text();
  if (!text) return null;
  try { return JSON.parse(text); } catch { return text; }
}

export const api = {
  get: (p, o) => request(p, o),
  post: (p, body, o) => request(p, { ...o, method: 'POST', body: body ?? {} }),
  patch: (p, body, o) => request(p, { ...o, method: 'PATCH', body }),
  put: (p, body, o) => request(p, { ...o, method: 'PUT', body }),
  del: (p, o) => request(p, { ...o, method: 'DELETE' }),
};

// Resource CRUD: /api/resources/{name}
export const RESOURCES = ['leads', 'deals', 'quotations', 'quotation_items', 'invoices',
  'payments', 'customers', 'activities', 'feature_flags', 'pipeline_stages'];

export function resourceList(name, params) {
  return api.get(`/api/resources/${name}${buildQuery(params)}`);
}
export function resourceCreate(name, body) { return api.post(`/api/resources/${name}`, body); }
export function resourceUpdate(name, id, body) { return api.patch(`/api/resources/${name}/${id}`, body); }
export function resourceDelete(name, id) { return api.del(`/api/resources/${name}/${id}`); }

// Extract token/user/company from varied auth response shapes.
export function extractToken(data) {
  if (!data || typeof data !== 'object') return null;
  return data.access_token || data.token || data.jwt
    || data.tokens?.access_token || data.data?.access_token || null;
}
export function extractUser(data) {
  if (!data || typeof data !== 'object') return null;
  return data.user || data.me || (data.email || data.full_name || data.name ? data : null);
}
export function extractCompany(data) {
  if (!data || typeof data !== 'object') return null;
  return data.company || data.tenant || data.workspace
    || data.user?.company || data.me?.company || null;
}

// Authenticated binary download (quotation PDF, reports CSV) saved via a
// temporary object URL.
export async function downloadBlob(path, filename) {
  const res = await rawFetch(path);
  if (!res.ok) {
    let data = null;
    try { data = JSON.parse(await res.text()); } catch { /* keep null */ }
    throw new ApiError(detailMessage(data, `HTTP ${res.status}`), {
      status: res.status, kind: kindForStatus(res.status), data,
    });
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
  return blob;
}
