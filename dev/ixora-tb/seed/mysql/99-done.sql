-- Last init file. The compose health check passes only once this table exists,
-- so a dependent service never sees a half-seeded database. It lives in its
-- own database, which support_ro cannot read.
CREATE DATABASE seed;
CREATE TABLE seed.complete (done_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP);
INSERT INTO seed.complete () VALUES ();
