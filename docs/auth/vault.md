# Vault strategies

This page covers the operator's decisions about the vault: where the key file lives, how to rotate it, what to back up, and what to do when the key is lost or exposed. For the encryption format (AES-256-GCM, associated data) and the threat model, see [agent-runtime/vault.md](../agent-runtime/vault.md).

## What the vault stores

The vault holds these kinds of secret in `ixora.vault_secrets`:

| Kind | Owner | Name | Bound fields | How it enters |
|---|---|---|---|---|
| `connection.password` | The connection's owner | The connection id | `host`, `port`, `user`, `tls_fingerprint` | `ixora connections add`; `ixora connections update` with a new password or a new certificate |
| `connection.secret` | The connection's owner | `<connection id>/<NAME>`, one per `${NAME}` reference in a Toolbox connection's document | `connection` (the id), `document` (a digest of the document) | `ixora connections add`; `ixora connections update` with `--secret` or a new document |
| `agent.source.secret` | The agent's latest applier | `<agent id>/<NAME>`, one per secret of the agent's inline sources | None | `ixora agents apply` |
| `toolkit.header` | The toolkit's owner | `<toolkit id>/<lowercase header name>` | `toolkit`, `header`, `url` | `ixora toolkits add` or `ixora toolkits update` with `--header <name>` or `--header-stdin` ([toolkits.md](../toolkits.md)) |
| `model.credential` | Instance (no owner) | The provider id | `provider`, `name`, `base_url` (the effective URL) | `ixora models providers add`; `ixora models providers update <name> --new-api-key` |
| `instance.env` | Instance (no owner) | The environment variable name | None | `ixora secrets set NAME` |

