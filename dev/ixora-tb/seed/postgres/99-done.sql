-- Last init file. The compose health check passes only once this table exists,
-- so a dependent service never sees a half-seeded database.
CREATE SCHEMA seed;
CREATE TABLE seed.complete (done_at timestamptz NOT NULL DEFAULT now());
INSERT INTO seed.complete DEFAULT VALUES;
