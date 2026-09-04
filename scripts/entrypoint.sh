#!/bin/bash

############################################################################
#
#    Agno Container Entrypoint
#
############################################################################

# Colors
ORANGE='\033[38;5;208m'
DIM='\033[2m'
BOLD='\033[1m'
NC='\033[0m'

echo ""
echo -e "${ORANGE}"
cat << 'BANNER'
     █████╗  ██████╗ ███╗   ██╗ ██████╗
    ██╔══██╗██╔════╝ ████╗  ██║██╔═══██╗
    ███████║██║  ███╗██╔██╗ ██║██║   ██║
    ██╔══██║██║   ██║██║╚██╗██║██║   ██║
    ██║  ██║╚██████╔╝██║ ╚████║╚██████╔╝
    ╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═══╝ ╚═════╝
BANNER
echo -e "${NC}"

# Opt-in boot diagnostic. Container logs reach a far wider audience than
# .env (log shippers, support bundles, anyone with `docker logs`), so values
# of secret-looking variables are masked (#257). Iterating exported names
# rather than piping `printenv` keeps multi-line secrets (PEM keys) masked
# on every line, not just the first.
if [[ "$PRINT_ENV_ON_LOAD" = true || "$PRINT_ENV_ON_LOAD" = True ]]; then
    echo -e "    ${DIM}Environment (values of *KEY*, *TOKEN*, *PASS*, *SECRET*, *URL* masked):${NC}"
    shopt -s nocasematch
    while IFS= read -r name; do
        case "$name" in
            *KEY*|*TOKEN*|*PASS*|*SECRET*|*URL*) printf '    %s=********\n' "$name" ;;
            *) printf '    %s=%s\n' "$name" "${!name}" ;;
        esac
    done < <(compgen -e | sort)
    shopt -u nocasematch
    echo ""
fi

if [[ "$WAIT_FOR_DB" = true || "$WAIT_FOR_DB" = True ]]; then
    echo -e "    ${DIM}Waiting for database at ${DB_HOST}:${DB_PORT}...${NC}"
    dockerize -wait tcp://$DB_HOST:$DB_PORT -timeout 300s
    echo -e "    ${BOLD}Database ready.${NC}"
    echo ""
fi

case "$1" in
    chill)
        echo -e "    ${DIM}Mode: chill${NC}"
        echo -e "    ${BOLD}Container running.${NC}"
        echo ""
        while true; do sleep 18000; done
        ;;
    *)
        echo -e "    ${DIM}> $@${NC}"
        echo ""
        exec "$@"
        ;;
esac