Binding: the connections, toolkits and providers services rebuild the bound fields from their own row on every reveal. If someone edits the row in SQL, the secret fails to decrypt and is never sent to the new host. The connections, providers and toolkits routes answer `409 credential_unreadable`; the last row of the table in [What boot does with the key](#what-boot-does-with-the-key) lists how tool calls, runs and model calls fail.

## What the key file is

- The file holds one key per line. Each key is 32 bytes, base64url-encoded. Standard base64 is accepted too (for example `openssl rand -base64 32`), with or without padding. Blank lines are ignored. The file must be ASCII.
- Line 1 is the active key and encrypts every new value. Every line can decrypt.
- Each key has a key id: the first 16 hex characters of its SHA-256. The id is stored beside every ciphertext and is safe to log.
- The same keyring also provides the HS256 JWT signing keys, one HKDF-SHA256 derivation per line (`auth/issuer.py`). The first line's derived key signs, and every line's derived key verifies. There is no separate JWT secret.
- The key is read only from the file at `IXORA_VAULT_KEY_FILE` (default `/data/ixora-vault.key`), never from an environment variable or the database. The API has no KMS or external secret-manager integration.

To create a key line by hand:

```bash
python -m vault generate-key
```

## Choosing where the key lives

Pick the strategy that matches how the API is deployed: (a) for the repo compose stack and the release compose file, (b) for Kubernetes or OpenShift. The API image runs as uid/gid 61000, so the key file must be readable by that uid.

| | (a) API-generated file in a persistent volume | (b) Orchestrator secret mounted as the file |
|---|---|---|
| Used by | The repo `compose.yaml` and the release `compose.yaml` | Kubernetes or OpenShift (guidance only; this repo ships no chart) |
| Path in the container | `/data/ixora-vault.key` in the data volume (`agentos-data` in the repo file, `ixora-data` in the release file) | Any path you set in `IXORA_VAULT_KEY_FILE` |
| Who creates the key | The API, on first boot, while the vault is empty | You, before the first boot. The API cannot write into a read-only Secret mount |
| Where backups must capture it | The data volume, or a copy of the file | The Secret object, with etcd encryption enabled |
| File mode | 0600, owned by the API user | Set by the Secret volume's `defaultMode` |
| uid requirement | The volume must be writable by uid 61000 | The mounted file must be readable by the container's uid |

## What boot does with the key

The boot checks the key file against `ixora.vault_secrets` (`vault/boot.py`):

| Situation | Result |
|---|---|
| File missing, vault empty | The API writes a new key file (mode 0600) and logs a warning to back it up |
| File missing, vault holds secrets | The boot stops (`VaultUnavailable`). The API never generates a key while secrets exist |
| File missing and cannot be created | The boot stops. Set `IXORA_VAULT_KEY_FILE` to a writable path |
| A line is not a 32-byte key | The boot stops and names the line number |
| The keyring lacks a key id that stored rows use | The boot stops and lists the missing and present key ids. Restore the missing key as a later line |
| Wrong key file, vault empty | Not detected. There is nothing to check against |
| A row fails authentication (its key id is present) | The boot continues. That secret fails when it is revealed: `409 credential_unreadable` on the connections, providers and toolkits routes, a `RUNTIME_CONNECTION_UNAVAILABLE` envelope on a tool call, a run that goes on without the toolkit whose header fails, or `ModelAuthenticationError` on a model call. A provider key never falls back to the environment |

Each process loads the keyring once and caches it. An edit to the key file takes effect only after a restart.

Troubleshooting messages: [docker-guide.md, Boot stops at the vault](../docker-guide.md#boot-stops-at-the-vault).

## Instance secrets

An instance secret is an environment variable stored in the vault. Admins set it with `ixora secrets set NAME`, which calls `PUT /secrets/{NAME}`.

- First thing at boot, before the modules that capture settings load, each instance secret is exported into `os.environ`, but only when that variable is unset or empty. Settings are rebuilt afterwards, so they see the exported values. The environment always wins.
- Changes apply at the next restart.
- Names must match `^[A-Z][A-Z0-9_]{1,63}$`. A refused name returns `422 invalid_secret_name`. These names are refused:
  - the prefixes `IXORA_`, `DB_` and `DATABASE_`;
  - `JWT_VERIFICATION_KEY`, `JWT_JWKS_FILE`, `OS_SECURITY_KEY`, `AGENTOS_MCP_SIGNING_KEY` and `MCP_CONNECT_SECRET`;
  - model-provider settings (the SDK key and URL variables, `OPENAI_ORG_ID`, `OPENAI_PROJECT_ID`, and each custom provider's key variable). Add the provider with `ixora models providers add` instead;
  - `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, `REQUESTS_CA_BUNDLE` and `OLLAMA_API_KEY` (with a key, agno's `ollama:` models call ollama.com instead of `OLLAMA_HOST`). Set these in the instance environment;
  - every other name that does not end in `_KEY`, `_TOKEN`, `_SECRET` or `_PASSWORD`. An instance secret is a credential. Libraries the API loads read other variables on their own: `PGHOSTADDR` would move the database connection, and `SSLKEYLOGFILE` would write TLS secrets to a file.
- A value with a NUL character returns `422 invalid_secret_value`: an environment variable cannot hold it.
- At boot, a stored secret whose name is now refused is skipped with a warning. One that fails to decrypt, or that the environment cannot hold, is skipped with an error log line, and the boot continues. With no key file, nothing is exported, and the key-file check reports the problem later.
- `GET /secrets` lists only instance secrets, by name and timestamps. Connection passwords, toolkit headers and provider keys never appear there.

A value set in the API container's environment (for example in the compose `.env`) takes precedence over an instance secret of the same name.

## Rotating the key

1. Back up the current key file and a database dump ([Backing up](#backing-up)).
2. Generate a new line: `python -m vault generate-key`.
3. Put the new line first in the key file and keep the old line below it. Where to edit, by strategy:
   - (a) The file is in the data volume and belongs to the API user. This command does steps 2 and 3 in the container (the service is `api` in the release compose file):

     ```bash
     docker compose exec agentos-api sh -c 'umask 077; f="$IXORA_VAULT_KEY_FILE"; { python -m vault generate-key; cat "$f"; } > "$f.new" && mv "$f.new" "$f"'
     ```

   - (b) The Secret object. Update it, then let the pods pick up the new file.
4. Restart the API: `docker compose restart agentos-api` for the repo stack, `docker compose restart api` for the release compose file, or a rollout restart for (b). New values are now sealed under the new key.
5. Re-encrypt every secret under the new key. Run `python -m vault rotate` in the API container (`agentos-api` on the repo stack, `api` in the release compose file), or call `POST /vault/rotate` as an admin:

   ```bash
   docker compose exec agentos-api python -m vault rotate
   ```

6. Check that every row now uses the new key id: `python -m vault status` in the container, or `GET /vault/status`.
7. Remove the old line and restart the API. Keep a copy of the old line for as long as you keep backups sealed with it.

Rotation behaviour:

- Rotation runs in one transaction and is all or nothing. The first row that fails to decrypt aborts it, writes a `decrypt_failed` audit row, and nothing is re-encrypted. The route answers `409 rotation_failed`.
- A rotated row keeps its `updated_at` value.
- Each rotated row writes an audit row with action `rotate` and purpose `<old key id> -> <new key id>`.
- Step 7 also removes the old line's derived JWT verification key. JWTs signed before the restart in step 4 stop verifying; they live at most 15 minutes, so waiting 15 minutes after step 4 avoids this. When the CLI gets a 401 on a JWT, it drops the cached JWT and exchanges its sign-in key again. Sign-in keys are stored as hashes and do not depend on the vault key, so users run `ixora login` again only if that exchange fails.
- When several APIs share one database, they must all read the same key file. Restart all of them together in steps 4 and 7, and rotate only once.

## Backing up

- The database dump does not contain the key, and the key file does not contain the data. Back up both, and store them separately.
- Keep old key lines for as long as you keep backups sealed with them. Restoring such a backup needs those lines in the key file.
- `docker compose down -v` on the release compose file deletes the `ixora-data` volume, and the key with it.

Losing the key loses every secret, and nothing can recover it. While the vault holds rows sealed with a missing key, the API does not boot, and ixora has no command that discards those rows. Without a backup of the key file, the instance must be re-created with an empty database: on the release compose file, `docker compose down -v`, then the first run again ([config.md → Release compose](../config.md#release-compose)). Everything the database held is lost with it. Invite the users again, and add the connections, model providers, toolkits and instance secrets again.

## After a suspected key compromise

Rotation re-encrypts ciphertexts but does not change the secrets themselves. Older database backups can still be decrypted with the old key.

1. Rotate to a new key (see [Rotating the key](#rotating-the-key)).
2. Change the underlying database passwords, then update each connection with `ixora connections update <name> --password-stdin` (an IBM i connection) or `--secret <NAME>` (another type), and apply each agent with inline sources again with its new secrets.
3. Have each model provider issue a new key, then run `ixora models providers update <name> --new-api-key`.
4. Re-issue each toolkit header value at its source, then run `ixora toolkits update <name> --header <header>`.
5. Replace each instance secret at its source, then run `ixora secrets set NAME` and restart.

## Audit

- Every create, update, reveal, delete and rotate writes a row to `ixora.vault_audit`: `at`, `secret_id`, `action`, `principal`, `via` (`sa:<name>` or `__scheduler__`), `agent_id`, `run_id`, `purpose` and `outcome`.
- Reveal outcomes are `ok`, `not_found` and `decrypt_failed`.
- `secret_id` has no foreign key, so the trail outlives deleted secrets.
- No route or CLI command reads the table. Review it with SQL.

Reveal purposes:

| Purpose | When |
|---|---|
| `connection.check` | `ixora connections check` signs on again |
| `connection.update` | `ixora connections update` decrypts the current password before changing anything |
| `tool.call` | An agent tool call builds the connection's target (with `agent_id` and `run_id`). The target is cached per credential version in each process, so later calls do not reveal again |
| `explore` | `ixora explore` |
| `toolkit.header` | A run connects to a toolkit and sends its headers, or `ixora toolkits test` runs |
| `model.build` | A model client is built from a stored provider key (no principal) |
| `provider.check` | `POST /model-providers/{name}/check` |
| `user.remove` | A user is removed: header values of instance toolkits they added are revealed and re-sealed under the acting admin. The user's own secrets are deleted without a reveal; their `delete` audit rows carry this purpose too |
| `boot: export as environment variable` | An instance secret is exported at boot |

## Keeping secrets out of logs

- Every value of 4 characters or more that the vault stores or reveals is masked as `********` in every log record the process creates from then on (`vault/redact.py`). This covers the message, exception text and stack info, including loggers configured later.
- `PRINT_ENV_ON_LOAD=true` makes the entrypoint print the container environment, with the values of variables whose names contain `KEY`, `TOKEN`, `PASS`, `SECRET` or `URL` masked (case-insensitive). See [config.md](../config.md).
- Plaintext leaves the vault only as pydantic `SecretStr`.

## Related

- [authentication.md](authentication.md): sign-in keys and JWTs, whose signing keys derive from this keyring.
- [operations.md](operations.md): step-by-step procedures for connections, users and secrets.
- [reference.md](reference.md): the vault routes, scopes and error ids.
- [security-model.md](security-model.md): what the vault guarantees and its limits.
