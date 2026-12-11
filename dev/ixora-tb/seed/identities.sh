#!/bin/sh
# Create the demo identities on the ixora-tb stack (README, "Identities"):
# admin (admin), alice and bob (members), and the service account ci-runner
# (member), each registered as its own CLI instance tb-<identity> under
# $TB_SCRATCH/home. Run it from anywhere, with the stack up and sign-in on
# (IXORA_AUTH=token). It can run again: an identity that already signs in is
# skipped.
#
# The script prints no secret. Each password is generated here, kept in
# $TB_SCRATCH/creds/<identity>.password (mode 0600) and piped to the CLI;
# the service account's token goes straight to creds/ci-runner.token.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../../.." && pwd)
# shellcheck source-path=SCRIPTDIR source=cli.sh
. "$here/cli.sh"

compose() {
  docker compose -p ixora-tb -f "$repo/compose.yaml" \
    -f "$repo/dev/ixora-tb/compose.tb.yaml" \
    --env-file "$repo/dev/ixora-tb/tb.env" "$@"
}

umask 077
mkdir -p "$TB_SCRATCH/creds" "$TB_SCRATCH/home"

signs_in() {
  tb_cli -i "tb-$1" whoami >/dev/null 2>&1
}

new_password() {
  file="$TB_SCRATCH/creds/$1.password"
  if [ ! -s "$file" ]; then
    openssl rand -base64 18 >"$file"
  fi
  chmod 600 "$file"
}

# Redeem a one-time code (on stdin) as instance tb-<identity>, with its
# password from creds/.
redeem() {
  identity=$1
  code=$(cat)
  if tb_cli instances list -o json 2>/dev/null | grep -q "\"tb-$identity\""; then
    tb_cli instances remove "tb-$identity" >/dev/null 2>&1 || true
  fi
  printf '%s\n%s\n' "$code" "$(cat "$TB_SCRATCH/creds/$identity.password")" |
    tb_cli instances add --id "tb-$identity" --name "tb $identity" \
      --agentos-url "$TB_URL" --invite-stdin --password-stdin >/dev/null
}

# admin: the first admin, invited on the API container.
if signs_in admin; then
  echo "admin: signs in already, skipped"
else
  new_password admin
  compose exec -T agentos-api python -m auth invite admin --role admin 2>/dev/null |
    redeem admin
  echo "admin: created (instance tb-admin)"
fi

# alice and bob: members the admin invites. `users invite -o json` carries
# the code in its "code" field.
for member in alice bob; do
  if signs_in "$member"; then
    echo "$member: signs in already, skipped"
    continue
  fi
  new_password "$member"
  tb_cli -i tb-admin users invite "$member" --role member -o json |
    sed -n 's/.*"code": *"\([^"]*\)".*/\1/p' | redeem "$member"
  echo "$member: created (instance tb-$member)"
done

# ci-runner: a service account the admin mints. `sa create -o json` carries
# the token, shown once, in its "token" field. The member role holds write
# scopes, which a service account takes only with --allow-privileged.
if signs_in ci; then
  echo "ci-runner: signs in already, skipped"
else
  token="$TB_SCRATCH/creds/ci-runner.token"
  if [ ! -s "$token" ]; then
    tb_cli -i tb-admin sa create ci-runner --role member --allow-privileged -o json |
      sed -n 's/.*"token": *"\([^"]*\)".*/\1/p' >"$token"
  fi
  chmod 600 "$token"
  if tb_cli instances list -o json 2>/dev/null | grep -q '"tb-ci"'; then
    tb_cli instances remove tb-ci >/dev/null 2>&1 || true
  fi
  tb_cli instances add --id tb-ci --name "tb ci-runner" --agentos-url "$TB_URL" \
    --agentos-key-stdin <"$token" >/dev/null
  echo "ci-runner: created (instance tb-ci)"
fi

# Where each sign-in key is kept: in the scratch .env, or in the OS keyring
# (the CLI has no switch that turns the keyring off).
env_file="$TB_SCRATCH/home/.ixora/.env"
for identity in admin alice bob ci; do
  name=$(printf 'SYSTEM_TB_%s_AGENTOS_KEY' "$identity" | tr '[:lower:]' '[:upper:]')
  if [ -f "$env_file" ] && grep -q "^$name=ref+keyring://" "$env_file"; then
    echo "tb-$identity: key in the OS keyring as $name (ixora instances remove tb-$identity deletes it)"
  elif [ -f "$env_file" ] && grep -q "^$name=" "$env_file"; then
    echo "tb-$identity: key in $env_file"
  else
    echo "tb-$identity: no stored key found"
  fi
done
