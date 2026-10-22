#!/usr/bin/env python3
"""
worker.py - Real process-level resource lock worker for the OS Lab.

Operating Systems Concepts:
  - Process Worker: Represents an independent OS process (P1..P4).
  - Kernel File Locking: Invokes fcntl.flock() on /tmp/oslab_R<n>.lock.
  - Blocking State: If another process holds the exclusive lock, flock()
    causes this process thread to block inside the kernel until the lock
    is released or the process receives a signal.

Protocol (read from stdin):
  acq <0..3>  - Request exclusive lock on resource R<n+1>
  rel <0..3>  - Release lock on resource R<n+1>
  quit        - Release all resources, close files, and exit cleanly
"""

import os
import sys
import threading

# fcntl is available on Unix/Linux systems
try:
    import fcntl
except ImportError:
    fcntl = None

# Thread-safe tracking of resource states and file descriptors
state_lock = threading.Lock()
open_file_descriptors = {}
held_resources = set()
pending_resources = set()


def get_lock_fd(resource_index):
    """Retrieve or open the file descriptor for a given resource lock file."""
    if resource_index not in open_file_descriptors:
        lock_path = f'/tmp/oslab_R{resource_index + 1}.lock'
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        open_file_descriptors[resource_index] = fd
    return open_file_descriptors[resource_index]


def acquire_worker(resource_index):
    """Worker thread that executes blocking kernel flock() acquisition."""
    resource_name = f'R{resource_index + 1}'
    with state_lock:
        pending_resources.add(resource_index)
    print(f'waiting for {resource_name}', flush=True)

    try:
        fd = get_lock_fd(resource_index)
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)  # Blocks in Linux kernel if held
        with state_lock:
            pending_resources.discard(resource_index)
            held_resources.add(resource_index)
        print(f'GOT {resource_name}', flush=True)
    except OSError as e:
        with state_lock:
            pending_resources.discard(resource_index)
        print(f'Error locking {resource_name}: {e}', flush=True)


def release_resource(resource_index):
    """Unlock and release a currently held resource."""
    resource_name = f'R{resource_index + 1}'
    try:
        fd = get_lock_fd(resource_index)
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
        with state_lock:
            held_resources.discard(resource_index)
        print(f'released {resource_name}', flush=True)
    except OSError as e:
        print(f'Error releasing {resource_name}: {e}', flush=True)


def cleanup_all():
    """Release all held locks and close open descriptors upon exit."""
    with state_lock:
        for resource_index in list(held_resources):
            if fcntl is not None and resource_index in open_file_descriptors:
                try:
                    fcntl.flock(open_file_descriptors[resource_index], fcntl.LOCK_UN)
                except OSError:
                    pass
        for fd in open_file_descriptors.values():
            try:
                os.close(fd)
            except OSError:
                pass
        open_file_descriptors.clear()
        held_resources.clear()
        pending_resources.clear()


def main():
    worker_name = sys.argv[1] if len(sys.argv) > 1 else 'P1'
    print(f'{worker_name} pid {os.getpid()} ready', flush=True)

    try:
        for raw_line in sys.stdin:
            parts = raw_line.strip().split()
            if not parts:
                continue

            command = parts[0]
            if command == 'quit':
                break

            if len(parts) == 2 and parts[1].isdigit():
                resource_index = int(parts[1])
                if not (0 <= resource_index < 4):
                    continue

                if command == 'acq':
                    with state_lock:
                        already_active = (resource_index in held_resources or
                                          resource_index in pending_resources)
                    if not already_active:
                        thread = threading.Thread(
                            target=acquire_worker,
                            args=(resource_index,),
                            daemon=True
                        )
                        thread.start()

                elif command == 'rel':
                    with state_lock:
                        is_held = resource_index in held_resources
                    if is_held:
                        release_resource(resource_index)
    finally:
        cleanup_all()


if __name__ == '__main__':
    main()
