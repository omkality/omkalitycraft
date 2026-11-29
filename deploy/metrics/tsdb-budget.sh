#!/bin/sh
set -eu

refuse() {
    printf 'Cannot start Prometheus: %s\n' "$1" >&2
    exit 1
}

budget_mib=${OMK_METRICS_TSDB_BUDGET_MIB-}
case "$budget_mib" in
    ''|0*|*[!0-9]*) refuse 'invalid TSDB budget in MiB' ;;
esac
[ "${#budget_mib}" -le 7 ] || refuse 'invalid TSDB budget in MiB'

# Require a filesystem root at /prometheus. In particular, a normal Docker
# volume or the directory left behind by a missing host mount cannot pass.
awk '
    $4 == "/" && $5 == "/prometheus" && $6 ~ /^rw(,|$)/ {
        for (i = 7; i < NF; i++) {
            if ($i == "-" && $(i+1) == "ext4") dedicated = 1
        }
    }
    index($5, "/prometheus/") == 1 { nested = 1 }
    END { exit !(dedicated && !nested) }
' /proc/self/mountinfo || refuse 'TSDB must mount a dedicated writable ext4 filesystem'

capacity_kib=$(df -Pk /prometheus | awk 'NR == 2 { print $2 }')
case "$capacity_kib" in
    ''|*[!0-9]*) refuse 'cannot determine TSDB filesystem capacity' ;;
esac
if [ "$capacity_kib" -le 0 ] || [ "$capacity_kib" -gt "$((budget_mib * 1024))" ]; then
    refuse 'TSDB filesystem exceeds the configured budget or has no capacity'
fi
[ -w /prometheus ] || refuse 'TSDB filesystem must be writable by Prometheus'

exec /bin/prometheus "$@"
