# Import and re-notice

Most of an established bank's, lender's or insurer's customers gave their consent years ago, on paper or in another system. This page covers bringing those customers and consents in, and then sending them the notice they are owed.

Under Section 5(2) of the DPDP Act, people who consented before the Act applied must be given a notice as soon as it is reasonably practicable. You may keep processing on the earlier consent until they withdraw it. Take legal advice on whether each old consent is good enough to rely on; the platform records what you have, not whether it is valid.

Code: `dpdp/modules/imports.py` and `dpdp/modules/campaigns.py`. Console page: **Import & re-notice**. Scope: `consent:admin` (auditors with `audit:read` can view).

![Imports, campaign review and new campaign in the console](../assets/screenshots/console-import-renotice.png)
*Imports, campaign review and new campaign in the console.*

## Before you start

1. Create the [purposes](consent.md#purposes) your old consents map to. The import refuses unknown purpose codes.
2. Export one CSV (UTF-8) with **one row per customer and purpose**. Customers with no consent on record can be included with an empty purpose.

| Field | Needed | Notes |
| --- | --- | --- |
| `principal_ref` | yes | Your customer ID, the same one your applications will send to `verify` |
| `purpose`, `status` | for a consent | `granted`, `denied` or `withdrawn`; `yes`/`no`, `Y`/`N`, `true`/`false` and `1`/`0` also work |
| `consented_at` | for a consent | A date, or a date and time. Without a time zone it is read as Indian time |
| `email`, `mobile` | no | Needed to reach the person in a campaign. Stored encrypted |
| `date_of_birth` | no | Finds children, whose consent needs a verified guardian |
| `locale` | no | The person's language, such as `ta-IN` |
| `captured_via`, `evidence_ref` | no | How consent was given, and a pointer to the proof (form number, scan ID). Never put personal data in the reference: it is kept after erasure |

Your columns can have any names; you match them to these fields when you upload.

## Importing

**In the console:** choose the file, match the columns, and click *Upload and check*. The browser sends the file in parts, so size is not a problem. Read the result, then click *Start import*.

**From a server**, for very large files or a scheduled job:

```bash
export DPDP_API_KEY=...
python scripts/import_consents.py customers.csv --platform https://privacy.example.in --source "Core banking" \
  --map CIF=principal_ref --map CONSENT_DT=consented_at --date-format dd/mm/yyyy
python scripts/import_consents.py --platform https://privacy.example.in --start <import id>
```

Nothing reaches the ledger until the import is started. The ledger is append-only, so a started import can't be undone, only superseded by later decisions. Rejected rows are listed by line number and reason, never with the value, and are left out.

### What an import will not do

- **Bring back a consent someone refused or withdrew on this platform.** If the file has a later date than the refusal, the row is listed as `refused_or_withdrawn_here`; if it is older, it counts as already up to date.
- **Depend on row order.** The latest decision for each person and purpose wins. On the same date, a refusal or withdrawal beats a grant. Importing the same file twice changes nothing.
- **Overwrite contact details** already on file. It only fills gaps.
- **Record a child's consent.** The child is added, and the row is listed as `guardian_consent_needed`.
- **Flood your other systems.** They receive one `consent.import.completed` event, not one per customer. The exception is an import that ends a consent currently in force: that sends the normal `consent.withdrawn` event and tracks acknowledgements.

Two things to know:

- Inactivity clocks for [retention](lifecycle.md) start on the day of the import, not at the customer's last visit.
- An erased customer can't be recognised if an old export is imported later, because erasure removes every link to them. Always import a fresh export.

### Proof

Each part of up to 5,000 rows writes one audit entry holding the SHA-256 of the uploaded part and a Merkle root over every ledger entry it created, including the evidence reference. *Check proof* (`GET /v1/imports/{id}/verify`) recomputes the ledger entries and roots. Each imported consent also has its own hash-chained ledger entry, with source `import`.

Uploaded rows are held encrypted and deleted as each part is applied. An import that is never started is cancelled and its rows deleted after 14 days (`DPDP_IMPORT_STAGING_DAYS`).

## Re-notice campaigns

A campaign sends a published [notice](consent.md#notices) to the people it concerns. Each person gets a personal link to read it and keep or withdraw each consent, without signing in.

![The page behind the personal link](../assets/screenshots/portal-notice-link.png)
*The page behind the personal link.*

1. **Draft** the campaign: the notice, who gets it, the channels in order, how long people have to answer, reminders and an hourly limit.
2. **Review**: how many people can be reached, by which channel and language, and the message as it will read. Nothing has been sent yet.
3. **Launch.** The worker sends within the hourly limit, tries the next channel when one fails, and sends reminders. Breach and erasure notices always go first.
4. **Follow** who has been told, opened, kept, withdrawn or not been reached. Download the list of people not reached and tell them by post or at a branch.

| Who gets it | People whose current consent |
| --- | --- |
| `without_notice` | has no recorded notice, such as an imported one |
| `older_notice` | was given against a different version of the notice |
| `all_granted` | is in force, whatever the notice |

| If someone does not answer | |
| --- | --- |
| `keep` (default) | Their consent stays, as Section 5(2) allows |
| `expire` | Their consent ends when their time is up. Use this when the old consent is too weak to rely on. It applies only to people who were actually sent the notice, and never to essential purposes |

Each person's time to answer runs from the day *they* were notified, so a slow send is fair to everyone.

Keeping a consent records it afresh against the notice just shown, with source `direct`. Withdrawing takes the same path as any other [withdrawal](consent.md#withdrawal). Choices made in the portal or your own apps count too: those people get no reminder, and their consent does not expire.

### Wording and languages

The itemised part of each message comes from your published notice in the person's language. The sentences around it are built in for English and Hindi (have the Hindi reviewed). For other languages supply your own under `messages`, for example:

```json
{"messages": {"ta-IN": {"subject": "...", "body": "... {items} ... {link}", "sms": "... {link}"}}}
```

Placeholders: `{org}`, `{items}`, `{link}`, `{respond_by}`, `{rights_url}`, `{board_url}`, `{dpo_email}`. Without your own wording, other languages get English sentences around the translated items.

SMS in India needs DLT registration. Put the registered text in `sms`, and map the templates `renotice` and `renotice_reminder` in `DPDP_SMS_DLT_TEMPLATES`.

### Links

Links are signed, work for a year, and are created at the moment of sending, so they are not stored in the database. The secret part comes after a `#`, which browsers do not send to servers, so it does not end up in access logs either. Anyone holding a link can see which uses that person agreed to and change them, but sees no name, contact detail or account data. Opening a link changes no consent.

### Proof

Every batch of notices sent writes one audit entry with a Merkle root over who was notified, when, by which channel and with which notice. `GET /v1/renotice-campaigns/{id}/verify` recomputes it, and `GET /v1/consent/history` lists the notices one person was sent. "Notified" means your mail server or SMS gateway accepted the message; the platform does not read bounce mail.
