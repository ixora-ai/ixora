#!/bin/bash

############################################################################
#
#    Agno Requirements Generator
#
#    Usage:
#      ./scripts/generate_requirements.sh           # Generate
#      ./scripts/generate_requirements.sh upgrade   # Generate with upgrade
#
############################################################################

set -e

CURR_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "${CURR_DIR}")"
# The Python of the image (Dockerfile: python:3.12). Resolving for whatever
# interpreter uv finds drops dependencies gated on the version, such as
# a2a-sdk's culsans (python < 3.13).
PYTHON_VERSION="3.12"

# --universal keeps the platform markers of the dependencies. Without it the
# file lists what the machine that ran this script needs, and the ppc64le image
# compiles hf-xet (Rust, under emulation) that huggingface-hub asks for only on
# x86 and ARM.

# Colors
ORANGE='\033[38;5;208m'
DIM='\033[2m'
BOLD='\033[1m'
NC='\033[0m'

echo ""
echo -e "    ${ORANGE}▸${NC} ${BOLD}Generating requirements.txt${NC}"
echo ""

if [[ "$1" = "upgrade" ]]; then
    echo -e "    ${DIM}Mode: upgrade${NC}"
    echo -e "    ${DIM}> uv pip compile pyproject.toml --python-version ${PYTHON_VERSION} --universal --no-cache --upgrade -o requirements.txt${NC}"
    echo ""
    UV_CUSTOM_COMPILE_COMMAND="./scripts/generate_requirements.sh upgrade" \
        uv pip compile ${REPO_ROOT}/pyproject.toml --python-version ${PYTHON_VERSION} --universal --no-cache --upgrade -o ${REPO_ROOT}/requirements.txt
else
    echo -e "    ${DIM}Mode: standard${NC}"
    echo -e "    ${DIM}> uv pip compile pyproject.toml --python-version ${PYTHON_VERSION} --universal --no-cache -o requirements.txt${NC}"
    echo ""
    UV_CUSTOM_COMPILE_COMMAND="./scripts/generate_requirements.sh" \
        uv pip compile ${REPO_ROOT}/pyproject.toml --python-version ${PYTHON_VERSION} --universal --no-cache -o ${REPO_ROOT}/requirements.txt
fi

############################################################################
# Sync requirements-heavy.txt versions from generated requirements.txt
############################################################################

HEAVY_FILE="${REPO_ROOT}/requirements-heavy.txt"

if [[ -f "$HEAVY_FILE" ]]; then
    echo -e "    ${ORANGE}▸${NC} ${BOLD}Checking requirements-heavy.txt${NC}"
    echo ""

    DRIFT=0
    UPDATED=0

    while IFS= read -r line; do
        # Skip blank lines and comments
        [[ -z "$line" || "$line" == \#* ]] && continue

        # Parse package==version
        pkg="${line%%==*}"
        heavy_ver="${line#*==}"
        pkg_lower="$(echo "$pkg" | tr '[:upper:]' '[:lower:]')"

        # Find the matching line in requirements.txt (case-insensitive, pinned)
        req_line=$(grep -i "^${pkg_lower}==" "${REPO_ROOT}/requirements.txt" || true)

        if [[ -z "$req_line" ]]; then
            echo -e "    ${DIM}⚠  ${pkg} not found in requirements.txt (removed from deps?)${NC}"
            continue
        fi

        req_ver="${req_line#*==}"
        req_ver="${req_ver%% *}"  # without the platform marker

        if [[ "$heavy_ver" != "$req_ver" ]]; then
            echo -e "    ${ORANGE}↑${NC}  ${BOLD}${pkg}${NC}: ${DIM}${heavy_ver}${NC} → ${BOLD}${req_ver}${NC}"
            DRIFT=1
        fi
    done < "$HEAVY_FILE"

    if [[ "$DRIFT" -eq 1 ]]; then
        echo ""
        echo -e "    ${ORANGE}▸${NC} ${BOLD}Updating requirements-heavy.txt${NC}"

        # Rewrite the file with updated versions
        TMPFILE=$(mktemp)
        while IFS= read -r line; do
            if [[ -z "$line" || "$line" == \#* ]]; then
                echo "$line" >> "$TMPFILE"
                continue
            fi

            pkg="${line%%==*}"
            pkg_lower="$(echo "$pkg" | tr '[:upper:]' '[:lower:]')"
            req_line=$(grep -i "^${pkg_lower}==" "${REPO_ROOT}/requirements.txt" || true)

            if [[ -n "$req_line" ]]; then
                req_ver="${req_line#*==}"
                req_ver="${req_ver%% *}"
                echo "${pkg}==${req_ver}" >> "$TMPFILE"
                UPDATED=$((UPDATED + 1))
            else
                echo "$line" >> "$TMPFILE"
            fi
        done < "$HEAVY_FILE"

        mv "$TMPFILE" "$HEAVY_FILE"
        echo -e "    ${BOLD}Synced ${UPDATED} package(s)${NC}"
    else
        echo -e "    ${DIM}All versions match — no changes needed${NC}"
    fi

    echo ""
fi

echo -e "    ${BOLD}Done.${NC}"
echo ""