#!/usr/bin/env python3
"""
oslab-detect.py - Real-time process deadlock detection via /proc/locks.

Operating Systems Concepts:
  - Resource Allocation Graph (RAG): Directed graph where nodes are processes
    and resources, with request edges (process -> resource) and allocation
    edges (resource -> process).
  - Wait-For Graph (WFG): Direct process-to-process dependency graph (P1 -> P2
    means P1 is blocked waiting for a lock held by P2).
  - Cycle Detection: Circular wait in single-unit resources is necessary and
    sufficient for deadlock. Detected via Depth-First Search (DFS).
  - Deadlock Recovery: Resolving deadlock by terminating a victim process
    (youngest process selected by highest PID).

Usage:
  python3 scripts/oslab-detect.py [--once | --watch] [--recover] [--pid PID ...]
"""

import argparse
import os
import re
import signal
import sys
import time
from pathlib import Path

# Linux /proc/locks line format:
# Example: "1: POSIX  ADVISORY  WRITE 1234 08:01:123456 0 EOF"
# Example: "1: -> POSIX  ADVISORY  WRITE 5678 08:01:123456 0 EOF"
# Group 1: Lock ID (e.g., '1')
# Group 2: '-> ' indicates waiting/blocked; None indicates holding
# Group 6: PID holding or waiting
# Group 7: maj:min:inode identifier
LOCKS_REGEX = re.compile(r'^(\d+):\s+(->\s+)?(\w+)\s+(\w+)\s+(\w+)\s+(-?\d+)\s+(\S+)\s+')
RX = LOCKS_REGEX  # Backward compatibility for ui/server.py


def parse_proc_locks():
    """
    Parse /proc/locks into holders and waiting edges.
    Returns:
      edges: dict {waiting_pid: set of holder_pids}
      resources: dict {(waiting_pid, holder_pid): inode}
    """
    locks_path = Path('/proc/locks')
    if not locks_path.exists():
        return {}, {}

    try:
        with open(locks_path, 'r', encoding='utf-8') as f:
            lines = [LOCKS_REGEX.match(line) for line in f]
    except OSError as e:
        print(f"Warning: Unable to read {locks_path}: {e}", file=sys.stderr)
        return {}, {}

    # Map lock_id -> list of (holder_pid, inode)
    holders = {}
    for m in lines:
        if m and not m.group(2):
            lock_id = m.group(1)
            holder_pid = int(m.group(6))
            inode = m.group(7)
            holders.setdefault(lock_id, []).append((holder_pid, inode))

    # Build wait-for edges: waiting_pid -> holder_pid
    edges = {}
    resources = {}
    for m in lines:
        if m and m.group(2):  # '-> ' indicates waiting
            lock_id = m.group(1)
            waiting_pid = int(m.group(6))
            for holder_pid, inode in holders.get(lock_id, []):
                if holder_pid != waiting_pid:
                    edges.setdefault(waiting_pid, set()).add(holder_pid)
                    resources[(waiting_pid, holder_pid)] = inode

    return edges, resources


# Backward compatibility alias
graph = parse_proc_locks


def find_cycle(edges):
    """
    Find a directed cycle in the wait-for graph using Depth-First Search (DFS).
    Returns a list of PIDs forming the cycle, or None if the graph is acyclic.
    """
    visited = set()
    recursion_stack = []
    stack_set = set()

    def dfs(node):
        recursion_stack.append(node)
        stack_set.add(node)

        for neighbor in edges.get(node, ()):
            if neighbor in stack_set:
                # Cycle found: slice from neighbor's position to end
                cycle_start = recursion_stack.index(neighbor)
                return recursion_stack[cycle_start:]
            if neighbor not in visited:
                cycle = dfs(neighbor)
                if cycle is not None:
                    return cycle

        recursion_stack.pop()
        stack_set.remove(node)
        visited.add(node)
        return None

    for start_node in list(edges.keys()):
        if start_node not in visited:
            found_cycle = dfs(start_node)
            if found_cycle is not None:
                return found_cycle

    return None


def get_process_name(pid):
    """Read human-readable command name from /proc/<pid>/comm."""
    comm_path = Path(f'/proc/{pid}/comm')
    try:
        with open(comm_path, 'r', encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return '?'


# Backward compatibility alias
comm = get_process_name


def scan_for_deadlocks(recover=False, pids=None):
    """
    Scan /proc/locks for circular wait conditions.
    If recover=True, terminate the youngest process in the cycle.
    If pids is provided, consider only dependencies among those processes.
    Returns True if a deadlock was detected, False otherwise.
    """
    edges, resources = parse_proc_locks()
    if pids is not None:
        edges = {pid: holders.intersection(pids) for pid, holders in edges.items() if pid in pids}
    cycle = find_cycle(edges)

    if not cycle:
        print('SYSTEM CLEAR: no circular wait in /proc/locks')
        return False

    print('=== DEADLOCK DETECTED ===')
    for i, pid in enumerate(cycle):
        next_pid = cycle[(i + 1) % len(cycle)]
        inode = resources.get((pid, next_pid), 'unknown')
        print(f"  PID {pid} ({get_process_name(pid)}) waits for lock on inode {inode} held by PID {next_pid} ({get_process_name(next_pid)})")

    print('  cycle: ' + ' -> '.join(f'P{p}' for p in cycle) + f' -> P{cycle[0]}')

    if recover:
        # Recovery strategy: terminate the highest PID (youngest process)
        victim_pid = max(cycle)
        print(f'  RECOVERY: process termination, victim PID {victim_pid}')
        try:
            os.kill(victim_pid, signal.SIGTERM)
        except ProcessLookupError:
            print(f'  Victim PID {victim_pid} already terminated.')
        except PermissionError:
            print(f'  Permission denied terminating PID {victim_pid}.', file=sys.stderr)
        except OSError as e:
            print(f'  Failed to terminate PID {victim_pid}: {e}', file=sys.stderr)

        time.sleep(1)
        print('  after recovery:', end=' ')
        scan_for_deadlocks(recover=False, pids=pids)

    return True


# Backward compatibility alias
scan = scan_for_deadlocks


def main():
    parser = argparse.ArgumentParser(description='Detect process deadlocks in /proc/locks.')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--once', action='store_true')
    mode.add_argument('--watch', action='store_true')
    parser.add_argument('--recover', action='store_true')
    parser.add_argument('--pid', type=int, action='append', help='restrict detection to these PIDs')
    args = parser.parse_args()
    pids = set(args.pid) if args.pid else None

    if not Path('/proc/locks').exists():
        print("Notice: /proc/locks is unavailable in this environment (Linux required).", file=sys.stderr)
        sys.exit(0)

    if args.watch:
        try:
            while True:
                scan_for_deadlocks(args.recover, pids)
                time.sleep(2)
        except KeyboardInterrupt:
            print("\nMonitoring stopped.")
            sys.exit(0)
    else:
        has_deadlock = scan_for_deadlocks(args.recover, pids)
        sys.exit(1 if has_deadlock else 0)


if __name__ == '__main__':
    main()
