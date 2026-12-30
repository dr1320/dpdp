# India: IRDAI rules for insurers (cyber security 2026, records 2025, outsourcing 2024)

Pack code: `irdai` · Jurisdiction: IN · Regulator: Insurance Regulatory and Development Authority of India (IRDAI) · Last checked against sources: **2026-12-30**

!!! note "Generated"
    This page is generated from `dpdp/regimes/irdai.json` by `scripts/gen_docs.py`. Edit the pack, not this page.

For insurers. The 10-year record rule and the cyber guidelines also reach intermediaries, whose other duties differ; use an override pack for them.

## People the rules require

| Role code | Role | Reference |
| --- | --- | --- |
| `ciso` | Chief Information Security Officer, not reporting to the head of IT † | Cyber Guidelines 2026 |

## Controls

| Control | Reference | Evidence activity | How often |
| --- | --- | --- | --- |
| Information Security Risk Management Committee met † | Cyber Guidelines 2026 | `irdai_risk_committee` | every 3 months |
| Vulnerability assessment and external penetration test of internet-facing systems by a CERT-In-empanelled auditor † | Cyber Guidelines 2026 | `irdai_vapt` | every 6 months |
| Annual information security audit report sent to IRDAI with the Board's comments (within 90 days of year end, or 30 days of the audit if earlier) † | Cyber Guidelines 2026 | `irdai_annual_audit` | every 12 months |
| Board-approved policy on maintaining records, with its implementation plan reviewed | Maintenance of Information Regulations 2025, reg. 10 | `irdai_records_policy` | every 12 months |
| Risk Management Committee reviewed the summary of material outsourcing risks | Master Circular on Operations 2024, clause 20 | `irdai_outsourcing_risk_review` | every 12 months |

## Records to keep

| Rule | Records | Reference | Kept for | Starts when | Data categories (default names) |
| --- | --- | --- | --- | --- | --- |
| `policy_records` | Policy and other insurance records | Maintenance of Information Regulations 2025, reg. 16 | 10 years | policies ended and last transaction, whichever is later | `policy_records`, `proposals`, `premiums`, `kyc`, `identity_documents`, `government_id`, `account_files`, `customer_correspondence` |
| `settled_claims` | Documents of settled claims, by claim amount | Maintenance of Information Regulations 2025, Schedule I, clause 8 | 3 years below Rs 100,000; 5 years below Rs 1,000,000; 7 years below Rs 2,000,000; 12 years from Rs 2,000,000 | claim settled | `claims` |
| `aml_identity` | Customer due diligence records, account files and business correspondence | AML/CFT Guidelines 2022, clause 19.5 | 5 years | relationship ended | `kyc`, `identity_documents`, `government_id`, `account_files`, `customer_correspondence` |
| `aml_transactions` | Records of transactions | AML/CFT Guidelines 2022, clause 19.1 | 5 years | last transaction | `transactions`, `payments`, `loan_accounts` |

## Outsourcing

Register: Master Circular on Operations 2024, clause 19.

| Contract clause | Applies to | Reference |
| --- | --- | --- |
| Legally binding written contract (`written_agreement`) | all | Master Circular on Operations 2024, clause 18.2 |
| Access for the insurer and its auditors to data, systems, premises and records (`audit_rights`) | all | Master Circular on Operations 2024, clause 18.7 |
| The same access for IRDAI (`regulator_access`) | all | Master Circular on Operations 2024, clause 18.7 |
| Insurer and customer data protected from unauthorised disclosure (`confidentiality`) | all | Master Circular on Operations 2024, clause 18.4 |
| Continuity and disaster recovery, with periodic backup tests (`business_continuity`) | all | Master Circular on Operations 2024, clause 18.3 |
| Termination provisions and an exit strategy (`termination_exit`) | all | Master Circular on Operations 2024, clause 18.8 |

May not be outsourced: Investment functions and NAV calculation, AML/KYC compliance (third-party KYC verification is allowed), product design, actuarial and enterprise risk functions, underwriting and claims decisions, and grievance decisions (Master Circular on Operations 2024, clause 21).

Turn on cert_in as well: the CERT-In report comes first and IRDAI gets a copy. Claims still open, repudiated or in dispute have no settlement date: place a legal hold on those.

## Breach and incident duties

| Recipient | Duty | Reference | Due | When |
| --- | --- | --- | --- | --- |
| `irdai` | Send IRDAI a copy of the incident report made to CERT-In, within the same 6 hours † | Cyber Guidelines 2026 | 6 hours | cyber incident |

† Checked against published summaries, not the regulator's own text. Have counsel confirm it before you rely on it.

## Sources

- Information and Cyber Security Guidelines, 2026, IRDAI/GA&HR/CIR/MISC/51/4/2026 of 6 April 2026 (read only through published summaries, below)
- <https://www.bitscore.in/resources/irdai-cyber-security-guidelines-2026>
- <https://bravewall.com/insights/irdai-cyber-security-guidelines-evidence>
- <https://financialservices.gov.in/beta/sites/default/files/2025-09/1-IRDAI-Maintenance-of-Information-by-the-Regulated-Entities-and-Sharing.pdf>
- IRDAI (Maintenance of Information by the Regulated Entities and Sharing of Information by the Authority) Regulations, 2025
- <https://taxguru.in/corporate-law/irdai-master-circular-operations-allied-matters-insurers.html>
- Master Circular on Operations and Allied Matters of Insurers, IRDAI/PPGR/CIR/MISC/97/06/2024 of 19 June 2024 (read as reproduced by TaxGuru)
- Master Guidelines on AML/CFT, 2022, IRDAI/IID/GDL/MISC/160/8/2022 of 1 August 2022, clause 19
