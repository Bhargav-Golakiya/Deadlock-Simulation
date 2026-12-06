#!/usr/bin/env bash
# run_demo.sh - Automated end-to-end Linux Deadlock Lab demonstration.
#
# Steps demonstrated:
#   1. Thread deadlock: Reproduce deadlock using pthread mutexes (hangs until timeout).
#   2. Detection & recovery: Run with libdlwatch.so (LD_PRELOAD) to detect cycle and auto-kill.
#   3. Prevention: Run fixed program demonstrating global lock hierarchy.
#   4. Process deadlock: Reproduce flock() deadlock, inspect /proc/locks, and recover via oslab-detect.py.
#   5. Avoidance: Execute Banker's algorithm on safe and unsafe resource matrices.

set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

# Give the process demo its own group so cleanup reaches both children.
PP=""
cleanup() {
    if [ -n "${PP:-}" ]; then
        kill -TERM -- "-$PP" 2>/dev/null || true
        wait "$PP" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "=== Building Deadlock Lab binaries ==="
make -s

echo
echo "##### 1. THREAD DEADLOCK (Unmonitored: hangs until timeout) #####"
if command -v timeout >/dev/null 2>&1; then
    set +e
    timeout 4 ./build/deadlock_threads
    EXIT_CODE=$?
    set -e
    echo "exit code $EXIT_CODE (124 = still hung = DEADLOCK verified)"
else
    echo "Warning: 'timeout' utility not found; skipping unmonitored hang test."
fi

echo
echo "##### 2. THREAD DEADLOCK (Monitored with dlwatch + auto-recovery) #####"
set +e
LD_PRELOAD=./build/libdlwatch.so DLWATCH_ACTION=kill ./build/deadlock_threads
EXIT_CODE=$?
set -e
echo "exit code $EXIT_CODE (143 = successfully recovered via SIGTERM)"

echo
echo "##### 3. FIXED PROGRAM (Deadlock Prevention via Lock Ordering) #####"
./build/deadlock_fixed

echo
echo "##### 4. PROCESS DEADLOCK (Kernel flock() + Cycle Recovery) #####"
set -m
./build/deadlock_procs &
PP=$!
set +m
sleep 2

echo "--- ps: child processes blocked in kernel ---"
ps -o pid,stat,wchan:22,cmd --ppid "$PP" || true

echo "--- /proc/locks snapshot ---"
cat /proc/locks || true

echo "--- Running cycle detector and recovery ---"
mapfile -t CHILD_PIDS < <(ps -o pid= --ppid "$PP" | awk '{print $1}')
if [ "${#CHILD_PIDS[@]}" -ne 2 ]; then
    echo "Expected two demo child processes." >&2
    exit 1
fi

DETECT_STATUS=0
python3 scripts/oslab-detect.py --once --recover \
    --pid "${CHILD_PIDS[0]}" --pid "${CHILD_PIDS[1]}" || DETECT_STATUS=$?
if [ "$DETECT_STATUS" -ne 1 ]; then
    echo "Expected a deadlock between the demo children." >&2
    exit 1
fi

for ((attempt = 0; attempt < 50; attempt++)); do
    if ! kill -0 "$PP" 2>/dev/null; then
        break
    fi
    sleep 0.1
done
if kill -0 "$PP" 2>/dev/null; then
    echo "Process deadlock recovery timed out." >&2
    exit 1
fi
wait "$PP"
PP=""
echo "(survivor finished after victim was terminated)"

echo
echo "##### 5. BANKER'S ALGORITHM (Deadlock Avoidance) #####"
echo "[Scenario A: Safe State]"
./build/banker < data/safe.txt
echo
echo "[Scenario B: Unsafe State]"
set +e
./build/banker < data/unsafe.txt
set -e

echo
echo "=== Demo completed successfully ==="
