#!/usr/bin/env bash
# Headless re-login helper for unified zakup.gov.kz SSO.
# Delegates to `zakup login`, which reads credentials from KeePassXC via memory
# files (no hardcoded paths, personal certificates, or plaintext passwords).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
P12="${ZAKUP_P12:-}"
HAS_P12_ARG=0

for arg in "$@"; do
    case "$arg" in
        --p12|--p12=*) HAS_P12_ARG=1 ;;
    esac
done

if [ "$HAS_P12_ARG" -eq 0 ]; then
    if [ -z "$P12" ]; then
        echo "Usage: $(basename "$0") --p12 /path/to/cert.p12 [--session egov] [--certificate-entry /eGov] [--portal-entry /zakup] [--account-type ENTREPRENEUR|INDIVIDUAL]" >&2
        echo "Or export ZAKUP_P12=/path/to/cert.p12 before running." >&2
        exit 2
    fi
    exec "$SCRIPT_DIR/zakup" login --p12 "$P12" "$@"
fi

exec "$SCRIPT_DIR/zakup" login "$@"
