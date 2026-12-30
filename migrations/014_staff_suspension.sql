-- 014: suspend a staff member, or end their sessions, without waiting for their access token to expire.
-- Tokens come from your identity provider, so removing someone there does not touch a token already issued.
ALTER TABLE core.staff
  ADD COLUMN suspended_at       timestamptz,
  ADD COLUMN suspended_by       text,
  ADD COLUMN tokens_valid_after timestamptz;   -- tokens issued before this are refused

-- A person can be suspended before they ever sign in, so "last seen" may be unknown.
ALTER TABLE core.staff ALTER COLUMN last_seen_at DROP NOT NULL;
