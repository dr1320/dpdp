-- 012_import_renotice.sql: bulk import of existing customers and their past consents, and re-notice campaigns
-- (DPDP s.5(2): people who consented before the Act applied must be given a notice as soon as reasonably practicable).

-- ------------------------------------------------------------------ bulk import
CREATE TABLE consent.imports (
  import_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id      uuid NOT NULL REFERENCES core.tenants,
  name           text NOT NULL,
  source_system  text NOT NULL,
  options        jsonb NOT NULL DEFAULT '{}',   -- column mapping, date format, defaults
  status         text NOT NULL DEFAULT 'open' CHECK (status IN ('open','running','completed','failed','cancelled')),
  created_by     text NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  started_by     text,
  started_at     timestamptz,
  finished_at    timestamptz
);

-- A file is uploaded in parts of a few thousand rows. Each part is checked on upload, held encrypted, applied by the
-- worker in one transaction with one audit entry, and its contents are deleted in that same transaction.
CREATE TABLE consent.import_parts (
  tenant_id      uuid NOT NULL REFERENCES core.tenants,
  import_id      uuid NOT NULL REFERENCES consent.imports,
  part_no        int  NOT NULL CHECK (part_no >= 1),
  first_line     int  NOT NULL,
  sha256         bytea NOT NULL,                -- of the uploaded bytes, so the source file can be matched later
  payload        bytea,                         -- AES-256-GCM with the tenant DEK; NULL once applied
  status         text NOT NULL DEFAULT 'uploaded' CHECK (status IN ('uploaded','applied','failed')),
  checked        jsonb NOT NULL,                -- counts found at upload
  result         jsonb,                         -- counts after applying
  merkle_root    bytea,                         -- over the ledger entries this part wrote
  audit_seq      bigint,                        -- the audit entry that fixes the root
  attempts       int NOT NULL DEFAULT 0,
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  error          text,
  applied_at     timestamptz,
  PRIMARY KEY (import_id, part_no)
);
CREATE INDEX import_parts_waiting ON consent.import_parts (tenant_id, next_attempt_at) WHERE status = 'uploaded';

-- Rows that were refused or need attention: line number and reason, never the value.
CREATE TABLE consent.import_issues (
  issue_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id      uuid NOT NULL REFERENCES core.tenants,
  import_id      uuid NOT NULL,
  part_no        int  NOT NULL,
  stage          text NOT NULL CHECK (stage IN ('check','apply')),
  line           int  NOT NULL,
  code           text NOT NULL,
  field          text,
  FOREIGN KEY (import_id, part_no) REFERENCES consent.import_parts ON DELETE CASCADE
);
CREATE INDEX ON consent.import_issues (import_id, part_no);

-- ------------------------------------------------------------------ re-notice campaigns
CREATE TABLE consent.campaigns (
  campaign_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id      uuid NOT NULL REFERENCES core.tenants,
  name           text NOT NULL,
  notice_version_id uuid NOT NULL REFERENCES consent.notice_versions,
  purpose_ids    uuid[] NOT NULL,
  audience       text NOT NULL CHECK (audience IN ('without_notice','older_notice','all_granted')),
  import_id      uuid REFERENCES consent.imports,
  channels       text[] NOT NULL,               -- in order of preference
  messages       jsonb NOT NULL DEFAULT '{}',   -- per-locale wording that replaces the built-in text
  no_response    text NOT NULL DEFAULT 'keep' CHECK (no_response IN ('keep','expire')),
  respond_days   int NOT NULL,
  reminder_days  int[] NOT NULL DEFAULT '{}',
  rate_per_hour  int NOT NULL,
  status         text NOT NULL DEFAULT 'draft'
                 CHECK (status IN ('draft','preparing','running','paused','completed','cancelled')),
  created_by     text NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  launched_by    text,
  launched_at    timestamptz,
  finished_at    timestamptz
);

CREATE TABLE consent.campaign_recipients (
  recipient_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id      uuid NOT NULL REFERENCES core.tenants,
  campaign_id    uuid NOT NULL REFERENCES consent.campaigns,
  principal_token text NOT NULL,
  status         text NOT NULL DEFAULT 'pending' CHECK (status IN
                 ('pending','queued','notified','unreachable','needs_guardian','settled')),
  channel        text,
  tried          text[] NOT NULL DEFAULT '{}',
  message_id     uuid,
  queued_at      timestamptz,
  notified_at    timestamptz,                   -- when the notice was first accepted for delivery
  notice_seq     bigint,                        -- audit entry whose Merkle root covers this notice
  reminders      int NOT NULL DEFAULT 0,
  opened_at      timestamptz,
  responded_at   timestamptz,
  response       text CHECK (response IN ('confirmed','withdrawn','partly_withdrawn')),
  lapsed_at      timestamptz,
  UNIQUE (campaign_id, principal_token)
);
CREATE INDEX ON consent.campaign_recipients (campaign_id, status, queued_at);
CREATE INDEX ON consent.campaign_recipients (tenant_id, principal_token);
CREATE INDEX ON consent.campaign_recipients (campaign_id, notice_seq);

SELECT core.enable_tenant_rls('consent.imports');
SELECT core.enable_tenant_rls('consent.import_parts');
SELECT core.enable_tenant_rls('consent.import_issues');
SELECT core.enable_tenant_rls('consent.campaigns');
SELECT core.enable_tenant_rls('consent.campaign_recipients');

GRANT SELECT, INSERT, UPDATE ON consent.imports, consent.import_parts, consent.import_issues, consent.campaigns,
  consent.campaign_recipients TO dpdp_app;
GRANT DELETE ON consent.import_issues TO dpdp_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA consent TO dpdp_app;
GRANT SELECT ON consent.imports, consent.import_issues, consent.campaigns, consent.campaign_recipients TO dpdp_auditor;
GRANT SELECT (tenant_id, import_id, part_no, first_line, sha256, status, checked, result, merkle_root, audit_seq,
              attempts, error, applied_at) ON consent.import_parts TO dpdp_auditor;

-- The queue drainer used to scan every message ever sent; campaigns make that table large.
CREATE INDEX messages_waiting ON notify.messages (tenant_id, created_at) WHERE status IN ('queued','failed');
