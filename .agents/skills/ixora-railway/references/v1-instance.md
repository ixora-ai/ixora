# A v1 build on the Railway test service

What a v1 API needs that the deploy scripts do not set up. Background: `docs/agent-runtime/vault.md` (the vault), `auth/README.md` (sign-in), `docs/docker-guide.md` (the same steps on a Docker host).

## Persistent `/data`

The vault key file (`IXORA_VAULT_KEY_FILE`, default `/data/ixora-vault.key`) encrypts stored connection passwords and instance secrets, and the access-token signing keys derive from it. Railway rebuilds the container filesystem on every deploy. Without a volume, the first boot generates a key; once anyone stores a password, the next deploy refuses to boot with "Vault key file ... is missing but the vault holds N secret(s)".

Attach a volume at `/data` before anyone stores a connection, with the `ixora` service linked:

```bash
railway volume add --mount-path /data
```

The image runs as a non-root user. If the boot then says it cannot create the key file, set `RAILWAY_RUN_UID=0` on the service, which is Railway's fix for volume permissions. Keep a copy of the key file: a database restored without it decrypts nothing. The agent builder's tool YAML directory (`IXORA_USER_TOOLS_DIR`, default `/data/user_tools`) lives on the same volume.

## First admin

`IXORA_AUTH` defaults to `token`, so every request needs a credential. On a fresh database no one can sign in, and the boot log says so. Invite an admin inside the API container, then redeem the one-time code with the CLI:

```bash
railway ssh -s ixora -- python -m auth invite admin --role admin   # prints an ixc_ code, valid 72 h
ixora instances add --agentos-url https://<ixora-domain>/full --invite <code>
```

Drop `/full` when the service runs `app.main:app`. The same command recovers a locked-out admin: for an existing user it issues a reset code.

## IBM i and model providers

IBM i access comes from stored connections, never from variables. After signing in, add one with `ixora connections add`, then bind agents to it or make it the default (the use-ixora skill covers both). Model-provider keys work as Railway variables or as instance secrets (`ixora secrets set`). A stored secret is exported at boot, so it applies after the next restart, and a variable that is set wins over it.
