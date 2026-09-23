# Vault

The vault stores secrets an ixora instance needs when nobody is at a terminal: the
passwords of stored IBM i connections, and instance secrets such as model-provider API
keys. Values are encrypted in the application with AES-256-GCM and stored in Postgres
(`ixora.vault_secrets`). The key that decrypts them lives in a file, never in the
database or the environment.

## Threat model

| Threat | Control |
|---|---|
| A database dump or backup leaks | Rows are ciphertext. The key is not in the database. |
| Someone with database write access (SQL injection, leaked DB credentials) points a stored password at their own host, or swaps the pinned certificate for one they control | Each ciphertext is sealed with associated data: the row id, owner, kind, name, and the fields that decide where the secret is sent (for a connection password: host, port, user, and the pinned TLS fingerprint). The connections service reveals with its own row's copy of those fields, so editing either copy, or moving a ciphertext to another row, makes decryption fail before anything is sent. |
| A plaintext reaches a log line | Values are `SecretStr` in memory. Every value the vault stores or reveals (4 characters or longer) is masked (`********`) in every log record the process writes. |
| Plaintext crosses into Postgres | Encryption happens in the API process, not with pgcrypto, so neither keys nor plaintext appear in SQL, `pg_stat_activity`, or database logs. |
| Environment variables leak through `inspect` output, `/proc`, or child processes | The key is read from a mounted file, not an env var. |
| A decrypt goes unnoticed | Every create, update, reveal, delete, and rotation writes an `ixora.vault_audit` row: secret id, action, principal, agent, run, purpose, outcome. |

Out of scope: an attacker who can read the API process's memory or its key file. Such
an attacker already holds everything the vault protects.

## The key file

`IXORA_VAULT_KEY_FILE` (default `/data/ixora-vault.key`) holds one base64url-encoded
32-byte key per line. The first line encrypts. Later lines only decrypt; they exist
during a rotation. Each key is named by its key id, the first 16 hex characters of its
SHA-256, which is stored next to every ciphertext and is safe to log.

At boot the API checks the file against the database:

- File missing, vault empty: the API generates a key file (mode 0600) and logs a
  warning to back it up.
- File missing, vault not empty: the API refuses to start. It never generates a key
  while secrets exist.
- A stored secret uses a key id the file does not contain: the API refuses to start and
  names the missing key id.

The ixora CLI generates the file for laptop stacks at
`~/.ixora/secrets/<instance>.vault.key` and mounts it read-only. On OpenShift, mount a
Secret as the file (enable etcd encryption). To create a key by hand:

```bash
python -m vault generate-key > ixora-vault.key && chmod 600 ixora-vault.key
```

## Rotation

1. Add a new key as the **first** line of the key file. Keep the old line below it.
2. Restart the API.
3. Re-encrypt every secret under the new key: `python -m vault rotate` in the API
   container, or `POST /vault/rotate` as an admin. Rotation is all or nothing.
4. Check that every row uses the new key: `python -m vault status` (or
   `GET /vault/status`).
5. Remove the old line and restart.

## Backup

A database dump does not contain the key, and the key file does not contain the data.
Back them up separately. Losing the key file loses every stored secret. Nothing can
recover them, so connections have to be removed and added again (`update` first
decrypts the stored password, so it cannot replace a lost one) and instance
secrets set again.

## Vault or plain config

A value goes in the vault when disclosing it grants access: passwords, API keys,
tokens, private keys. Everything else stays plain configuration: host, port, user
profile, model id, URLs, JDBC options. Fields that decide where a secret is sent are
plain columns and are also sealed into the secret's associated data: changing a
connection's pinned certificate stores its password again under the new pin.

## Instance secrets

Instance secrets are environment variables stored in the vault (kind `instance.env`,
no owner), typically provider API keys: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
`WATSONX_APIKEY`. They let an admin configure a remote instance without shell access.

```
PUT    /secrets/{NAME}   {"value": "…"}   store (write-only, admin)
GET    /secrets                           names and timestamps, never values
DELETE /secrets/{NAME}
```

At boot, before any setting is read, each instance secret is exported as an
environment variable when that variable is unset or empty. An explicit environment
value always wins. Changes apply on the next restart. Names must match
`^[A-Z][A-Z0-9_]{1,63}$`. Names that configure ixora itself or its database
(`IXORA_*`, `DB_*`, `DATABASE_*`) are refused, so a stored secret cannot turn off
authentication or redirect the database.
