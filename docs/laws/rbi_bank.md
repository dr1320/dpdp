# India: RBI rules for commercial banks (cyber security 2026, outsourcing 2025, KYC records 2025)

Pack code: `rbi_bank` · Jurisdiction: IN · Regulator: Reserve Bank of India (RBI) · Last checked against sources: **2026-12-30**

!!! note "Generated"
    This page is generated from `dpdp/regimes/rbi_bank.json` by `scripts/gen_docs.py`. Edit the pack, not this page.

For commercial banks other than small finance, payments, local area, regional rural and co-operative banks, which have their own RBI Directions. Foreign banks operating as branches may comply or explain for some chapters.

## People the rules require

| Role code | Role | Reference |
| --- | --- | --- |
| `ciso` | Chief Information Security Officer | Cyber Directions 2026, para 27 |

## Controls

| Control | Reference | Evidence activity | How often |
| --- | --- | --- | --- |
| IT, information security and business continuity policies reviewed | Cyber Directions 2026, para 8 | `rbi_policy_review` | every 12 months |
| IT Strategy Committee met | Cyber Directions 2026, para 18 | `rbi_it_strategy_committee` | every 3 months |
| CISO's cyber risk and preparedness review presented to the Board or its committee | Cyber Directions 2026, para 28(7) | `rbi_ciso_review` | every 3 months |
| Risk management policy, including IT and cyber risk, reviewed | Cyber Directions 2026, para 39 | `rbi_risk_policy_review` | every 12 months |
| Vulnerability assessment of critical and customer-facing DMZ systems | Cyber Directions 2026, para 151 | `rbi_vulnerability_assessment` | every 6 months |
| Penetration test of critical and customer-facing DMZ systems | Cyber Directions 2026, para 151 | `rbi_penetration_test` | every 12 months |
| Disaster recovery drill for critical systems | Cyber Directions 2026, para 165 | `rbi_dr_drill` | every 6 months |
| Information systems audit policy reviewed by the Audit Committee | Cyber Directions 2026, para 225 | `rbi_audit_policy_review` | every 12 months |
| Cyber Crisis Management Plan documented and reviewed | Cyber Directions 2026, para 192 | `rbi_crisis_plan_review` | every 12 months (suggested) |
| Record of material outsourcing reviewed by the Board | Outsourcing Directions 2025, para 12(1)(v) | `rbi_outsourcing_board_review` | every 6 months |
| Annual outsourcing compliance certificate sent to RBI's Department of Supervision | Outsourcing Directions 2025, para 12(1)(vi) | `rbi_outsourcing_certificate` | every 12 months |

## Records to keep

| Rule | Records | Reference | Kept for | Starts when | Data categories (default names) |
| --- | --- | --- | --- | --- | --- |
| `kyc_identity` | Customer identification records, account files and business correspondence | KYC Directions 2025, para 50(2) | 5 years | relationship ended | `kyc`, `identity_documents`, `government_id`, `account_files`, `customer_correspondence` |
| `transactions` | Records of transactions, domestic and international | KYC Directions 2025, para 50(1) | 5 years | last transaction | `transactions`, `payments`, `loan_accounts` |

## Outsourcing

Register: Outsourcing Directions 2025, para 36, 59(2) and 77.

| Contract clause | Applies to | Reference |
| --- | --- | --- |
| Written agreement, vetted by legal counsel (`written_agreement`) | all | Outsourcing Directions 2025, para 33-34 and 68-69 |
| Right to audit the provider and its subcontractors (`audit_rights`) | all | Outsourcing Directions 2025, para 34(vii) and 69(i) |
| RBI's right to inspect the provider and its records (`regulator_access`) | all | Outsourcing Directions 2025, para 33-34 and 68-69 |
| Confidentiality and security of customer information, with liability for a breach (`confidentiality`) | all | Outsourcing Directions 2025, para 33-34 and 68-69 |
| Prior approval before the provider subcontracts (`subcontracting_consent`) | all | Outsourcing Directions 2025, para 34(iv) and 69(xiii) |
| Business continuity commitments (`business_continuity`) | all | Outsourcing Directions 2025, para 33-34 and 68-69 |
| Termination rights and support for an orderly exit (`termination_exit`) | all | Outsourcing Directions 2025, para 43 and 79-83 |
| Provider reports cyber incidents without undue delay, in time for the 6-hour report to RBI (`incident_reporting`) | it | Outsourcing Directions 2025, para 56 |
| Data stored only in India, as the rules that apply to it require (`data_in_india`) | it | Outsourcing Directions 2025, para 69(vi) |

| Review | Applies to | How often | Reference |
| --- | --- | --- | --- |
| Provider's financial and operational condition reviewed | financial | every 12 months | Outsourcing Directions 2025, para 38 |
| Provider reviewed (the rule leaves the interval to your risk assessment) | it | every 12 months (suggested) | Outsourcing Directions 2025, para 75 |

May not be outsourced: Core management functions, including internal audit, the compliance function and decisions such as sanctioning loans or determining KYC compliance (Outsourcing Directions 2025, para 15).

Turn on cert_in as well: RBI's report does not replace CERT-In's. The platform does not file on DAKSH; it keeps the clock, gathers the facts and records the reference you enter.

## Breach and incident duties

| Recipient | Duty | Reference | Due | When |
| --- | --- | --- | --- | --- |
| `rbi` | Report the cyber incident to RBI on the DAKSH platform within 6 hours of detection. If a service provider was attacked, the 6 hours run from the provider's detection | Cyber Directions 2026, para 182; Outsourcing Directions 2025, para 56 | 6 hours from detection | cyber incident |
| `rbi_outsourcing` | Tell RBI immediately about the security breach or leak of confidential customer information at the service provider | Outsourcing Directions 2025, para 28 and 64(3) | immediately | involves processor |

## Sources

- <https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13643>
- Reserve Bank of India (Commercial Banks – Cybersecurity, Technology: Risk, Resilience and Assurance Framework) Directions, 2026, RBI/DoS/2026-27/410 of 31 July 2026
- <https://rbidocs.rbi.org.in/rdocs/notification/PDFs/171MD.PDF>
- Reserve Bank of India (Commercial Banks – Managing Risks in Outsourcing) Directions, 2025, RBI/DOR/2025-26/171 of 28 November 2025
- <https://rbidocs.rbi.org.in/rdocs/notification/PDFs/169MD.pdf>
- Reserve Bank of India (Commercial Banks – Know Your Customer) Directions, 2025, RBI/DOR/2025-26/169 of 28 November 2025, updated to 27 November 2026
