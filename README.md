# Linux Deadlock Lab

> **Course:** Operating Systems & Linux Core Programming Practical (Course 26MCY1L213)  
> **Environment:** Linux (Ubuntu 20.04/22.04 LTS VM recommended)  
> **Prerequisites:** `gcc`, `make`, `python3` (standard Linux packages, no external pip dependencies)

---

## 1. Project Overview & Objectives

The **Linux Deadlock Lab** is an interactive, multi-tier systems programming lab designed to demonstrate, analyze, and resolve real concurrency deadlocks on Linux. 

Rather than relying purely on text-book theoretical models or toy simulations, this lab reproduces **real deadlocks** at both the thread and process levels:
- **Thread Level:** Deadlocks occurring inside POSIX threads blocked in the Linux kernel `futex` subsystem.
- **Process Level:** Deadlocks occurring between independent Linux processes blocked inside kernel VFS advisory file locks (`flock`).
- **Avoidance & Safety:** Implementation of Dijkstra's Banker's Algorithm.
- **Dynamic Detection & Interception:** An `LD_PRELOAD` shared library (`libdlwatch.so`) constructing runtime wait-for graphs and detecting circular wait conditions.
- **Interactive Web Interfaces:** A 3D Three.js visualization (`/`) and a real-time 2D control panel (`/panel`) driven by a local Python server.

---

## 2. Operating Systems Concepts Demonstrated

### A. The Four Coffman Conditions
For a deadlock to occur, all four Coffman conditions must hold simultaneously:
1. **Mutual Exclusion:** Resources cannot be shared; only one process/thread may hold the resource at a time (e.g., exclusive `pthread_mutex_t` or `LOCK_EX` file lock).
2. **Hold and Wait:** A process currently holding at least one resource requests additional resources that are currently held by others.
3. **No Preemption:** Resources cannot be forcibly taken away; they are released only voluntarily by the holding process.
4. **Circular Wait:** A closed chain of processes exists such that each process holds at least one resource needed by the next process in the chain ($P_0 \to P_1 \to \dots \to P_n \to P_0$).

### B. Prevention vs. Avoidance vs. Detection & Recovery

| Strategy | Concept | Implementation in Lab |
| :--- | :--- | :--- |
| **Prevention** | Invalidate at least one of the 4 Coffman conditions at design time. | `src/deadlock_fixed.c` enforces a **strict global lock hierarchy** ($A < B$), eliminating the possibility of circular wait. |
| **Avoidance** | The OS dynamically inspects each request and only grants it if the resulting state remains **Safe**. | `src/banker.c` simulates resource allocation using Dijkstra's Banker's Algorithm with `Need` and `Work` vectors. |
| **Detection** | Deadlocks are permitted to occur; runtime monitors inspect wait-for dependencies to identify cycles. | `src/dlwatch.c` (thread-level runtime tracker) and `scripts/oslab-detect.py` (process-level `/proc/locks` graph analyzer). |
| **Recovery** | Break the detected cycle through process termination or resource preemption. | Automatic process termination (`SIGTERM`) of the youngest victim process (`DLWATCH_ACTION=kill` or `--recover`). |

---

## 3. Project Directory Structure

