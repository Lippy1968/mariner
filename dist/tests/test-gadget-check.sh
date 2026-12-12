#!/bin/bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
sandbox="$(mktemp -d)"
trap 'rm -rf "$sandbox"' EXIT
export LOG="$sandbox/calls"
export PATH="$sandbox:$PATH"
cat > "$sandbox/mountpoint" <<'EOF'
#!/bin/bash
[[ "$CASE" == mounted ]]
EOF
cat > "$sandbox/losetup" <<'EOF'
#!/bin/bash
if [[ "$CASE" == busy ]]; then
    echo "/dev/loop1: [0000]:1 (/piusb.bin)"
elif [[ "$CASE" == loop_error ]]; then
    exit 1
fi
EOF
cat > "$sandbox/fsck.fat" <<'EOF'
#!/bin/bash
printf "%s\n" "$1" >> "$LOG"
case "$CASE:$1" in
    clean:-n) exit 0 ;;
    repair:-a) exit 1 ;; # dosfsck can return 1 when it finds repairable errors
    repair:-n) [[ $(wc -l < "$LOG") -ge 3 ]] && exit 0 || exit 1 ;;
    broken:-n) exit 1 ;;
    broken:-a) exit 1 ;;
    unreadable:-n) exit 2 ;;
    *) exit 99 ;;
esac
EOF
chmod +x "$sandbox"/{mountpoint,losetup,fsck.fat}
if [[ -d /sys/module/g_mass_storage ]]; then
    echo "Run this offline test on a host without g_mass_storage loaded."
    exit 77
fi
check() {
    export CASE="$1"
    local expected="$2" calls="$3" result=0
    : > "$LOG"
    bash "$root/dist/scripts/gadget-check" >/dev/null 2>&1 || result=$?
    if [[ "$result" != "$expected" || "$(paste -sd, "$LOG")" != "$calls" ]]; then
        echo "FAIL: $CASE status=$result calls=$(paste -sd, "$LOG")" >&2
        exit 1
    fi
    echo "PASS: $CASE"
}
check clean 0 "-n"
check repair 0 "-n,-a,-n"
check broken 1 "-n,-a,-n"
check unreadable 1 "-n"
check mounted 0 ""
check busy 1 ""
check loop_error 1 ""
