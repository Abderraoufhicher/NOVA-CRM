import { describe, test, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import {
  ALL_NAV, AUTOMATION_ACTIONS, AUTOMATION_OPERATORS, AUTOMATION_TRIGGERS,
  CORE_NAV, INTEGRATIONS, NAV_GROUPS, autoMapColumns, creditBalance, creditCost,
  embedSnippet, entityLabelKeys, forecastDeals, groupByCurrency,
  integrationStatus, leadScore, mapImportRows, normalizeMode, parseCsv,
  rankScored, scoreBand, scoringDistribution, targetProgress, toCsv,
} from '../src/enhancements.js';
import { CURRENCIES, currencyName, currencyOptions } from '../src/utils.js';

describe('navigation discoverability', () => {
  test('core eight plus all enhancement sections, grouped, no duplicates', () => {
    for (const id of CORE_NAV) expect(ALL_NAV).toContain(id);
    for (const id of ['contacts', 'accounts', 'ai', 'scoring', 'automations',
      'leadforms', 'targets', 'integrations', 'developer', 'billing']) {
      expect(ALL_NAV).toContain(id);
    }
    expect(new Set(ALL_NAV).size).toBe(ALL_NAV.length);
    expect(NAV_GROUPS.flatMap((g) => g.items)).toEqual(ALL_NAV);
  });

  test('workspace mode labels relabel entities', () => {
    expect(normalizeMode('B2C')).toBe('b2c');
    expect(normalizeMode('junk')).toBe('b2b');
    expect(entityLabelKeys('b2b').accounts).toBe('entityCompanies');
    expect(entityLabelKeys('b2c').accounts).toBe('entityIndividuals');
    expect(entityLabelKeys('b2c').customer).toBe('entityCustomer');
  });
});

describe('currencies', () => {
  test('world + Arab incl AED and DZD, matching the backend catalog set', () => {
    expect(CURRENCIES).toContain('AED');
    expect(CURRENCIES).toContain('DZD');
    expect(CURRENCIES.length).toBe(50);
    expect(new Set(CURRENCIES).size).toBe(CURRENCIES.length);
  });
  test('Intl display names and options', () => {
    expect(currencyName('en', 'AED')).toMatch(/dirham/i);
    expect(currencyOptions('en', 'XXX')[0].value).toBe('XXX');
    expect(currencyOptions('ar', 'AED').find((o) => o.value === 'DZD').label).toContain('DZD');
  });
  test('groupByCurrency never mixes currencies', () => {
    const groups = groupByCurrency([
      { amount: 100, currency: 'AED' }, { amount: 50, currency: 'AED' },
      { amount: 999, currency: 'DZD' }, { amount: 5 },
    ], (r) => r.amount, 'USD');
    expect(groups.find((g) => g.currency === 'AED').total).toBe(150);
    expect(groups.find((g) => g.currency === 'DZD').total).toBe(999);
    expect(groups.find((g) => g.currency === 'USD').total).toBe(5);
  });
});

describe('forecast', () => {
  const now = new Date('2026-12-17T12:00:00Z');
  const deals = [
    { id: 1, status: 'open', amount: 1000, currency: 'AED', probability: 80,
      expected_close_date: '2026-12-20', updated_at: '2026-12-16' },
    { id: 2, status: 'open', amount: 500, currency: 'AED', probability: 20,
      expected_close_date: '2026-12-01', updated_at: '2026-11-01' },
    { id: 3, status: 'won', amount: 777, currency: 'AED', probability: 100 },
    { id: 4, status: 'open', amount: 200, currency: 'DZD', updated_at: '2026-12-17' },
  ];
  test('weighted/projected per currency, at-risk and stale from real deals', () => {
    const fc = forecastDeals(deals, { now });
    const aed = fc.groups.find((g) => g.currency === 'AED');
    expect(aed.openValue).toBe(1500);
    expect(aed.weightedValue).toBe(900);
    expect(aed.projectedValue).toBe(1000);
    expect(fc.groups.find((g) => g.currency === 'DZD').missingProbability).toBe(1);
    expect(fc.atRisk.map((r) => r.deal.id)).toContain(2);
    expect(fc.stale.map((r) => r.deal.id)).toContain(2);
    expect(fc.openCount).toBe(3);
  });
});

describe('lead scoring', () => {
  test('bands, distribution and ranking', () => {
    expect(scoreBand(70)).toBe('hot');
    expect(scoreBand(40)).toBe('warm');
    expect(scoreBand(39)).toBe('cold');
    expect(scoreBand(null)).toBeNull();
    const rows = [{ id: 1, score: 90 }, { id: 2, score: 50, score_band: 'warm' },
      { id: 3, score: 10 }, { id: 4 }];
    expect(scoringDistribution(rows)).toEqual({ hot: 1, warm: 1, cold: 1, unscored: 1 });
    expect(rankScored(rows).map((r) => r.row.id)).toEqual([1, 2, 3, 4]);
    expect(leadScore({ lead_score: 120 })).toBe(100);
    expect(leadScore({})).toBeNull();
  });
});

describe('CSV import', () => {
  test('parse quoted fields, auto-map, validate rows', () => {
    const { headers, rows } = parseCsv(
      'Name,Email,Company,Amount\n"Smith, Ann",ann@example.com,Acme,"1,500"\nBob,not-an-email,,\n,missing@example.com,,',
    );
    expect(headers).toEqual(['Name', 'Email', 'Company', 'Amount']);
    const mapping = autoMapColumns(headers, 'leads');
    expect(mapping).toMatchObject({ name: 'Name', email: 'Email', company_name: 'Company', amount: 'Amount' });
    const { records, errors } = mapImportRows(rows, mapping, 'leads');
    expect(records[0]).toMatchObject({ name: 'Smith, Ann', amount: 1500 });
    expect(errors).toContainEqual({ row: 3, field: 'email', code: 'email' });
    expect(errors).toContainEqual({ row: 4, field: 'name', code: 'required' });
  });
  test('toCsv escapes', () => {
    expect(toCsv([{ name: 'a,"b"', email: 'x@y.z' }], ['name', 'email']))
      .toBe('name,email\n"a,""b""",x@y.z');
  });
});

describe('targets, lead forms, integrations, credits', () => {
  test('target progress from contract fields', () => {
    expect(targetProgress({ target_amount: '1000', actual_amount: '250', progress_percent: 25 }))
      .toEqual({ percent: 25, current: 250, goal: 1000 });
    expect(targetProgress({ target_amount: 0 }).percent).toBeNull();
  });
  test('embed snippet prefers server snippet, else public form endpoint', () => {
    expect(embedSnippet({ embed_snippet: '<form>server</form>' }, 'http://x')).toBe('<form>server</form>');
    expect(embedSnippet({ slug: 'my-form' }, 'http://api.test/'))
      .toContain('http://api.test/api/public/forms/my-form/submit');
  });
  test('integration status is honest', () => {
    expect(integrationStatus([], 'gmail').status).toBe('not_connected');
    expect(integrationStatus([{ key: 'gmail', status: 'configured_mock' }], 'gmail').status).toBe('mock');
    expect(integrationStatus([{ key: 'gmail', status: 'live' }], 'gmail').status).toBe('connected');
    expect(integrationStatus([{ key: 'gmail', status: 'pending_approval' }], 'gmail').status)
      .toBe('pending_approval');
    expect(INTEGRATIONS.map((i) => i.key)).toContain('dz_pass');
    expect(INTEGRATIONS.length).toBeGreaterThanOrEqual(28);
  });
  test('credit balance/costs from contract shape', () => {
    const data = { balance: 97, costs: { ask: 1, briefing: 2, proposal: 1 } };
    expect(creditBalance(data)).toBe(97);
    expect(creditCost(data, 'briefing')).toBe(2);
    expect(creditCost(data, 'nope')).toBeNull();
  });
  test('automation vocabulary matches backend contract', () => {
    expect(AUTOMATION_TRIGGERS).toContain('stale_check');
    expect(AUTOMATION_ACTIONS).toContain('move_stage');
    expect(AUTOMATION_OPERATORS).toEqual(
      ['eq', 'neq', 'contains', 'gt', 'gte', 'lt', 'lte', 'in', 'exists']);
  });
});

describe('frontend contract wiring (source checks)', () => {
  const app = readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');
  const enhance = readFileSync(new URL('../src/enhance.jsx', import.meta.url), 'utf8');
  test('uses contract endpoints, not assumed ones', () => {
    for (const path of ['/api/ai/ask', '/api/ai/proposals', '/api/ai/briefing',
      '/api/leads/score-all', '/api/forecast', '/api/targets/progress',
      '/api/automations/evaluate', '/api/automations/executions',
      '/api/imports/preview', '/api/imports/commit', '/api/developer/api-keys',
      '/api/developer/webhooks', '/api/developer/connected-apps',
      '/api/integrations', '/api/billing/plans', '/api/billing/checkout']) {
      expect(enhance, path).toContain(path);
    }
    expect(enhance).not.toContain('/api/ai/chat');
    expect(enhance).not.toContain('/api/lead-scoring');
    expect(app).toContain('/api/auth/forgot-password');
    expect(app).toContain('/api/auth/reset-password');
    expect(app).toContain('/api/auth/google/config');
  });
  test('google button is gated on live/callback, never fake OAuth', () => {
    expect(app).toContain('google?.live || google?.callback_implemented');
  });
  test('landing pricing matches billing catalog', () => {
    for (const price of ['price: 19', 'price: 49', 'price: 149']) {
      expect(app).toContain(price);
    }
  });
});
