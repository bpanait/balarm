-- Initial schema. Timestamps are UTC ISO-8601 strings produced by timeutil.iso().

CREATE TABLE devices (
  id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  credential_hash TEXT NOT NULL,
  fcm_fid TEXT,
  fcm_token TEXT,
  app_version TEXT,
  os_version TEXT,
  device_model TEXT,
  registration_version INTEGER NOT NULL DEFAULT 0,
  registered_at TEXT,
  created_at TEXT NOT NULL,
  revoked_at TEXT
);

CREATE TABLE pairings (
  id TEXT PRIMARY KEY,
  device_a TEXT NOT NULL REFERENCES devices(id),
  device_b TEXT NOT NULL REFERENCES devices(id),
  status TEXT NOT NULL CHECK (status IN ('active', 'revoked')),
  created_at TEXT NOT NULL,
  revoked_at TEXT,
  CHECK (device_a < device_b)
);

CREATE UNIQUE INDEX pairings_one_active ON pairings(device_a, device_b) WHERE status = 'active';

CREATE TABLE alarms (
  id TEXT PRIMARY KEY,
  sender_id TEXT NOT NULL REFERENCES devices(id),
  recipient_id TEXT NOT NULL REFERENCES devices(id),
  idempotency_key TEXT NOT NULL,
  issued_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  duration_seconds INTEGER NOT NULL,
  status TEXT NOT NULL,
  fcm_message_name TEXT,
  submit_attempts INTEGER NOT NULL DEFAULT 0,
  submit_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (sender_id, idempotency_key)
);

CREATE INDEX alarms_recipient_created ON alarms(recipient_id, created_at);

CREATE TABLE alarm_events (
  alarm_id TEXT NOT NULL REFERENCES alarms(id),
  event_id TEXT NOT NULL,
  type TEXT NOT NULL,
  device_time TEXT,
  server_time TEXT NOT NULL,
  error_code TEXT,
  detail TEXT,
  PRIMARY KEY (alarm_id, event_id)
);
