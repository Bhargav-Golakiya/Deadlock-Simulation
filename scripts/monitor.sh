#!/usr/bin/env bash
# monitor.sh - System diagnostics and deadlock state snapshot.
#
# Usage:
#   bash scripts/monitor.sh [output-report-file]

set -euo pipefail

OUTPUT_FILE="${1:-oslab_report_$(date +%Y%m%d_%H%M%S).txt}"
SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

generate_report() {
    echo "=========================================="
    echo "       LINUX OS LAB MONITOR REPORT        "
    echo "       Generated: $(date)                 "
    echo "=========================================="
    echo

    echo "--- System Load & Memory Status ---"
    uptime 2>/dev/null || true
    free -h 2>/dev/null | head -n 2 || true
    echo

    echo "--- Processes in Blocked (D) or Stopped (T) State ---"
    ps -eo pid,ppid,stat,wchan:20,comm 2>/dev/null | awk 'NR==1 || $3 ~ /^[DT]/' || true
    echo

    echo "--- Threads Waiting in Futex (Potential Mutex Blocks) ---"
    count=0
    for task_path in /proc/[0-9]*/task/[0-9]*; do
        if [ -d "$task_path" ]; then
            wchan=$(cat "$task_path/wchan" 2>/dev/null || true)
            case "$wchan" in
                futex*|*lock*)
                    comm=$(cat "$task_path/comm" 2>/dev/null || echo "?")
                    echo "$task_path ($comm) -> $wchan"
                    count=$((count + 1))
                    if [ "$count" -ge 15 ]; then
                        echo "(showing first 15 waiting threads)"
                        break
                    fi
                    ;;
            esac
        fi
    done
    if [ "$count" -eq 0 ]; then
        echo "(none found)"
    fi
    echo

    echo "--- Active Kernel File Locks (/proc/locks) ---"
    if [ -f /proc/locks ]; then
        cat /proc/locks
    else
        echo "(notice: /proc/locks unavailable)"
    fi
    echo

    echo "--- Deadlock Detector Analysis ---"
    if [ -f "$SCRIPTS_DIR/oslab-detect.py" ]; then
        python3 "$SCRIPTS_DIR/oslab-detect.py" --once || true
    else
        echo "oslab-detect.py not found in $SCRIPTS_DIR"
    fi
}

generate_report | tee "$OUTPUT_FILE"
echo
echo "Report successfully saved to: $OUTPUT_FILE"
