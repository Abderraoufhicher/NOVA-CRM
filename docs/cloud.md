# NOVA Cloud

Cloud mode (`hosting_mode: cloud` at registration) runs the same backend
image with managed PostgreSQL, `HOSTING_MODE=cloud`, exact
`CORS_ORIGINS`, and NOVA Identity SSO enabled by setting
`IDENTITY_ISSUER` and registering the `nova-crm` client. Tenant
isolation is enforced in the application layer on every query.
