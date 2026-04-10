#!/bin/bash

############################################################################
#
#    Create Spring Cleaning GitHub Issues
#
#    Reads issue markdown files from this directory and creates
#    GitHub issues with the "spring cleaning" label.
#
#    Prerequisites:
#      - gh CLI installed and authenticated
#      - Token with `issues:write` scope on the target repo
#
#    Usage:
#      ./create_issues.sh                    # Create all issues
#      ./create_issues.sh --repo owner/repo  # Specify target repo
#
############################################################################

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="${1:---repo}"
REPO_ARG=""

# Parse --repo flag
if [[ "$1" == "--repo" && -n "$2" ]]; then
    REPO_ARG="--repo $2"
    shift 2
fi

# Colors
GREEN='\033[32m'
RED='\033[31m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m'

# Ensure label exists
echo -e "${BOLD}Ensuring 'spring cleaning' label exists...${NC}"
gh label create "spring cleaning" \
    --description "Infrastructure cleanup for production readiness" \
    --color "0E8A16" \
    $REPO_ARG 2>/dev/null || true

echo ""

# Create issues from markdown files
for file in "$SCRIPT_DIR"/0*.md; do
    filename=$(basename "$file")

    # Extract title from frontmatter
    title=$(sed -n 's/^title: "\(.*\)"/\1/p' "$file")

    # Extract body (everything after the second ---)
    body=$(awk '/^---$/{c++; next} c>=2' "$file")

    if [[ -z "$title" ]]; then
        echo -e "${RED}Skipping $filename: no title found${NC}"
        continue
    fi

    echo -e "${BOLD}[$filename]${NC} ${DIM}$title${NC}"

    if gh issue create \
        --title "$title" \
        --body "$body" \
        --label "spring cleaning" \
        $REPO_ARG; then
        echo -e "  ${GREEN}Created${NC}"
    else
        echo -e "  ${RED}Failed${NC}"
    fi
    echo ""
done

echo -e "${GREEN}${BOLD}Done.${NC}"
