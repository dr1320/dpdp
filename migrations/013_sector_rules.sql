-- 013_sector_rules.sql: RBI and IRDAI duties. Dates that start a statutory retention period, and the outsourcing register.

-- ------------------------------------------------------------------ retention
-- When the relationship ended, the last transaction, a claim settled... A mistaken date is voided, never edited.
CREATE TABLE lifecycle.retention_events (
  event_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES core.tenants,
  principal_token text NOT NULL,
  event           text NOT NULL CHECK (event IN ('relationship_ended','last_transaction','policies_ended','claim_settled')),
  occurred_on     date NOT NULL,
  amount_inr      numeric(16,2) CHECK (amount_inr >= 0),    -- settled claims: the amount decides the period
  reference       text,
  recorded_by     text NOT NULL,
  recorded_at     timestamptz NOT NULL DEFAULT now(),
  voided_at       timestamptz,
  voided_by       text,
  void_reason     text
);
CREATE INDEX ON lifecycle.retention_events (tenant_id, principal_token) WHERE voided_at IS NULL;

-- The tenant's own data-category names for a pack's retention rule. Without a row, the pack's names apply.
CREATE TABLE lifecycle.statutory_categories (
  tenant_id       uuid NOT NULL REFERENCES core.tenants,
  regime          text NOT NULL,
  rule_id         text NOT NULL,
  data_categories text[] NOT NULL CHECK (cardinality(data_categories) > 0),
  updated_by      text NOT NULL,
  updated_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, regime, rule_id)
);

-- ------------------------------------------------------------------ outsourcing register
CREATE TABLE vendor.outsourcing (
  arrangement_id  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES core.tenants,
  code            text NOT NULL,
  processor_id    uuid NOT NULL REFERENCES vendor.processors,
  activity        text NOT NULL,
  kind            text NOT NULL CHECK (kind IN ('it','financial','other')),
  material        boolean NOT NULL,
  materiality_reason text NOT NULL,
  started_on      date NOT NULL,
  ends_on         date,
  contract_ref    text,
  clauses         text[] NOT NULL DEFAULT '{}',
  subcontractors  text[] NOT NULL DEFAULT '{}',
  data_locations  text[] NOT NULL DEFAULT '{IN}',
  exit_plan_ref   text,
  approved_by     text,
  approved_on     date,
  ended_on        date,
  created_by      text NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, code)
);

-- Reviews, audits and exit tests of an arrangement. Append-only evidence.
CREATE TABLE vendor.outsourcing_reviews (
  review_id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES core.tenants,
  arrangement_id  uuid NOT NULL REFERENCES vendor.outsourcing,
  kind            text NOT NULL CHECK (kind IN ('review','audit','exit_test')),
  performed_on    date NOT NULL,
  summary         text NOT NULL,
  outcome         text NOT NULL CHECK (outcome IN ('ok','issues_found','failed')),
  evidence_ref    text,
  recorded_by     text NOT NULL,
  recorded_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON vendor.outsourcing_reviews (tenant_id, arrangement_id, kind, performed_on DESC);

SELECT core.enable_tenant_rls('lifecycle.retention_events');
SELECT core.enable_tenant_rls('lifecycle.statutory_categories');
SELECT core.enable_tenant_rls('vendor.outsourcing');
SELECT core.enable_tenant_rls('vendor.outsourcing_reviews');

GRANT SELECT, INSERT, UPDATE ON lifecycle.retention_events, lifecycle.statutory_categories, vendor.outsourcing TO dpdp_app;
GRANT SELECT, INSERT ON vendor.outsourcing_reviews TO dpdp_app;
GRANT SELECT ON lifecycle.retention_events, lifecycle.statutory_categories, vendor.outsourcing, vendor.outsourcing_reviews
  TO dpdp_auditor;
CREATE TRIGGER outsourcing_reviews_append_only BEFORE UPDATE OR DELETE ON vendor.outsourcing_reviews
  FOR EACH ROW EXECUTE FUNCTION core.forbid_mutation();
