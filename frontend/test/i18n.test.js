import { describe, test, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import {
  messages, LOCALES, DEFAULT_LOCALE, translate, dirFor, isRtl,
} from '../src/i18n.js';
import {
  LEAD_STATUSES, LEAD_SOURCES, QUOTATION_STATUSES, INVOICE_STATUSES,
  PAYMENT_STATUSES, PAYMENT_METHODS, ROLES,
} from '../src/utils.js';

describe('i18n parity', () => {
  test('all locales have identical, complete, non-empty key sets (250+)', () => {
    const reference = Object.keys(messages.en).sort();
    expect(reference.length).toBeGreaterThanOrEqual(250);
    for (const loc of LOCALES) {
      expect(Object.keys(messages[loc]).sort(), `locale ${loc} parity`).toEqual(reference);
      for (const [key, value] of Object.entries(messages[loc])) {
        expect(typeof value, `${loc}.${key}`).toBe('string');
        expect(value.trim().length, `${loc}.${key} non-empty`).toBeGreaterThan(0);
      }
    }
  });

  test('Arabic is default with RTL; en/fr are LTR', () => {
    expect(DEFAULT_LOCALE).toBe('ar');
    expect(isRtl('ar')).toBe(true);
    expect(dirFor('ar')).toBe('rtl');
    expect(dirFor('en')).toBe('ltr');
    expect(dirFor('fr')).toBe('ltr');
    expect(translate('ar', 'nav_dashboard')).toBe(messages.ar.nav_dashboard);
    expect(translate('xx', 'nav_dashboard')).toBe(messages.en.nav_dashboard);
    expect(translate('en', 'tagline')).toBe('Simple. Intelligent. Connected.');
  });

  test('Arabic and French are actually translated, not copies of English', () => {
    const keys = Object.keys(messages.en);
    for (const loc of ['ar', 'fr']) {
      const same = keys.filter((k) => messages[loc][k] === messages.en[k]);
      expect(same.length / keys.length, `${loc} untranslated: ${same.join(',')}`).toBeLessThan(0.08);
    }
  });

  test('every status/source/method/role option has a label in all locales', () => {
    const required = [
      ...[...LEAD_STATUSES, ...QUOTATION_STATUSES, ...INVOICE_STATUSES, ...PAYMENT_STATUSES,
        'open', 'won', 'lost', 'approved', 'disabled', 'active', 'invited']
        .map((s) => `status_${s}`),
      ...LEAD_SOURCES.map((s) => `source_${s}`),
      ...PAYMENT_METHODS.map((m) => `method_${m}`),
      ...ROLES.map((r) => `role_${r}`),
    ];
    const missing = [...new Set(required)].filter((k) => !(k in messages.en));
    expect(missing).toEqual([]);
  });

  test("every static t('key') used in App/enhance/ui exists", () => {
    const src = ['../src/App.jsx', '../src/enhance.jsx', '../src/ui.jsx']
      .map((f) => readFileSync(new URL(f, import.meta.url), 'utf8')).join('\n');
    const used = new Set();
    for (const m of src.matchAll(/\bt\('([A-Za-z0-9_]+)'\)/g)) used.add(m[1]);
    const missing = [...used].filter((k) => !(k in messages.en));
    expect(missing).toEqual([]);
    expect(used.size).toBeGreaterThan(100);
  });

  test('navigation: core eight plus enhancement sections, all labelled', async () => {
    const { ALL_NAV, CORE_NAV, NAV_GROUPS } = await import('../src/enhancements.js');
    for (const id of CORE_NAV) expect(ALL_NAV).toContain(id);
    expect(ALL_NAV.length).toBe(18);
    for (const id of ALL_NAV) {
      expect(messages.en[`nav_${id}`], `nav_${id}`).toBeTruthy();
      expect(messages.en[`${id}Sub`], `${id}Sub`).toBeTruthy();
    }
    for (const group of NAV_GROUPS) {
      expect(messages.en[`group_${group.key}`], `group_${group.key}`).toBeTruthy();
    }
  });
});
