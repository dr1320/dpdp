# Licensing

The DPDP Compliance Platform is open core. The core is free under the **GNU Affero General Public License, version 3 only** (`AGPL-3.0-only`), and the same code is also offered under a **commercial licence**. The full AGPL text is in [`LICENSE`](https://github.com/dr1320/dpdp/blob/main/LICENSE).

Copyright (C) 2026 the DPDP Compliance Platform copyright holder ([dr1320](https://github.com/dr1320) on GitHub).

This page is a summary, not legal advice. If it and the licence text differ, the licence text applies.

## What the licence covers

It covers everything in this repository, unless a file says otherwise: the API and worker, the console and portals, the law packs, the deployment files, the scripts and the documentation.

The one exception is the browser consent SDK, `sdk/web/dpdp-consent.js`. It runs inside your own websites, so it is under the permissive [Apache License 2.0](https://github.com/dr1320/dpdp/blob/main/sdk/web/LICENSE) instead: you can load it, change it and include it in closed products, as long as you keep its notices.

These grants apply to the `main` branch from the commit that added the licence files, and to releases made from it. A branch or pull request in this repository that has not been merged is a proposal, and no licence is granted on it. Release 1.5.1 and earlier were published without an open-source licence and are not covered.

## Using the core under the AGPL

| You want to | What the AGPL asks |
| --- | --- |
| Run it inside your organisation, unmodified | Nothing to publish. There is no fee and no user limit |
| Modify it, and let people use it over a network (staff, customers or vendors) | Offer those users the complete source of your modified version, under the AGPL (section 13) |
| Give copies to others, modified or not | Pass on the licence and the complete source, under the AGPL |
| Call its API or receive its webhooks from your own separate systems | The platform's own source stays under the AGPL. Whether a closer integration forms one work with it is a legal question, so ask your counsel |

If you modify the platform, put a link to your source where its users will see it, such as the console and portal pages.

## Commercial licence

A commercial licence is for organisations that cannot accept the AGPL's terms, for example those that want to keep their modifications private or include the platform in a closed product. It covers the same core code under a separate signed agreement; nothing in this repository grants it.

To ask for one, open a [GitHub issue](https://github.com/dr1320/dpdp/issues) titled "Commercial licence". Issues are public, so leave out confidential details.

## What is free and what is paid

| Free | Paid |
| --- | --- |
| Every module in this repository, including all law packs | Ready-made connectors to specific third-party products |
| Staff single sign-on with OpenID Connect (OIDC) and MFA | SSO extras beyond OIDC: SAML sign-in and SCIM user provisioning (planned, not available yet) |
| The API and signed webhooks, and the consent SDK (Apache 2.0) | Support |
| The discovery scanners in `scripts/scan.py` (PostgreSQL, MongoDB, S3, CSV, REST) | The commercial licence |
| Deployment files, monitoring and documentation | |

Paid add-ons are kept outside this repository under their own terms.

## Third-party software

Libraries and container images used with the platform keep their own licences; neither the grants above nor a commercial licence changes them. Licences for the libraries built into the web pages are in [`THIRD-PARTY-NOTICES.md`](https://github.com/dr1320/dpdp/blob/main/THIRD-PARTY-NOTICES.md). Python packages carry their licences in their own metadata; the database driver, psycopg, is LGPL-3.0. The optional monitoring add-on and the air-gapped bundle use the Grafana image, which is itself AGPL-3.0.

## Contributing

See [`CONTRIBUTING.md`](https://github.com/dr1320/dpdp/blob/main/CONTRIBUTING.md). Outside contributions need a signed agreement first, because the core is offered under two licences.