```text
linux-deadlock-lab/
├── Makefile                     # Top-level build file for user-space C programs
├── README.md                    # Lab documentation, architectural guide & viva reference
├── .gitignore                   # Excludes build binaries, pycache, and lock files
├── data/
│   ├── safe.txt                 # Safe-state matrix input fixture for Banker's algorithm
│   └── unsafe.txt               # Unsafe-state matrix input fixture for Banker's algorithm
├── kmod/                        # Phase 4 Kernel Module Interaction
│   ├── Makefile                 # Out-of-tree kernel build configuration
│   └── oslab_hello.c            # Educational Linux kernel module (Ring 0 logging)
├── scripts/
│   ├── monitor.sh               # System snapshot script (/proc/locks, wchan, futexes)
│   ├── oslab-detect.py          # /proc/locks wait-for graph builder & DFS cycle detector
│   └── run_demo.sh              # Automated end-to-end demo runner with cleanup traps
├── src/                         # Core C Programs
│   ├── banker.c                 # Banker's safety algorithm with full input validation
│   ├── deadlock_fixed.c         # Deadlock prevention (global lock hierarchy)
│   ├── deadlock_procs.c         # Real process-level deadlock via BSD flock()
│   ├── deadlock_threads.c       # Real thread-level deadlock via POSIX mutexes
│   └── dlwatch.c                # LD_PRELOAD runtime interceptor & watchdog thread
└── ui/                          # Web UI & Process Management
    ├── index.html               # 2D classic control panel with live SVG graph
    ├── lab3d.html               # 3D interactive Three.js laboratory simulation
    ├── server.py                # Sandboxed local HTTP server and process supervisor
    └── worker.py                # Subprocess worker taking real kernel file locks
```

---

## 4. Prerequisites & Build Instructions

### Prerequisites
- **Operating System:** Ubuntu 20.04/22.04 LTS (or any standard Linux distribution with glibc).
- **Toolchain:** `gcc`, `make`, `python3` (version 3.8+).

### Compiling the Lab
From the project root:
```bash
make all
```

To clean compiled binaries and temporary test locks:
```bash
make clean
```

---

## 5. Running the Lab

### 1. Automated Headless Demo
To run the complete demonstration covering thread deadlock, detector recovery, lock ordering, process deadlock, and Banker's algorithm:
```bash
bash scripts/run_demo.sh
```

