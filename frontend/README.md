# NOVA CRM — Frontend

Simple. Intelligent. Connected.

React + Vite SPA. Arabic (default, full RTL), English and French with
test-enforced key parity. Eight areas only: Dashboard, Leads, Deals,
Quotations, Invoices, Payments, Reports, Settings.

## Run

```bash
npm install
npm run dev        # http://localhost:5173
npm test           # vitest (node environment)
npm run build
```

## Configuration

`VITE_API_BASE_URL` — API origin, baked in at build time.
Default `http://127.0.0.1:8000`; set to empty for same-origin
(self-hosted behind a reverse proxy). See `.env.example`.

Auth: Bearer token in `localStorage` under `nova_crm_token`;
language persisted under `nova_crm_lang`.

The landing page works with the backend down; authenticated areas show
honest error states with retry instead of demo data.
