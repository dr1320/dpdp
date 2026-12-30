# Release notes

Each version is a [GitHub release](https://github.com/dr1320/dpdp/releases). See [Upgrades](operations.md) for how to move between versions: run the migrations, then replace the API and worker containers.

## What each release contains

Publishing a release on GitHub runs the `release` workflow, which builds these and attaches them to the release (from 1.5.1 on):

| Package | File or location | Use it for |
| --- | --- | --- |
| Container image | `ghcr.io/dr1320/dpdp:<version>` (amd64 and arm64) | Docker Compose, Kubernetes, Ansible. Signed with cosign, with an SBOM and build provenance |
| Helm chart | `dpdp-platform-<version>.tgz`, and `oci://ghcr.io/dr1320/charts/dpdp-platform` | `helm install dpdp oci://ghcr.io/dr1320/charts/dpdp-platform --version <version>` |
| Deploy kit | `dpdp-deploy-kit-<version>.tar.gz` or `.zip` | Production Compose files, nginx, Ansible playbooks, monitoring, migrations, scripts and docs, with the image already set in `.env.example`. Everything you need on a server except the image |
| Air-gapped bundles | `dpdp-airgap-<version>-linux-amd64.tar.gz`, `...-arm64.tar.gz` | Sites with no internet: every container image plus the deploy files in one download. See [Air-gapped install](operations-guide/airgap.md) |
| Python package | `dpdp_platform-<version>-py3-none-any.whl` and `.tar.gz` | Running the API and worker without containers (the UI is included; take the migrations from the deploy kit) |
| User manual | `dpdp-user-manual-<version>.pdf` | Reading the documentation offline |
| Consent SDK | `dpdp-consent-<version>.js` | The browser consent banner for your websites |
| SBOM | `dpdp-<version>.spdx.json` | Your software inventory and vulnerability scanning |
| Checksums | `SHA256SUMS` | `sha256sum -c SHA256SUMS --ignore-missing` after downloading |

To publish a new version: update `version` in `pyproject.toml` and `deploy/helm/dpdp-platform/Chart.yaml`, add a section here, merge to `main`, then on GitHub go to *Releases → Draft a new release*, create the tag (for example `v1.6.0`) on `main`, and click *Publish release*. The packages appear on the release within about 20 minutes. To rebuild the packages of an existing release, run *Actions → release → Run workflow* with its tag.

## Unreleased

Run the migrations before starting the new version (`014_staff_suspension.sql`).

- **New: suspend a staff member at once.** `POST /v1/admin/staff/suspend` refuses a person's tokens straight away instead of when they expire. `restore` and `sign-out` go with it. See [Security](security.md#when-someone-leaves).
- New `POST /v1/retention/events/lookup` lists the retention events recorded for a person with the reference in the body, so no proxy can log it. The GET form still works.

## 1.6.0

Upgrade from 1.5.1: run the migrations before starting the new version (`012_import_renotice.sql` and `013_sector_rules.sql`; `docker compose run --rm migrate`, or the Ansible `upgrade.yml` playbook does it). Tested by upgrading a running 1.5.1 installation with data in place.

- **New: import existing customers and past consents.** Upload a CSV in the console or with `scripts/import_consents.py`, match your columns, see what would be rejected and why, then start. An import never brings back a consent someone refused or withdrew here. See [Import and re-notice](modules/import.md).
- **New: re-notice campaigns** for the Section 5(2) notice, by email and SMS, with a personal link to keep or withdraw each consent, reminders, live progress, a list of people not reached, and proof of who was told.
- Live consent writes now lock the person before the audit chain. Two simultaneous first consents for one person used to fail with an error; now they queue.
- The worker sends queued messages for up to 20 seconds a pass instead of one batch of 200, with breach and erasure notices ahead of campaigns.
- **Customer references stay out of server logs.** The API and nginx access logs no longer record query strings or the secret in a processor's link. New `POST /v1/consent/verify`, `POST /v1/consent/history` and `POST /v1/privacy/opt-outs/lookup` take the reference in the body, so other proxies can't log it either. The GET forms still work; move your apps to POST if your references identify people. Copy the new `nginx/dpdp.conf.template` when you upgrade.
- Fix: some invalid API input returned a 500 error instead of 422 with the reason.
- **New image and chart address.** The GitHub account is now `dr1320`, so images and charts, including 1.5 and 1.5.1, are at `ghcr.io/dr1320/...`. The old address no longer works: if you set `DPDP_IMAGE` (Compose), `dpdp_image` (Ansible) or `image.repository` (Helm) to it, change it. The 1.5.1 packages were rebuilt on 30 December with the new address, so a deploy kit or chart downloaded before then still names the old one.
- **New: RBI and IRDAI rule packs** for commercial banks, NBFCs (middle layer and above) and insurers: incident reporting (RBI's 6 hours run from detection, including at a service provider), record-keeping periods and an outsourcing register. An erasure keeps what a sector rule covers, erases the rest, and a person releases it once the period has ended. See [Sector rules](modules/sector-rules.md).
- **New: connectors can look up whose record an erasure task concerns.** `GET /v1/erasure/tasks/{id}/subject` answers while the task is open, refuses if a legal hold was placed since the task was sent, and is audited. It needs its own scope, `erasure:subject`.
- Fix: releasing a legal hold now plans the erasure again. It used to tell systems to restrict instead of erase, ignore other holds and statutory overrides, and start erasures whose 48-hour notice was still running or that had been cancelled.
- Re-notice links no longer carry their secret in the URL path, so web servers and proxies in front of the platform no longer write it to their access logs.
- Release packages: the Helm chart and the deploy kit always point at the release's own image; air-gapped bundles still build when Ansible Galaxy is down.

## 1.5.1 (23 December 2026)

Fixes found by testing a production-style installation end to end. Upgrade from 1.5 needs no migration. The first release built by the new release workflow, with every package in the table above.

- **Legal holds now reach processors.** A hold on a person used to stop erasure in your own systems only; the erasure request still went to processors holding a copy. Now every task is held, and released together.
- **Late breach reports raise an alert.** An incident recorded after its deadline had passed got no reminder at all. It now gets "deadline reached" on the worker's next pass and shows as overdue. The same applies to duties under other laws, such as CERT-In's 6 hours.
- **No more stalled writes at peak traffic.** With 10 or more writes at once in one API process, every database connection could end up waiting for another, and writes timed out after 30 seconds. Encryption keys are now cached and looked up on a small pool of their own (`DPDP_KEYS_POOL_MAX`, default 4). Count 14 connections per process instead of 10 when sizing PostgreSQL.
- **New: end-to-end journey test.** `scripts/e2e_journey.py` drives a running deployment through every module and reports PASS or FAIL per step. CI runs it on every push. The browser and accessibility tests can now target a deployed server. See [Testing end to end](operations-guide/testing-end-to-end.md).
- Measured throughput on the [Scaling](operations-guide/scaling.md) page, and the key format explained in `deploy/compose/.env.example`.

## 1.5 (18 December 2026)

- **Deployment:** Ansible playbooks for Linux servers (PostgreSQL with backups and a replica, Docker, TLS, the app), a production Docker Compose file with an nginx TLS 1.3 proxy, and an air-gapped bundle for each CPU architecture.
- **Monitoring:** optional Prometheus and Grafana with three dashboards (platform health, compliance operations, executive scores) and 15 alert rules. Compliance metrics on `/metrics` carry no personal data.
- **Releases:** multi-architecture images (amd64 and arm64), signed, with an SBOM and build provenance.
- Fix: with more than one API replica, a law turned on in one replica could take up to 30 seconds to apply in the others.

## 1.4 (17 December 2026)

- **Compliance overview:** a score for each enabled law, every failing check with a link to fix it, and deadlines due in the next 14 days.
- Demo data across every law (`scripts/seed_demo.py --all-laws`).
- Browser tests of the console and portal with WCAG 2.1 AA checks, and the accessibility problems they found fixed.

## 1.3 (17 December 2026)

- **Cyber security packs:** CERT-In Directions 2022 (6-hour reporting, point of contact, log retention, clock sync) and IT Act section 70 protected systems (authorised personnel, yearly reviews, ISSC roles, NCIIPC duties).

## 1.2 (17 December 2026)

- **Other privacy laws:** rule packs for the EU GDPR, UK GDPR and CCPA/CPRA, with their rights, deadlines, legal bases, breach duties and Global Privacy Control.
- Documentation site.

## Improvements after 1.0 (17 December 2026)

- API key lifecycle (expiry, rotation with a grace period, revocation), data housekeeping, faster consent checks, erasure replay after a backup restore, demo data, and the portal in Hindi.

## 1.0 (17 December 2026)

- First complete release: consent and notices, identity and guardians, rights and grievances, retention and erasure, breaches, processors and data map, governance and SDF duties, audit log with signed exports, the DPO console, the self-service and vendor portals, key management (environment, Vault, PKCS#11) and outbound channels.
