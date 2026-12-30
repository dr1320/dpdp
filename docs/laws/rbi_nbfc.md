# India: RBI rules for NBFCs in the middle layer and above (cyber security 2026, outsourcing 2025, KYC records 2025)

Pack code: `rbi_nbfc` · Jurisdiction: IN · Regulator: Reserve Bank of India (RBI) · Last checked against sources: **2026-12-30**

!!! note "Generated"
    This page is generated from `dpdp/regimes/rbi_nbfc.json` by `scripts/gen_docs.py`. Edit the pack, not this page.

For NBFCs in the middle, upper and top layers. Base-layer NBFCs with assets of Rs 500 crore or more also report incidents within 6 hours (Cyber Directions, para 28) but follow Chapter IV for controls, and the IT outsourcing chapter does not apply to them. Smaller base-layer NBFCs and core investment companies follow Chapter III. Use an override pack for those. Housing finance companies report incidents to NHB, not RBI.

## People the rules require

| Role code | Role | Reference |
| --- | --- | --- |
| `ciso` | Chief Information Security Officer | Cyber Directions 2026, para 82 |

## Controls

| Control | Reference | Evidence activity | How often |
| --- | --- | --- | --- |
| Board-approved technology and cyber security frameworks reviewed | Cyber Directions 2026, para 6 | `rbi_policy_review` | every 12 months |
| IT Strategy Committee met | Cyber Directions 2026, para 72 | `rbi_it_strategy_committee` | every 3 months |
| CISO's cyber risk and preparedness review presented to the Board or its committee | Cyber Directions 2026, para 82(7) | `rbi_ciso_review` | every 3 months |
| Risk management policy reviewed for IT risks | Cyber Directions 2026, para 94 | `rbi_risk_policy_review` | every 12 months |
| Vulnerability assessment of critical and customer-facing DMZ systems | Cyber Directions 2026, para 121 | `rbi_vulnerability_assessment` | every 6 months |
| Penetration test of critical and customer-facing DMZ systems | Cyber Directions 2026, para 121 | `rbi_penetration_test` | every 12 months |
| Disaster recovery drill for critical systems | Cyber Directions 2026, para 129 | `rbi_dr_drill` | every 6 months |
| Information systems audit policy reviewed by the Audit Committee | Cyber Directions 2026, para 150 | `rbi_audit_policy_review` | every 12 months |
| Cyber Crisis Management Plan in place and reviewed | Cyber Directions 2026, para 84 | `rbi_crisis_plan_review` | every 12 months (suggested) |
| Record of material outsourcing reviewed by the Board or Risk Management Committee | Outsourcing Directions 2025, para 36 | `rbi_outsourcing_board_review` | every 6 months |

## Records to keep

| Rule | Records | Reference | Kept for | Starts when | Data categories (default names) |
| --- | --- | --- | --- | --- | --- |
| `kyc_identity` | Customer identification records, account files and business correspondence | KYC Directions 2025, para 47(2) | 5 years | relationship ended | `kyc`, `identity_documents`, `government_id`, `account_files`, `customer_correspondence` |
| `transactions` | Records of transactions, domestic and international | KYC Directions 2025, para 47(1) | 5 years | last transaction | `transactions`, `payments`, `loan_accounts` |

## Outsourcing

Register: Outsourcing Directions 2025, para 36, 64(2) and 82.

| Contract clause | Applies to | Reference |
| --- | --- | --- |
| Written agreement, vetted by legal counsel (`written_agreement`) | all | Outsourcing Directions 2025, chapters III and IV |
| Right to audit the provider and its subcontractors (`audit_rights`) | all | Outsourcing Directions 2025, para 37 and 76 |
| RBI's right to inspect the provider and its records (`regulator_access`) | all | Outsourcing Directions 2025, chapters III and IV |
| Confidentiality and security of customer information, with liability for a breach (`confidentiality`) | all | Outsourcing Directions 2025, chapters III and IV |
| Prior approval before the provider subcontracts (`subcontracting_consent`) | all | Outsourcing Directions 2025, chapters III and IV |
| Business continuity commitments (`business_continuity`) | all | Outsourcing Directions 2025, chapters III and IV |
| Termination rights and support for an orderly exit (`termination_exit`) | all | Outsourcing Directions 2025, para 41-43 and 84-88 |
| Provider reports cyber incidents without undue delay, in time for the 6-hour report to RBI (`incident_reporting`) | it | Outsourcing Directions 2025, para 61 |
| Data stored only in India, as the rules that apply to it require (`data_in_india`) | it | Outsourcing Directions 2025, para 74(vi) |

| Review | Applies to | How often | Reference |
| --- | --- | --- | --- |
| Provider's financial and operational condition reviewed | financial | every 12 months | Outsourcing Directions 2025, para 38 |
| Provider reviewed (the rule leaves the interval to your risk assessment) | it | every 12 months (suggested) | Outsourcing Directions 2025, para 80 |

May not be outsourced: Core management functions, including internal audit, the compliance function and decisions such as sanctioning loans or determining KYC compliance (Outsourcing Directions 2025, para 15).

Turn on cert_in as well: RBI's report does not replace CERT-In's. The platform does not file on DAKSH; it keeps the clock, gathers the facts and records the reference you enter.

## Breach and incident duties

| Recipient | Duty | Reference | Due | When |
| --- | --- | --- | --- | --- |
| `rbi` | Report the cyber incident to RBI on the DAKSH platform within 6 hours of detection. If a service provider was attacked, the 6 hours run from the provider's detection | Cyber Directions 2026, para 141; Outsourcing Directions 2025, para 61 | 6 hours from detection | cyber incident |
| `rbi_outsourcing` | Tell RBI immediately about the security breach or leak of confidential customer information at the service provider | Outsourcing Directions 2025, para 28 and 69(iii) | immediately | involves processor |

## Sources

- <https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13592>
- Reserve Bank of India (Non-Banking Financial Companies – Cybersecurity, Technology: Risk, Resilience and Assurance Framework) Directions, 2026, RBI/DoS/2026-27/461 of 31 July 2026
- <https://taxguru.in/rbi/rbi-non-banking-financial-companies-managing-risks-outsourcing-directions-2025.html>
- Reserve Bank of India (Non-Banking Financial Companies – Managing Risks in Outsourcing) Directions, 2025, RBI/DOR/2025-26/363 of 28 November 2025 (read as reproduced by TaxGuru)
- <https://rbidocs.rbi.org.in/rdocs/notification/PDFs/361MD1E2F8EA063454AD5AFA1D02A1BA5ACA7.PDF>
- Reserve Bank of India (Non-Banking Financial Companies – Know Your Customer) Directions, 2025, RBI/DOR/2025-26/361 of 28 November 2025, updated to 29 December 2025
