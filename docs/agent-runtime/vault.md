# Vault

The vault stores the secrets an ixora instance needs when nobody is at a terminal:

- the passwords of stored IBM i connections, and the secrets of other stored connections and of agents' inline sources;
- the header values of toolkits (external MCP servers; kind `toolkit.header`, see [toolkits.md](../toolkits.md));
- the keys of model providers (kind `model.credential`, see [Model provider keys](#model-provider-keys));
- instance secrets, such as integration keys.

Values are encrypted in the API process with AES-256-GCM and stored in Postgres (`ixora.vault_secrets`). The key that decrypts them lives in a file, never in the database or the environment.

Choosing where the key lives, rotation and backup as operator procedures, and compromise response: [docs/auth/vault.md](../auth/vault.md).

## Threat model

| Threat | Control |
|---|---|
| A database dump or backup leaks | Rows are ciphertext. The key is not in the database |
| Someone with database write access (SQL injection, leaked database credentials) points a stored password at their own host, or swaps the pinned certificate for one they control | Each ciphertext is sealed with associated data: the row ID, owner, kind, name, and the fields that decide where the secret is sent (for a connection password: host, port, user and the pinned TLS fingerprint; for a toolkit header value: the toolkit ID, the header name and the URL; for a model provider key: the provider ID, its name and the URL the key goes to). The connections, toolkits and providers services decrypt with their own row's copy of those fields. Editing either copy, or moving a ciphertext to another row, makes decryption fail before anything is sent |
| A plaintext reaches a log line, a stored session or a trace | Values are `SecretStr` in memory. Every value the vault stores or reveals (4 characters or longer) is masked as `********` in every log record the process writes, until the secret is deleted. Stored sessions, runs and trace spans are never masked with a person's values, because a masked copy would confirm a member's guess; they mask only credential shapes, password syntax and the instance's own values of 20 characters or more. See [architecture.md](../architecture.md#redaction) |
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
- **Release compose file:** `/data/ixora-vault.key` in the `ixora-data` volume.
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

Losing the key file loses every stored secret, and nothing can recover them. The API does not boot while the vault holds secrets sealed with a missing key. Without a backup of the key file, the instance must be re-created with an empty database ([auth/vault.md → Backing up](../auth/vault.md#backing-up)).

## Vault or plain configuration

- A value goes in the vault when disclosing it grants access: passwords, API keys, tokens, private keys.
- Everything else stays plain configuration: host, port, user profile, model ID, URLs, JDBC options.
- Fields that decide where a secret is sent are plain columns and are also sealed into the secret's associated data. Changing a connection's pinned certificate stores its password again under the new pin.

## Model provider keys

A model provider's key (`ixora models providers add`, [config.md](../config.md#model-providers)) is a secret of kind `model.credential`:

- **Identity.** Instance scope (no owner), named by the provider ID.
- **Binding.** `{"provider": <id>, "name": <name>, "base_url": <effective URL>}`. The effective URL is the provider's `base_url` for an OpenAI-compatible provider, the fixed URL for `anthropic`, `openai` or `google`, and agno's URL for a custom provider. Every reveal rebuilds the binding from the provider row, so a row edited outside ixora to point at another host fails to decrypt.
- **Writes.** Add and update store the key in the same transaction as the provider row. A new URL needs the key again, which is sealed to the new URL. Remove deletes the key with the row.
- **Reveal purposes.** `model.build`: a model's client getter, with no principal, once per credential version per process. `provider.check`: `POST /model-providers/{name}/check`, with the caller as principal.
- `GET /secrets` lists only instance secrets, so provider keys never appear there.

## Instance secrets

Instance secrets are environment variables stored in the vault (kind `instance.env`, no owner), such as `PARALLEL_API_KEY` or `SLACK_TOKEN`. They let an admin configure a remote instance without shell access. Model provider keys are not instance secrets: add a model provider instead.

```bash
ixora secrets set PARALLEL_API_KEY     # prompts for the value (or --value-stdin)
ixora secrets list                     # names and timestamps, never values
ixora secrets remove PARALLEL_API_KEY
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
- Names that configure ixora are refused, so a stored secret cannot turn off authentication, widen CORS or redirect the database: every variable a `config/*.py` setting reads (`AUTH_RATE_LIMIT`, `CORS_ORIGINS`, `A2A_INTERFACE`, `RUNTIME_ENV`, `DATA_DIR`, `LOG_LEVEL`, `IAASSIST_*`, ...) except the credentials among them (`SLACK_TOKEN`, `PARALLEL_API_KEY`), and the prefixes `IXORA_`, `DB_`, `DATABASE_`, `AGNO_` (agno's own switches, such as `AGNO_DEBUG`), `LD_` and `PYTHON`. So are `JWT_VERIFICATION_KEY`, `JWT_JWKS_FILE`, `OS_SECURITY_KEY`, `AGENTOS_MCP_SIGNING_KEY` and `MCP_CONNECT_SECRET`, which agno would trust as authentication keys.
- Model provider settings are refused, with a pointer to `ixora models providers add <provider>`: `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_ORG_ID`, `OPENAI_PROJECT_ID`, `GOOGLE_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI` and `GOOGLE_GEMINI_BASE_URL`. A provider variable in the environment is therefore always the operator's.
- Variables that change where the API sends requests are refused: `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, `REQUESTS_CA_BUNDLE`, and `OLLAMA_API_KEY` (with a key, agno's `ollama:` models call ollama.com instead of `OLLAMA_HOST`). Set them in the instance environment.
- Every other name must end in `_KEY`, `_TOKEN`, `_SECRET` or `_PASSWORD`. The libraries the API loads read many other variables on their own (libpq's `PGHOSTADDR` moves the database connection, `SSLKEYLOGFILE` logs TLS secrets), and none of those is named like a credential.
- `PUT /secrets/{NAME}` answers a refused name with `422 invalid_secret_name`, and a value with a NUL character with `422 invalid_secret_value`. A refused name stored before the rule is skipped at boot with a warning, and so is a value the environment cannot hold.
