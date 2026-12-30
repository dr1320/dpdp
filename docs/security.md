# Security

## Controls in the platform

| Control | How |
| --- | --- |
| Tenant isolation | `FORCE ROW LEVEL SECURITY` on every tenant table; the app role has no `BYPASSRLS`; pre-tenant lookups through narrow definer functions |
| Least privilege | `dpdp_app` cannot update or delete ledger, audit, journal or evidence rows; `dpdp_auditor` is read-only and cannot see secrets |
| Encryption | AES-256-GCM field encryption with a key per tenant, wrapped by Vault transit or an HSM; crypto-shredding on erasure; TLS 1.3 at the ingress |
| Tamper evidence | Hash-chained audit log and consent ledger; Ed25519-signed Merkle checkpoints, optionally copied to WORM storage; an offline verifier |
| Staff access | OIDC with MFA required; roles map to scopes; API-key console login can be turned off; a person can be suspended or signed out at once |
| Service access | Scoped, expiring API keys stored only as hashes; rotation with grace; revocation; per-tenant rate limits |
| Principal access | OTP that never reveals whether an account exists; 5 codes an hour, 5 attempts; 30-minute sessions |
| Outbound calls | `http`/`https` only, an egress allowlist, no redirects; signed webhooks |
| Privacy of operations | No telemetry (FastAPI's own telemetry is turned off); metrics are pulled, not pushed |

## Checks in CI

Every push runs `ruff`, `bandit`, the test suite against PostgreSQL 16 (including row-level security, triggers and grants with a non-superuser owner), the TypeScript build, a Docker build and `helm lint`.

## Your part

- Run an independent penetration test before go-live.
- Put the API behind your ingress with TLS 1.3 and a WAF; keep `/metrics` internal.
- Use Vault or an HSM in production (`DPDP_ENV=production` refuses development keys).
- Restrict `DPDP_ALLOWED_EGRESS_HOSTS` to the systems you actually call.

## When someone leaves

Remove them in your identity provider, which stops new sign-ins. A token they already hold works until it expires, so also suspend them here:

```
POST /v1/admin/staff/suspend   {"subject": "<sub claim>", "reason": "left the company"}
```

`GET /v1/admin/staff` lists the subjects. `/v1/admin/staff/restore` lifts a suspension, and `/v1/admin/staff/sign-out` ends sessions after a role change. All three are in the audit log. They need the `staff:admin` or `admin` scope.

API keys belong to the tenant, not to a person. Revoke any key the person could have copied.

## Reporting a vulnerability

Please report security issues privately to the repository owner through GitHub's private vulnerability reporting ("Security" tab, "Report a vulnerability"), not in a public issue.