### 2. Interactive Web Interfaces (3D & 2D)
Start the background server:
```bash
python3 ui/server.py 8080
```
Then open your browser to:
- **3D Interactive Lab:** [http://127.0.0.1:8080/](http://127.0.0.1:8080/)
  - Renders 4 processes ($P_1\dots P_4$) and 4 resource units ($R_1\dots R_4$) in 3D space.
  - Request/Release triggers real `flock()` calls across 4 Python subprocesses.
  - Interactive Banker's algorithm step-by-step 3D visualizer.
  - Keyboard shortcut `H`: Focus 3D view (toggles UI panels).
- **2D Control Panel:** [http://127.0.0.1:8080/panel](http://127.0.0.1:8080/panel)
  - Live SVG Resource Allocation Graph (RAG).
  - Live `/proc` process and thread table (`wchan` introspection).
  - Editable Banker's matrix solver.
  - Sandboxed terminal with whitelisted inspection commands (`ps`, `locks`, `vmstat`, `top`).

---

## 6. Component-by-Component Walkthrough

### A. Thread Deadlock & `dlwatch` Interceptor
- **Deadlock program:**
  ```bash
  ./build/deadlock_threads
  ```
  *Observed behavior:* Thread 1 acquires Mutex A and requests Mutex B. Thread 2 acquires Mutex B and requests Mutex A. The program hangs indefinitely (both threads block in `futex_wait`).
- **Detection & Recovery via LD_PRELOAD:**
  ```bash
  LD_PRELOAD=./build/libdlwatch.so DLWATCH_ACTION=kill ./build/deadlock_threads
  ```
  *Observed behavior:* `libdlwatch.so` intercepts `pthread_mutex_lock`, maintains an internal wait-for graph, detects the cycle after 2 stable observation ticks, and issues `SIGTERM` to recover the system (exit code `143`).

### B. Deadlock Prevention (Lock Ordering)
- **Fixed program:**
  ```bash
  ./build/deadlock_fixed
  ```
  *Observed behavior:* Both threads acquire Mutex A before Mutex B ($A < B$). The circular wait condition cannot form; the program runs to completion cleanly.

### C. Process Deadlock & `/proc/locks` Detection
- **Process deadlock:**
  ```bash
  ./build/deadlock_procs &
  ```
  *Observed behavior:* Child 1 locks `/tmp/oslab_A.lock` and requests `B.lock`. Child 2 locks `B.lock` and requests `A.lock`. Both processes block inside the kernel.
- **Inspect kernel lock state:**
  ```bash
  cat /proc/locks
  ```
  *Observed behavior:* Displays the lock holder PID and waiting PID (prefixed with `->`).
- **Detect and recover:**
  ```bash
  python3 scripts/oslab-detect.py --once --recover
  ```
  *Observed behavior:* Builds the wait-for graph from `/proc/locks`, identifies the cycle, terminates the youngest victim PID, and allows the remaining child process to complete normally.

### D. Deadlock Avoidance (Banker's Algorithm)
- **Safe state evaluation:**
  ```bash
  ./build/banker < data/safe.txt
  ```
  *Output:* Calculates `Need = Max - Allocation`. Demonstrates that work vector is sufficient to satisfy the sequence `<P2 -> P3 -> P1 -> P4>`, returning exit code `0`.
- **Unsafe state evaluation:**
  ```bash
  ./build/banker < data/unsafe.txt
  ```
  *Output:* Detects that remaining available resources cannot satisfy any unfinished process; returns `UNSAFE: no safe sequence (deadlock possible)` with exit code `1`.

### E. System Diagnostics & Monitoring
Generate a comprehensive system diagnosis report:
```bash
bash scripts/monitor.sh
```
Captures load averages, processes in blocked (`D`) or stopped (`T`) states, threads blocked in `futex_wait`, active `/proc/locks`, and detector results into a timestamped report file.

### F. Kernel Module (Phase 4, VM Only)
To build and insert the educational introductory kernel module:
```bash
make -C kmod
sudo insmod kmod/oslab_hello.ko
dmesg | tail -n 5
sudo rmmod oslab_hello
dmesg | tail -n 5
```

---

## 7. Viva & Practical Examination Reference

### Frequently Asked Questions

1. **What is the difference between Deadlock Prevention and Deadlock Avoidance?**
   - **Prevention:** Eliminates at least one of the four Coffman conditions at design time (e.g., imposing a strict resource acquisition order as in `deadlock_fixed.c`). It does not require runtime knowledge of maximum future resource demands.
   - **Avoidance:** Permits resources to be acquired in any order, but requires processes to declare their maximum demand in advance. The operating system dynamically evaluates every allocation request using an algorithm (such as Dijkstra's Banker's Algorithm) to ensure the system never transitions into an **Unsafe State**.

2. **Is an Unsafe State equivalent to a Deadlock?**
   - No. An **Unsafe State** is not necessarily a deadlocked state; it simply means that the system can no longer *guarantee* that all processes will finish if each process requests its maximum declared resources. A deadlock is a subset of unsafe states.

3. **Why do we terminate the process rather than preempting a single thread in `dlwatch`?**
   - In standard POSIX environments, threads share a single virtual address space, heap, and file descriptors. Reclaiming a mutex from an arbitrary thread or terminating a single thread leaves shared memory in an undefined, corrupted state. Therefore, terminating the entire process via `SIGTERM` is the standard recovery mechanism.

4. **Why doesn't BSD `flock()` detect deadlocks in the Linux kernel?**
   - BSD `flock()` file locks are associated with the open file table entry rather than an explicit POSIX process ownership record. Linux does not run cycle detection on `flock()` requests; threads and processes calling `flock()` with `LOCK_EX` will sleep indefinitely in `flock_lock_inode_wait`.

5. **How does `oslab-detect.py` build the Wait-For Graph?**
   - It parses `/proc/locks`. Holding locks contain the lock ID and holder PID. Waiting locks are formatted with `->` and contain the waiting PID. An edge $P_{wait} \to P_{hold}$ is constructed between processes contending for the same file lock ID. Depth-First Search (DFS) then traverses the edges to detect cycles.
