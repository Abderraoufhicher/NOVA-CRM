import { describe, test, expect, beforeEach, vi } from 'vitest';
import {
  api, API_BASE, TOKEN_KEY, buildQuery, extractCompany, extractToken, extractUser,
  getToken, kindForStatus, resourceCreate, resourceDelete, resourceList,
  resourceUpdate, setToken,
} from '../src/api.js';

const store = new Map();
globalThis.localStorage = {
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};

function mockFetch(status, body) {
  const fn = vi.fn(async () => ({
    ok: status >= 200 && status < 300,
    status,
    text: async () => (typeof body === 'string' ? body : JSON.stringify(body ?? '')),
  }));
  globalThis.fetch = fn;
  return fn;
}

beforeEach(() => { store.clear(); vi.restoreAllMocks(); });

describe('api client', () => {
  test('defaults to the local backend and the nova_crm_token key', () => {
    expect(API_BASE).toBe('http://127.0.0.1:8000');
    expect(TOKEN_KEY).toBe('nova_crm_token');
    setToken('abc');
    expect(getToken()).toBe('abc');
    setToken(null);
    expect(getToken()).toBeNull();
  });

  test('sends Bearer token and JSON body', async () => {
    setToken('sekret');
    const fn = mockFetch(200, { token: 't2', user: { email: 'a@b.c' } });
    const data = await api.post('/api/auth/login', { email: 'a@b.c', password: 'x' });
    expect(data.token).toBe('t2');
    const [url, opts] = fn.mock.calls[0];
    expect(url).toBe('http://127.0.0.1:8000/api/auth/login');
    expect(opts.method).toBe('POST');
    expect(opts.headers.Authorization).toBe('Bearer sekret');
    expect(JSON.parse(opts.body)).toEqual({ email: 'a@b.c', password: 'x' });
  });

  test('resource CRUD hits /api/resources/{name} with q/status query', async () => {
    const fn = mockFetch(200, { items: [{ id: 1 }], total: 1 });
    await resourceList('leads', { q: 'acme', status: 'new', empty: '' });
    expect(fn.mock.calls[0][0]).toBe('http://127.0.0.1:8000/api/resources/leads?q=acme&status=new');
    await resourceCreate('deals', { title: 'D' });
    expect(fn.mock.calls[1][0]).toContain('/api/resources/deals');
    expect(fn.mock.calls[1][1].method).toBe('POST');
    await resourceUpdate('deals', 7, { stage_id: 2 });
    expect(fn.mock.calls[2][0]).toContain('/api/resources/deals/7');
    expect(fn.mock.calls[2][1].method).toBe('PATCH');
    mockFetch(204, '');
    await expect(resourceDelete('deals', 7)).resolves.toBeNull();
  });

  test('maps HTTP statuses to error kinds with server detail', async () => {
    expect(kindForStatus(401)).toBe('unauthorized');
    expect(kindForStatus(403)).toBe('forbidden');
    expect(kindForStatus(404)).toBe('not_found');
    expect(kindForStatus(422)).toBe('validation');
    expect(kindForStatus(500)).toBe('server');
    mockFetch(403, { detail: 'Accountants only' });
    await expect(api.post('/api/payments/1/confirm', {}))
      .rejects.toMatchObject({ kind: 'forbidden', status: 403, message: 'Accountants only' });
    mockFetch(422, { detail: [{ msg: 'email required' }] });
    await expect(api.post('/api/auth/register', {}))
      .rejects.toMatchObject({ kind: 'validation', message: 'email required' });
  });

  test('network failure is an honest network error, not fake data', async () => {
    globalThis.fetch = vi.fn(async () => { throw new TypeError('fetch failed'); });
    await expect(api.get('/api/dashboard')).rejects.toMatchObject({ kind: 'network' });
  });

  test('buildQuery skips empty values', () => {
    expect(buildQuery({ q: 'x', status: '', n: null, page: 2 })).toBe('?q=x&page=2');
    expect(buildQuery({})).toBe('');
  });

  test('extracts token/user/company from auth shapes', () => {
    const data = { token: 't', user: { id: 1, email: 'a@b.c' }, company: { id: 2, name: 'Acme' } };
    expect(extractToken(data)).toBe('t');
    expect(extractToken({ access_token: 'a' })).toBe('a');
    expect(extractUser(data).email).toBe('a@b.c');
    expect(extractCompany(data).name).toBe('Acme');
    expect(extractToken(null)).toBeNull();
  });
});
