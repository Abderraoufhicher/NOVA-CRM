# NOVA Identity integration

NOVA CRM is a relying party of NOVA Identity with client id `nova-crm`
(audience `nova-crm`). SSO is disabled until `IDENTITY_ISSUER` is set;
local email/password login always remains available, and existing local
sessions stay valid if Identity goes down (callback/login-url return 503).

Flow: `GET /api/auth/sso/login-url` builds the authorize URL with PKCE
S256 + state + nonce (redirect URI must be in `IDENTITY_REDIRECT_URIS`
when configured). `POST /api/auth/sso/callback` exchanges the code,
then validates the ID token as RS256 via JWKS: issuer, audience, expiry
and nonce. A first-time SSO user is created **pending** with no company
and no role — a central account never auto-grants CRM access; an
administrator assigns company/role. A verified-email match links to the
existing local user. Register the client in NOVA Identity with the exact
redirect URIs before enabling.
