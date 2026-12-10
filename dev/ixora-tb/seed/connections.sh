#!/bin/sh
# Create the demo connections (README, "Connections") through dev/ixora-tb/tb,
# once seed/identities.sh and seed/add_member_logins.sh have run:
#
#   shop_ro     postgres  instance, admin   login shop_ro
#   inventory   sqlite    instance, admin   /app/dev/ixora-tb/data/inventory.db
#   shop_rw     postgres  personal, alice   login shop, access read_write
#   my_shop     postgres  personal, bob     login shop_member
#   my_support  mysql     personal, bob     login support_member
#
# It can run again: a connection that exists is skipped. Each password comes
# from dev/ixora-tb/tb.env and reaches the CLI on stdin; the script prints none.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
tb="$here/../tb"
env_file="$here/../tb.env"

value() {
  found=$(grep "^$1=" "$env_file" | tail -n 1 | cut -d= -f2-)
  if [ -z "$found" ]; then
    echo "connections: set $1 in dev/ixora-tb/tb.env" >&2
    exit 1
  fi
  printf '%s' "$found"
}

# add <identity> <name> <password variable or -> <connections add options...>
add() {
  who=$1
  name=$2
  secret=$3
  shift 3
  if [ "$secret" = - ]; then
    out=$("$tb" "$who" connections add "$name" "$@" </dev/null 2>&1) && status=0 || status=$?
  else
    out=$(value "$secret" | "$tb" "$who" connections add "$name" "$@" --password-stdin 2>&1) &&
      status=0 || status=$?
  fi
  if [ "$status" -eq 0 ]; then
    echo "$who: added $name"
  elif printf '%s' "$out" | grep -q "connection named '$name'"; then
    # 409 connection_name_taken: the CLI prints the message, not the id.
    echo "$who: $name exists, skipped"
  else
    printf '%s\n' "$out" >&2
    exit "$status"
  fi
}

add admin shop_ro TB_SHOP_RO_PASSWORD --scope instance --type postgres \
  --database-url postgres://shop_ro@tb-demo-pg:5432/shop
add admin inventory - --scope instance --type sqlite \
  --database /app/dev/ixora-tb/data/inventory.db
add alice shop_rw TB_SHOP_PASSWORD --type postgres --access read_write \
  --database-url postgres://shop@tb-demo-pg:5432/shop
add bob my_shop TB_SHOP_MEMBER_PASSWORD --type postgres \
  --database-url postgres://shop_member@tb-demo-pg:5432/shop
add bob my_support TB_SUPPORT_MEMBER_PASSWORD --type mysql \
  --database-url mysql://support_member@tb-demo-mysql:3306/support
