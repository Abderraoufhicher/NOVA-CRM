import { describe, test, expect } from 'vitest';
import {
  asArray, canConfirmPayments, daysOverdue, filterRecords, fmtDate, fmtMoney,
  fmtNumber, fmtPercent, invoiceBalance, isAdmin, isOverdue, lineTotal, listTotal,
  paginate, quotationTotals, round2, sortRecords,
} from '../src/utils.js';

describe('money math', () => {
  test('round2 is cent-safe', () => {
    expect(round2(1.005)).toBe(1.01);
    expect(round2(2.675)).toBe(2.68);
    expect(round2('x')).toBe(0);
  });

  test('quotation totals: subtotal, discount, tax, grand total', () => {
    const items = [
      { description: 'A', quantity: 2, unit_price: 100 },
      { description: 'B', quantity: 3, unit_price: 33.33 },
    ];
    expect(lineTotal(items[1])).toBe(99.99);
    const totals = quotationTotals(items, { discount: 29.99, taxRate: 15 });
    expect(totals.subtotal).toBe(299.99);
    expect(totals.taxable).toBe(270);
    expect(totals.tax).toBe(40.5);
    expect(totals.total).toBe(310.5);
  });

  test('discount never exceeds subtotal; empty quotation is zero', () => {
    expect(quotationTotals([{ quantity: 1, unit_price: 10 }], { discount: 99 }).total).toBe(0);
    expect(quotationTotals([])).toMatchObject({ subtotal: 0, tax: 0, total: 0 });
  });

  test('invoice balance from explicit balance or total minus paid', () => {
    expect(invoiceBalance({ total: 500, paid_amount: 125.5 })).toBe(374.5);
    expect(invoiceBalance({ balance_due: 42 })).toBe(42);
    expect(invoiceBalance({ total: 10, paid: 20 })).toBe(0);
  });

  test('overdue detection and day count', () => {
    const today = new Date('2026-12-17T12:00:00');
    expect(isOverdue({ status: 'issued', due_date: '2026-12-10', total: 100 }, today)).toBe(true);
    expect(daysOverdue({ due_date: '2026-12-10' }, today)).toBe(7);
    expect(isOverdue({ status: 'paid', due_date: '2026-12-10', total: 100, paid_amount: 100 }, today)).toBe(false);
    expect(isOverdue({ status: 'overdue' }, today)).toBe(true);
    expect(isOverdue({ status: 'issued', due_date: '2026-12-20', total: 5 }, today)).toBe(false);
  });
});

describe('Intl formatting', () => {
  test('money formats per locale and currency', () => {
    expect(fmtMoney('en', 1234.5, 'USD')).toContain('1,234.50');
    expect(fmtMoney('fr', 1234.5, 'EUR')).toContain('€');
    expect(fmtMoney('ar', 100, 'AED').length).toBeGreaterThan(3);
    expect(fmtMoney('en', null)).toContain('0');
  });

  test('number, percent and date formats', () => {
    expect(fmtNumber('en', 1234567)).toContain('1,234,567');
    expect(fmtPercent('en', 0.25)).toContain('25');
    expect(fmtPercent('en', 25)).toContain('25');
    expect(fmtDate('en', '2026-12-17')).toContain('2026');
    expect(fmtDate('ar', '2026-12-17')).toMatch(/2026|٢٠٢٦/); // Arabic-Indic digits
    expect(fmtDate('en', null)).toBe('—');
    expect(fmtDate('en', 'not-a-date')).toBe('not-a-date');
  });
});

describe('payload normalization', () => {
  test('asArray handles bare arrays and {items,total} envelopes', () => {
    expect(asArray([1, 2])).toEqual([1, 2]);
    expect(asArray({ items: [1], total: 5 })).toEqual([1]);
    expect(asArray({ results: [2] })).toEqual([2]);
    expect(asArray(null)).toEqual([]);
    expect(listTotal({ items: [1], total: 5 }, [1])).toBe(5);
    expect(listTotal([1, 2], [1, 2])).toBe(2);
  });
});

describe('search / filter / sort / pagination', () => {
  const rows = [
    { id: 1, name: 'Acme', status: 'new', amount: 50, created_at: '2026-01-01' },
    { id: 2, name: 'Beta', status: 'won', amount: 500, created_at: '2026-02-01' },
    { id: 3, name: 'acme labs', status: 'new', amount: 5, created_at: '2026-03-01' },
  ];
  test('filter by query and status', () => {
    expect(filterRecords(rows, { q: 'ACME' }).map((r) => r.id)).toEqual([1, 3]);
    expect(filterRecords(rows, { q: 'acme', status: 'new' })).toHaveLength(2);
    expect(filterRecords(rows, { status: 'won' }).map((r) => r.id)).toEqual([2]);
  });
  test('sort orders', () => {
    expect(sortRecords(rows, 'newest').map((r) => r.id)).toEqual([3, 2, 1]);
    expect(sortRecords(rows, 'amount_desc').map((r) => r.id)).toEqual([2, 1, 3]);
    expect(sortRecords(rows, 'name')[0].name).toBe('Acme');
  });
  test('paginate clamps page', () => {
    const many = Array.from({ length: 25 }, (_, i) => ({ id: i }));
    expect(paginate(many, 2, 10).items).toHaveLength(10);
    expect(paginate(many, 99, 10)).toMatchObject({ page: 3, pages: 3, total: 25 });
    expect(paginate([], 1, 10)).toMatchObject({ page: 1, pages: 1, items: [] });
  });
});

describe('permissions', () => {
  test('only accounting/admin roles confirm payments', () => {
    for (const role of ['company_manager', 'accountant']) {
      expect(canConfirmPayments({ role }), role).toBe(true);
    }
    for (const role of ['sales', 'manager', 'viewer', '', undefined]) {
      expect(canConfirmPayments({ role }), String(role)).toBe(false);
    }
    expect(isAdmin({ role: 'company_manager' })).toBe(true);
    expect(isAdmin({ role: 'accountant' })).toBe(false);
    expect(canConfirmPayments(null)).toBe(false);
  });
});
