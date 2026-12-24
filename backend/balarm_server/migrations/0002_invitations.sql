-- M1 pairing: one-time, short-lived invitations. Only the SHA-256 of the code is stored.
-- inviter_id NULL means a setup invitation from the admin, for a phone's first enrollment.
-- An open invitation past expires_at is expired; that is computed, not stored.

CREATE TABLE invitations (
  id TEXT PRIMARY KEY,
  code_hash TEXT NOT NULL UNIQUE,
  inviter_id TEXT REFERENCES devices(id),
  status TEXT NOT NULL CHECK (status IN ('open', 'accepted', 'cancelled')),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  accepted_by TEXT REFERENCES devices(id),
  accepted_at TEXT,
  pairing_id TEXT REFERENCES pairings(id)
);

CREATE INDEX invitations_inviter_status ON invitations(inviter_id, status);
