# Vault

The vault stores the secrets an ixora instance needs when nobody is at a terminal:

- the passwords of stored IBM i connections;
- the header values of toolkits (external MCP servers; kind `toolkit.header`, see [toolkits.md](../toolkits.md));
- instance secrets, such as model-provider API keys.

Values are encrypted in the API process with AES-256-GCM and stored in Postgres (`ixora.vault_secrets`). The key that decrypts them lives in a file, never in the database or the environment.

## Threat model

| Threat | Control |
|---|---|
| A database dump or backup leaks | Rows are ciphertext. The key is not in the database |
| Someone with database write access (SQL injection, leaked database credentials) points a stored password at their own host, or swaps the pinned certificate for one they control | Each ciphertext is sealed with associated data: the row ID, owner, kind, name, and the fields that decide where the secret is sent (for a connection password: host, port, user and the pinned TLS fingerprint; for a toolkit header value: the toolkit ID, the header name and the URL). The connections and toolkits services decrypt with their own row's copy of those fields. Editing either copy, or moving a ciphertext to another row, makes decryption fail before anything is sent |
| A plaintext reaches a log line | Values are `SecretStr` in memory. Every value the vault stores or reveals (4 characters or longer) is masked as `********` in every log record the process writes |
| Plaintext crosses into Postgres | Encryption runs in the API, not in pgcrypto, so neither keys nor plaintext appear in SQL, `pg_stat_activity` or database logs |
| Environment variables leak through `inspect` output, `/proc`, or child processes | The key is read from a mounted file, not an environment variable |
| A decrypt goes unnoticed | Every create, update, reveal, delete and rotation writes an `ixora.vault_audit` row: secret ID, action, principal, agent, run, purpose, outcome |

Out of scope: an attacker who can read the API process's memory or its key file. That attacker already holds everything the vault protects.

## The key file

`IXORA_VAULT_KEY_FILE` (default `/data/ixora-vault.key`) holds one base64url-encoded 32-byte key per line.

- The first line encrypts. Later lines only decrypt; they exist during a rotation.
- Each key is named by its key ID: the first 16 hex characters of its SHA-256. The ID is stored next to every ciphertext and is safe to log.

At boot the API checks the file against the database:

| File | Vault | Result |
|---|---|---|
| Missing | Empty | The API writes a new key file (mode 0600) and logs a warning to back it up |
| Missing | Holds secrets | The boot stops. The API never generates a key while secrets exist |
| Lacks a key ID a stored secret uses | Holds secrets | The boot stops and names the missing key ID |

Where the file lives:

- **Repo compose stack:** `/data/ixora-vault.key` in the `agentos-data` volume.
- **Stack installed by the ixora CLI:** `~/.ixora/secrets/<instance>.vault.key`, or `~/.ixora/secrets/shared.vault.key` for every instance under `IXORA_DB_ISOLATION=shared`. The CLI mounts it read-only at `/run/secrets/ixora-vault.key`. The file is mode 0644 inside the 0700 `~/.ixora/secrets` directory, because the API image runs as uid 61000 and must read it through the bind mount.
- **OpenShift:** mount a Secret as the file, and enable etcd encryption.

To create a key by hand:

```bash
python -m vault generate-key > ixora-vault.key && chmod 600 ixora-vault.key
```

If you bind-mount the file, make sure uid 61000 can read it.

## Rotation

1. Add a new key as the **first** line of the key file. Keep the old line below it.
2. Restart the API.
3. Re-encrypt every secret under the new key. Rotation is all or nothing. Either run it in the API container, or call `POST /vault/rotate` as an admin:

   ```bash
   docker compose exec agentos-api python -m vault rotate
   ```

4. Check that every row uses the new key with `python -m vault status` (or `GET /vault/status`).
5. Remove the old line and restart.

## Backup

A database dump does not contain the key, and the key file does not contain the data. Back them up separately.

Losing the key file loses every stored secret, and nothing can recover them. Remove and re-add each connection: `ixora connections update` decrypts the stored password first, so it cannot replace a lost one. Set each instance secret again.

## Vault or plain configuration

- A value goes in the vault when disclosing it grants access: passwords, API keys, tokens, private keys.
- Everything else stays plain configuration: host, port, user profile, model ID, URLs, JDBC options.
- Fields that decide where a secret is sent are plain columns and are also sealed into the secret's associated data. Changing a connection's pinned certificate stores its password again under the new pin.

## Instance secrets

Instance secrets are environment variables stored in the vault (kind `instance.env`, no owner), typically provider API keys such as `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `IBM_WATSONX_API_KEY`. They let an admin configure a remote instance without shell access.

```bash
ixora secrets set ANTHROPIC_API_KEY    # prompts for the value (or --value-stdin)
ixora secrets list                     # names and timestamps, never values
ixora secrets remove ANTHROPIC_API_KEY
```

The routes behind them are admin-only:

| Route | Does |
|---|---|
| `PUT /secrets/{NAME}` with `{"value": "…"}` | Store a secret (write-only) |
| `GET /secrets` | Names and timestamps, never values |
| `DELETE /secrets/{NAME}` | Remove a secret |

Rules:

- At boot, before any setting is read, each instance secret is exported as an environment variable when that variable is unset or empty. An explicit environment value always wins.
- Changes apply at the next restart.
- Names match `^[A-Z][A-Z0-9_]{1,63}$`.
- Names that configure ixora or its database (`IXORA_*`, `DB_*`, `DATABASE_*`) are refused, so a stored secret cannot turn off authentication or redirect the database. So are `JWT_VERIFICATION_KEY`, `JWT_JWKS_FILE` and `OS_SECURITY_KEY`, which agno would trust as authentication keys.
