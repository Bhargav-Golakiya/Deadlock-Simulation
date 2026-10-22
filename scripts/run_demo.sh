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

# Ensure all temporary files and child processes are cleaned up on exit
PP=""
cleanup() {
    if [ -n "${PP:-}" ]; then
        kill -TERM "$PP" 2>/dev/null || true
        wait "$PP" 2>/dev/null || true
    fi
    rm -f /tmp/oslab_A.lock /tmp/oslab_B.lock /tmp/oslab_deadlock.json
}
trap cleanup EXIT INT TERM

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
./build/deadlock_procs &
PP=$!
sleep 2

echo "--- ps: child processes blocked in kernel ---"
ps -o pid,stat,wchan:22,cmd --ppid "$PP" || true

echo "--- /proc/locks snapshot ---"
cat /proc/locks || true

echo "--- Running cycle detector and recovery ---"
python3 scripts/oslab-detect.py --once --recover

sleep 1
wait "$PP" 2>/dev/null || true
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
