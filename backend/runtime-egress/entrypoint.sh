#!/bin/sh
set -eu

mode="${RUNTIME_EGRESS_MODE:-allowlist}"
case "$mode" in
    allowlist|open) ;;
    *)
        printf 'Invalid RUNTIME_EGRESS_MODE: %s\n' "$mode" >&2
        exit 1
        ;;
esac

allow_file=/tmp/allowed_domains
deny_file=/tmp/denied_domains
: > "$allow_file"
: > "$deny_file"

write_domains() {
    printf '%s\n' "$1" | tr ',' '\n' | while IFS= read -r domain; do
        normalized=$(printf '%s' "$domain" | tr '[:upper:]' '[:lower:]' | tr -d ' ')
        [ -n "$normalized" ] || continue
        printf '%s\n' "$normalized" | grep -Eq '^(\.?[a-z0-9]|\.?[a-z0-9][a-z0-9.-]*[a-z0-9])$' || {
            printf 'Invalid egress domain: %s\n' "$normalized" >&2
            exit 1
        }
        printf '%s\n' "$normalized" >> "$2"
    done
}

write_domains "${RUNTIME_EGRESS_DENYLIST:-}" "$deny_file"
[ -s "$deny_file" ] || printf '.invalid\n' > "$deny_file"
write_domains "${RUNTIME_EGRESS_ALLOWLIST:-}" "$allow_file"

if [ "$mode" = "allowlist" ]; then
    [ -s "$allow_file" ] || {
        printf 'RUNTIME_EGRESS_ALLOWLIST must not be empty\n' >&2
        exit 1
    }
    exec squid -N -f /etc/squid/squid.conf
fi

exec squid -N -f /etc/squid/squid-open.conf
