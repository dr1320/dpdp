# RBI and IRDAI rules

Code: `dpdp/modules/statutory.py`, `outsourcing.py`, packs `rbi_bank`, `rbi_nbfc` and `irdai`. Scopes: `lifecycle:admin`, `vendor:admin`, `security:admin`, `breach:admin`.

Turn on the pack that matches your licence on the Laws page, and `cert_in` with it. Each pack's page lists every rule with its paragraph: [commercial banks](../laws/rbi_bank.md), [NBFCs](../laws/rbi_nbfc.md), [insurers](../laws/irdai.md).

!!! warning "Have counsel confirm the packs"
    The RBI packs were read from RBI's 2025 and 2026 Directions, the NBFC outsourcing Directions from a reproduction. IRDAI's cyber security guidelines of April 2026 were available only through published summaries, and the items that depend on them are marked. Nothing here is legal advice.

## Incident reports

| Report | Clock | Starts |
| --- | --- | --- |
| RBI, on DAKSH | 6 hours | `detected_at`: detection by you **or by the service provider that was attacked** |
| RBI, breach or leak at a service provider | immediately | when a processor is named on the incident |
| IRDAI, copy of the CERT-In report | 6 hours | `aware_at`, like CERT-In |

Enter the provider's own detection time as `detected_at`; if you learn of it four hours later, two hours are left. Reminders go out two hours before and at the deadline. `GET /v1/breaches/{id}/sector-report` gathers the facts. The platform does not file with either regulator: file the report, then mark the duty done with its reference.

## Record keeping

DPDP lets you keep what another law requires (section 8(7)). While a pack is on, an erasure keeps the data its rules cover, restricted, and erases the rest of each system's data.

1. **Match your data map.** A rule finds records by data category. `GET /v1/retention/statutory` shows how many assets each rule covers. If yours have other names, set them with `PUT /v1/retention/statutory/{pack}/{rule}`. **A rule that matches nothing protects nothing**, and the compliance overview shows it as a gap.
2. **Record when each period starts** with `POST /v1/retention/events` (list what is recorded for someone with `POST /v1/retention/events/lookup`): `relationship_ended`, `last_transaction`, `policies_ended` or `claim_settled` (with the amount, which decides the period). The first and third mean the customer's *last* account or policy. Until the date is known the data is kept.
3. **Release what is due.** `GET /v1/retention/held` recalculates the date for everything kept. Nothing is erased by the passing of time: someone presses "Erase now" (`POST /v1/retention/held/{task}/release`), which is refused while a rule or legal hold still applies.

Where rules overlap, the latest date wins. A wrong date is voided with a reason, and stays in the record. If a customer comes back, void the date the relationship ended.

A processor that **hosts** the records is not told to erase. Other processors' copies are erased as before, because yours is kept.

Connectors must act on the `asset_ids` in `erasure.requested`, not on the whole system: with a pack on, one system can hold data to erase next to data to keep.

Claims that are open, repudiated or in dispute have no settlement date. Place a legal hold on them.

## Outsourcing

`POST /v1/outsourcing` records an arrangement with a processor: the activity, whether it is material and why, the clauses its contract has, where the data is, the approval and the exit plan. The register then shows what is missing, each item with its rule:

- clauses the contract lacks (`GET /v1/outsourcing/clauses` lists them)
- a review that is overdue, counted from the start or from the last one that did not fail
- data held outside India
- a provider allowed 6 hours or more to report an incident, which leaves you no time for RBI's deadline
- a material arrangement with no exit plan, and, as good practice rather than a cited rule, one with no recorded approval or a contract past its end date

`POST /v1/outsourcing/{code}/reviews` adds reviews, audits and exit tests, which cannot be changed later. Close an arrangement with `PATCH` and `ended_on`. The console exports the register as CSV.

## Recurring controls

IT Strategy Committee meetings, vulnerability and penetration tests, recovery drills, audits and the rest appear on the [Cyber security](cyber-security.md) page next to CERT-In's.
