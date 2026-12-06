#!/usr/bin/env python3
"""
server.py - Deadlock Lab Backend Server & Process Manager.

Operating Systems Concepts:
  - Process Orchestration: Spawns, monitors, and terminates user-space demo processes.
  - Kernel Introspection: Reads live state from /proc (task statuses, wchan, loadavg).
  - Resource Allocation Graph & Cycle Detection: Integrates with oslab-detect.py
    and /tmp/oslab_deadlock.json to track wait-for relationships.
  - Security Sandbox: Whitelists specific commands and actions, rejects arbitrary shell
    execution, and binds strictly to 127.0.0.1 (localhost).

Usage:
  python3 ui/server.py [port]
  Default URL: http://127.0.0.1:8080
"""

import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

# Project paths
ROOT_DIR = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT_DIR / 'build'
LOG_DIR = Path('/tmp/oslab_logs')
LOG_DIR.mkdir(exist_ok=True)
DLWATCH_JSON_PATH = Path('/tmp/oslab_deadlock.json')

# Dynamically import scripts/oslab-detect.py
detect_spec = importlib.util.spec_from_file_location('detector', ROOT_DIR / 'scripts' / 'oslab-detect.py')
detector = importlib.util.module_from_spec(detect_spec)
detect_spec.loader.exec_module(detector)

# State registries
MANAGED_PROCESSES = {}  # key -> {'p': Popen, 't': timestamp}
LAB_WORKERS = {}        # worker_index (0..3) -> Popen process (P1..P4)
RESOURCE_NAMES = ['R1', 'R2', 'R3', 'R4']

# Process state mappings from Linux kernel stat flags
PROCESS_STATE_NAMES = {
    'R': 'RUNNING',
    'S': 'SLEEPING',
    'D': 'DISK-WAIT',
    'T': 'STOPPED',
    'Z': 'ZOMBIE',
    'I': 'IDLE'
}


def read_text_safe(path):
    """Safely read text from a file path without leaking file descriptors."""
    p = Path(path)
    if not p.exists():
        return ''
    try:
        with open(p, 'r', encoding='utf-8', errors='replace') as f:
            return f.read().strip()
    except OSError:
        return ''


def parse_proc_stat(stat_path):
    """Parse state flag and ppid from /proc/<pid>/stat."""
    content = read_text_safe(stat_path)
    if ')' not in content:
        return None, None
    after_comm = content[content.rindex(')') + 2:].split()
    if len(after_comm) >= 2:
        return after_comm[0], int(after_comm[1])
    return None, None


def is_process_alive(pid):
    """Check if process is active and not a zombie."""
    state, _ = parse_proc_stat(f'/proc/{pid}/stat')
    return state not in (None, 'Z', 'X')


def get_child_pids(parent_pid):
    """Find all direct child PIDs of a given parent PID."""
    children = []
    proc_dir = Path('/proc')
    if not proc_dir.exists():
        return children

    try:
        for entry in os.listdir('/proc'):
            if entry.isdigit():
                _, ppid = parse_proc_stat(f'/proc/{entry}/stat')
                if ppid == parent_pid:
                    children.append(int(entry))
    except OSError:
        pass
    return children


def get_thread_info(pid):
    """Enumerate threads and their kernel waiting state (wchan) from /proc/<pid>/task."""
    threads_data = []
    task_dir = Path(f'/proc/{pid}/task')
    if not task_dir.exists():
        return threads_data

    try:
        for tid_str in sorted(os.listdir(task_dir), key=lambda x: int(x) if x.isdigit() else 0):
            if not tid_str.isdigit():
                continue
            tid = int(tid_str)
            st, _ = parse_proc_stat(f'/proc/{pid}/task/{tid}/stat')
            threads_data.append({
                'tid': tid,
                'state': PROCESS_STATE_NAMES.get(st, st or '?'),
                'wchan': read_text_safe(f'/proc/{pid}/task/{tid}/wchan'),
                'comm': read_text_safe(f'/proc/{pid}/task/{tid}/comm')
            })
    except OSError:
        pass
    return threads_data


def list_managed_processes():
    """Return process table rows for all managed programs."""
    rows = []
    for key, item in list(MANAGED_PROCESSES.items()):
        proc = item['p']
        exit_code = proc.poll()
        if exit_code is not None:
            rows.append({
                'key': key,
                'pid': proc.pid,
                'comm': key,
                'state': f'EXITED({exit_code})',
                'wchan': '',
                'threads': []
            })
            continue

        for pid in [proc.pid] + get_child_pids(proc.pid):
            st, _ = parse_proc_stat(f'/proc/{pid}/stat')
            rows.append({
                'key': key,
                'pid': pid,
                'comm': read_text_safe(f'/proc/{pid}/comm'),
                'state': PROCESS_STATE_NAMES.get(st, st or '?'),
                'wchan': read_text_safe(f'/proc/{pid}/wchan'),
                'threads': get_thread_info(pid) if key.startswith('threads') else []
            })
    return rows


def parse_system_locks():
    """Parse /proc/locks into structured lock records."""
    records = []
    content = read_text_safe('/proc/locks')
    for line in content.splitlines():
        m = detector.RX.match(line)
        if m:
            records.append({
                'id': m.group(1),
                'wait': bool(m.group(2)),
                'pid': int(m.group(6)),
                'ino': m.group(7)
            })
    return records


def get_resource_label(inode_str, active_pids):
    """Map an inode identifier to a friendly filename if accessible via /proc/<pid>/fd."""
    target_inode = inode_str.split(':')[-1]
    for pid in active_pids:
        fd_dir = Path(f'/proc/{pid}/fd')
        if not fd_dir.exists():
            continue
        try:
            for fd_name in os.listdir(fd_dir):
                fd_path = fd_dir / fd_name
                try:
                    if str(os.stat(fd_path).st_ino) == target_inode:
                        return os.path.basename(os.readlink(fd_path))
                except OSError:
                    pass
        except OSError:
            pass
    return f'inode {target_inode}'


def analyze_system_deadlocks():
    """Analyze both process-level file locks and thread-level mutexes for deadlocks."""
    lock_records = parse_system_locks()
    holders = {}
    edges = {}
    resource_map = {}

    for lock in lock_records:
        if not lock['wait']:
            holders.setdefault(lock['id'], []).append(lock)

    for lock in lock_records:
        if lock['wait']:
            for h in holders.get(lock['id'], []):
                if h['pid'] != lock['pid']:
                    edges.setdefault(lock['pid'], set()).add(h['pid'])
                    resource_map[(lock['pid'], h['pid'])] = lock['ino']

    detected_cycle = detector.find_cycle(edges) or []
    all_pids = {lock['pid'] for lock in lock_records}
    labels = {}
    nodes = []
    graph_edges = []
    seen_nodes = set()
    cycles = []

    def add_node(node_id, label, node_type):
        if node_id not in seen_nodes:
            seen_nodes.add(node_id)
            nodes.append({'id': node_id, 'label': label, 'type': node_type})

    cycle_resources = set()
    if detected_cycle:
        for i, pid in enumerate(detected_cycle):
            next_pid = detected_cycle[(i + 1) % len(detected_cycle)]
            ino = resource_map[(pid, next_pid)]
            cycle_resources.add(ino)
            add_node(f'p{pid}', f'P{pid}', 'p')
            labels[ino] = get_resource_label(ino, all_pids)
            add_node('r' + ino, labels[ino], 'r')

        cycle_str = ' → '.join(
            f'P{pid} → {labels[resource_map[(pid, detected_cycle[(i + 1) % len(detected_cycle)])]]}'
            for i, pid in enumerate(detected_cycle)
        ) + f' → P{detected_cycle[0]}'

        cycles.append({'kind': 'process', 'pids': detected_cycle, 'text': cycle_str})

    for lock in lock_records:
        ino = lock['ino']
        labels.setdefault(ino, get_resource_label(ino, all_pids))
        pid_node = f"p{lock['pid']}"
        res_node = 'r' + ino
        add_node(pid_node, f"P{lock['pid']}", 'p')
        add_node(res_node, labels[ino], 'r')

        in_cycle = (lock['pid'] in detected_cycle and ino in cycle_resources)
        if lock['wait']:
            graph_edges.append({'from': pid_node, 'to': res_node, 'kind': 'req', 'cycle': in_cycle})
        else:
            graph_edges.append({'from': res_node, 'to': pid_node, 'kind': 'alloc', 'cycle': in_cycle})

    # Thread-level deadlock detection via dlwatch output
    if DLWATCH_JSON_PATH.exists():
        try:
            with open(DLWATCH_JSON_PATH, 'r', encoding='utf-8') as f:
                json_data = json.load(f)
            if json_data and is_process_alive(json_data.get('pid', 0)) and json_data.get('cycle'):
                thread_cycle = json_data['cycle']
                parts = []
                for entry in thread_cycle:
                    t_node = f"t{entry['thread']}"
                    m_label = 'M' + entry['waits_mutex'][-4:]
                    m_node = 'm' + entry['waits_mutex']
                    h_node = f"t{entry['held_by']}"
                    add_node(t_node, f"T{entry['thread']}", 'p')
                    add_node(m_node, m_label, 'r')
                    graph_edges.append({'from': t_node, 'to': m_node, 'kind': 'req', 'cycle': True})
                    graph_edges.append({'from': m_node, 'to': h_node, 'kind': 'alloc', 'cycle': True})
                    parts.append(f"T{entry['thread']} → {m_label}")

                cycle_text = ' → '.join(parts) + f" → T{thread_cycle[0]['thread']}  (process {json_data['pid']})"
                cycles.append({'kind': 'thread', 'pids': [json_data['pid']], 'text': cycle_text})
        except (ValueError, OSError):
            pass

    return {'nodes': nodes, 'edges': graph_edges, 'cycles': cycles}


def get_system_status():
    """Compile full system status payload for the control panel."""
    analysis = analyze_system_deadlocks()
    mem_info = {}
    for line in read_text_safe('/proc/meminfo').splitlines()[:3]:
        parts = line.split(':')
        if len(parts) == 2:
            val_parts = parts[1].split()
            if val_parts and val_parts[0].isdigit():
                mem_info[parts[0].strip()] = int(val_parts[0])

    load_avg = read_text_safe('/proc/loadavg').split()[:3]
    return {
        'procs': list_managed_processes(),
        'graph': {'nodes': analysis['nodes'], 'edges': analysis['edges']},
        'cycles': analysis['cycles'],
        'load': load_avg if load_avg else ['0.00', '0.00', '0.00'],
        'mem': {
            'total': mem_info.get('MemTotal', 0),
            'avail': mem_info.get('MemAvailable', 0)
        },
        'locks': read_text_safe('/proc/locks')
    }


def execute_command(argv, input_data=None, timeout_sec=10):
    """Execute a whitelisted local command with captured output."""
    try:
        proc = subprocess.run(
            [str(x) for x in argv],
            input=input_data,
            text=True,
            capture_output=True,
            timeout=timeout_sec,
            cwd=ROOT_DIR
        )
        output = (proc.stdout + proc.stderr).strip()
        return output[-6000:]
    except FileNotFoundError:
        return f'{argv[0]}: command or binary not found'
    except subprocess.TimeoutExpired:
        return 'Execution timed out'


def stop_managed_process(key=None):
    """Terminate managed background processes cleanly."""
    targets = [key] if key else list(MANAGED_PROCESSES.keys())
    for k in targets:
        proc_data = MANAGED_PROCESSES.pop(k, None)
        if proc_data:
            try:
                os.killpg(proc_data['p'].pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc_data['p'].wait(timeout=2)
            except Exception:
                pass


def spawn_managed_process(key, argv, env_vars=None):
    """Launch a managed process, redirecting its output to a dedicated log file."""
    stop_managed_process(key)
    log_file_path = LOG_DIR / f'{key}.log'
    with open(log_file_path, 'w', encoding='utf-8') as log_file:
        proc = subprocess.Popen(
            [str(x) for x in argv],
            cwd=ROOT_DIR,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            env={**os.environ, **(env_vars or {})},
            start_new_session=True
        )
    MANAGED_PROCESSES[key] = {'p': proc, 't': time.time()}


def ensure_binaries_built():
    """Ensure lab binaries exist, compiling via make if necessary."""
    if not (BUILD_DIR / 'banker').exists():
        return execute_command(['make', '-s'], timeout_sec=60)
    return None


def generate_deadlock_report():
    """Generate textual summary of detected deadlocks."""
    analysis = analyze_system_deadlocks()
    if not analysis['cycles']:
        return 'SYSTEM CLEAR: no circular wait detected.'
    return '\n'.join(
        f"=== DEADLOCK DETECTED ({c['kind']} level) ===\ncycle: {c['text']}"
        for c in analysis['cycles']
    )


# Whitelisted commands for the simulated terminal
TERMINAL_COMMANDS = {
    'ps': (['ps', '-eo', 'pid,ppid,stat,wchan:22,comm', '--sort=-pid'], 20),
    'locks': (['cat', '/proc/locks'], 0),
    'free': (['free', '-h'], 0),
    'uptime': (['uptime'], 0),
    'vmstat': (['vmstat', '1', '2'], 0),
    'top': (['top', '-bn1'], 18),
    'ls-locks': (['ls', '-li', '/tmp/oslab_A.lock', '/tmp/oslab_B.lock'], 0),
    'lsof': (['lsof', '/tmp/oslab_A.lock', '/tmp/oslab_B.lock'], 0),
    'dmesg': (['dmesg'], -15)
}


def handle_terminal_command(command_str):
    """Evaluate whitelisted terminal input."""
    parts = command_str.split()
    if not parts:
        return ''
    cmd = parts[0]
    if cmd == 'help':
        available = sorted(list(TERMINAL_COMMANDS.keys()) + ['detect', 'threads <pid>', 'monitor', 'help'])
        return f"Commands: {' '.join(available)}\n(simulated terminal: only these whitelisted commands run)"
    if cmd == 'detect':
        return generate_deadlock_report()
    if cmd == 'monitor':
        return execute_command(['bash', 'scripts/monitor.sh', '/tmp/oslab_report.txt'])
    if cmd == 'threads' and len(parts) == 2 and parts[1].isdigit():
        t_list = get_thread_info(int(parts[1]))
        if not t_list:
            return 'no such process or no threads found'
        return '\n'.join(
            f"tid {x['tid']:>7}  {x['state']:<10} wchan={x['wchan']:<22} {x['comm']}"
            for x in t_list
        )
    if command_str in TERMINAL_COMMANDS:
        argv, max_lines = TERMINAL_COMMANDS[command_str]
        output_lines = execute_command(argv).splitlines()
        if max_lines > 0:
            output_lines = output_lines[:max_lines]
        elif max_lines < 0:
            output_lines = output_lines[max_lines:]
        return '\n'.join(output_lines)
    return f'command not found: {command_str}  (type help)'


def handle_control_action(data):
    """Handle control panel actions (build, start, stop, detect, recover, banker, term)."""
    action = data.get('action')
    if action == 'build':
        out = execute_command(['make', '-s'], timeout_sec=90)
        return {'out': out or 'build OK'}

    if action == 'start':
        kind = data.get('kind')
        ensure_binaries_built()
        if kind == 'threads':
            spawn_managed_process('threads', [BUILD_DIR / 'deadlock_threads'])
        elif kind == 'threads_watched':
            DLWATCH_JSON_PATH.unlink(missing_ok=True)
            env_vars = {
                'LD_PRELOAD': str(BUILD_DIR / 'libdlwatch.so'),
                'DLWATCH_ACTION': 'kill' if data.get('auto') else ''
            }
            spawn_managed_process('threads', [BUILD_DIR / 'deadlock_threads'], env_vars)
        elif kind == 'procs':
            spawn_managed_process('procs', [BUILD_DIR / 'deadlock_procs'])
        elif kind == 'fixed':
            spawn_managed_process('fixed', [BUILD_DIR / 'deadlock_fixed'])
        else:
            return {'out': 'unknown program'}
        return {'out': f'started {kind}'}

    if action == 'stop':
        stop_managed_process(data.get('key') if data.get('key') in MANAGED_PROCESSES else None)
        return {'out': 'stopped'}

    if action == 'detect':
        return {'out': generate_deadlock_report()}

    if action == 'recover':
        victim_pid = int(data.get('pid', 0))
        analysis = analyze_system_deadlocks()
        valid_cycle_pids = {p for c in analysis['cycles'] for p in c['pids']}
        if victim_pid not in valid_cycle_pids:
            return {'out': 'refused: PID is not part of a detected deadlock cycle'}
        try:
            os.kill(victim_pid, signal.SIGTERM)
        except OSError as e:
            return {'out': f'Recovery failed: {e}'}
        time.sleep(1.2)
        return {'out': f'RECOVERY: terminated PID {victim_pid}\n' + generate_deadlock_report()}

    if action == 'banker':
        input_text = data.get('input', '')
        if not re.fullmatch(r'[0-9\s]{1,600}', input_text):
            return {'out': 'invalid input'}
        ensure_binaries_built()
        return {'out': execute_command([BUILD_DIR / 'banker'], input_data=input_text)}

    if action == 'term':
        return {'out': handle_terminal_command(str(data.get('cmd', ''))[:80].strip())}

    return {'out': 'unknown action'}


def get_lock_file_path(idx):
    return f'/tmp/oslab_R{idx + 1}.lock'


def send_worker_command(process_idx, line):
    """Send a command string to a worker process via stdin."""
    proc = LAB_WORKERS.get(process_idx)
    if proc and proc.poll() is None and proc.stdin:
        try:
            proc.stdin.write(line + '\n')
            proc.stdin.flush()
        except OSError:
            pass


def stop_all_workers():
    """Terminate all active 3D lab worker processes."""
    for proc in LAB_WORKERS.values():
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
    LAB_WORKERS.clear()


def start_lab_workers(initial_allocations):
    """Initialize the 4 real worker processes and apply initial allocations."""
    stop_all_workers()
    for i in range(4):
        open(get_lock_file_path(i), 'a').close()

    for i in range(4):
        log_path = LOG_DIR / f'P{i + 1}.log'
        log_file = open(log_path, 'w', encoding='utf-8')
        LAB_WORKERS[i] = subprocess.Popen(
            [sys.executable, str(ROOT_DIR / 'ui' / 'worker.py'), f'P{i + 1}'],
            stdin=subprocess.PIPE,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True
        )
    time.sleep(0.4)
    for p, r in initial_allocations:
        send_worker_command(p, f'acq {r}')
        time.sleep(0.15)


def get_lab_state():
    """Retrieve state of the 4 real Linux worker processes for 3D visualization."""
    if not LAB_WORKERS:
        return {'live': True, 'started': False}

    inode_to_res = {}
    for i in range(4):
        try:
            inode_to_res[str(os.stat(get_lock_file_path(i)).st_ino)] = i
        except OSError:
            pass

    pid_to_index = {w.pid: i for i, w in LAB_WORKERS.items()}
    holds = {i: [] for i in LAB_WORKERS}
    waits = {i: [] for i in LAB_WORKERS}

    active_locks = [
        l for l in parse_system_locks()
        if l['pid'] in pid_to_index and l['ino'].split(':')[-1] in inode_to_res
    ]

    lock_holders = {}
    edges = {}
    res_edges = {}

    for l in active_locks:
        r = inode_to_res[l['ino'].split(':')[-1]]
        p = pid_to_index[l['pid']]
        if l['wait']:
            waits[p].append(r)
        else:
            holds[p].append(r)
            lock_holders.setdefault(l['id'], []).append(l['pid'])

    for l in active_locks:
        if l['wait']:
            for h in lock_holders.get(l['id'], []):
                if h != l['pid']:
                    edges.setdefault(l['pid'], set()).add(h)
                    res_edges[(l['pid'], h)] = inode_to_res[l['ino'].split(':')[-1]]

    cycle_pids = detector.find_cycle(edges) or []
    cycle_text = ''
    if cycle_pids:
        cycle_text = ' → '.join(
            f"P{pid_to_index[p] + 1} → {RESOURCE_NAMES[res_edges[(p, cycle_pids[(k + 1) % len(cycle_pids)])]]}"
            for k, p in enumerate(cycle_pids)
        ) + f' → P{pid_to_index[cycle_pids[0]] + 1}'

    raw_lock_lines = []
    for line in read_text_safe('/proc/locks').splitlines():
        m = detector.RX.match(line)
        if m:
            pid_val = int(m.group(6))
            ino_val = m.group(7).split(':')[-1]
            if pid_val in pid_to_index and ino_val in inode_to_res:
                action_text = 'WAITS for' if m.group(2) else 'HOLDS'
                raw_lock_lines.append(
                    f"{line}   <- P{pid_to_index[pid_val] + 1} {action_text} {RESOURCE_NAMES[inode_to_res[ino_val]]}"
                )

    procs_status = []
    for i, w in sorted(LAB_WORKERS.items()):
        alive = w.poll() is None
        st, _ = parse_proc_stat(f'/proc/{w.pid}/stat') if alive else (None, None)
        threads_info = get_thread_info(w.pid) if alive else []
        lock_wchan = next((t['wchan'] for t in threads_info if 'locks' in t['wchan']), '')
        wchan = lock_wchan or (read_text_safe(f'/proc/{w.pid}/wchan') if alive else '')

        procs_status.append({
            'n': f'P{i + 1}',
            'pid': w.pid,
            'alive': alive,
            'state': PROCESS_STATE_NAMES.get(st, st or '?'),
            'wchan': wchan,
            'holds': sorted(holds[i]),
            'waits': sorted(waits[i])
        })

    return {
        'live': True,
        'started': True,
        'procs': procs_status,
        'cycle': cycle_text,
        'locks': '\n'.join(raw_lock_lines)
    }


def handle_lab_action(data):
    """Handle 3D lab actions (start, stop, req, rel, term, preempt)."""
    op = data.get('op')
    if op == 'start':
        init_tuples = [
            (int(a), int(b))
            for a, b in data.get('init', [])[:4]
            if 0 <= int(a) < 4 and 0 <= int(b) < 4
        ]
        start_lab_workers(init_tuples)
        return {'out': 'started 4 real processes'}

    if op == 'stop':
        stop_all_workers()
        return {'out': 'stopped'}

    p = int(data.get('p', -1))
    if not (0 <= p < 4) or p not in LAB_WORKERS:
        return {'out': 'no such process'}

    if op in ('req', 'rel'):
        r = int(data.get('r', -1))
        if not (0 <= r < 4):
            return {'out': 'bad resource'}
        cmd = 'acq' if op == 'req' else 'rel'
        send_worker_command(p, f"{cmd} {r}")
        return {'out': 'sent'}

    if op == 'term':
        try:
            os.killpg(LAB_WORKERS[p].pid, signal.SIGTERM)
        except OSError:
            pass
        try:
            LAB_WORKERS[p].wait(timeout=2)
        except Exception:
            pass
        return {'out': f'P{p + 1} terminated'}

    if op == 'preempt':
        current_state = get_lab_state()
        for r in current_state['procs'][p]['holds']:
            send_worker_command(p, f'rel {r}')
        return {'out': f'resources preempted from P{p + 1}'}

    return {'out': 'unknown op'}


class LabHTTPRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler for the Deadlock Lab web interface."""

    def log_message(self, *args):
        pass  # Suppress default noisy console logs

    def is_host_allowed(self):
        """Enforce localhost binding only to prevent external network access."""
        host_header = self.headers.get('Host', '').split(':')[0]
        return host_header in ('127.0.0.1', 'localhost')

    def respond(self, status_code, body_data, content_type='application/json'):
        if isinstance(body_data, (dict, list)):
            body_bytes = json.dumps(body_data).encode('utf-8')
        elif isinstance(body_data, str):
            body_bytes = body_data.encode('utf-8')
        else:
            body_bytes = body_data

        self.send_response(status_code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body_bytes)))
        self.end_headers()
        self.wfile.write(body_bytes)

    def do_GET(self):
        if not self.is_host_allowed():
            return self.respond(403, {'error': 'Forbidden: localhost only'})

        parsed = urlparse(self.path)
        if parsed.path == '/':
            lab3d_file = ROOT_DIR / 'ui' / 'lab3d.html'
            return self.respond(200, lab3d_file.read_bytes(), 'text/html; charset=utf-8')

        if parsed.path == '/panel':
            index_file = ROOT_DIR / 'ui' / 'index.html'
            return self.respond(200, index_file.read_bytes(), 'text/html; charset=utf-8')

        if parsed.path == '/api/lab/state':
            return self.respond(200, get_lab_state())

        if parsed.path == '/api/status':
            return self.respond(200, get_system_status())

        if parsed.path == '/api/log':
            log_name = parse_qs(parsed.query).get('name', [''])[0]
            if log_name in ('threads', 'procs', 'fixed'):
                return self.respond(200, {'log': read_text_safe(LOG_DIR / f'{log_name}.log')[-4000:]})
            return self.respond(200, {'log': ''})

        self.respond(404, {'error': 'Not found'})

    def do_POST(self):
        if not self.is_host_allowed() or self.headers.get('X-OSLab') != '1':
            return self.respond(403, {'error': 'Forbidden: missing X-OSLab header'})

        try:
            content_len = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            return self.respond(400, {'out': 'invalid Content-Length'})
        if content_len < 0:
            return self.respond(400, {'out': 'invalid Content-Length'})
        if content_len > 5000:
            return self.respond(413, {'out': 'request body exceeds 5000 bytes'})

        try:
            body_payload = json.loads(self.rfile.read(content_len) or b'{}')
        except ValueError:
            return self.respond(400, {'out': 'invalid JSON'})
        if not isinstance(body_payload, dict):
            return self.respond(400, {'out': 'expected a JSON object'})

        try:
            if self.path == '/api/lab':
                result = handle_lab_action(body_payload)
            elif self.path == '/api/action':
                result = handle_control_action(body_payload)
            else:
                return self.respond(404, {'out': 'unknown endpoint'})
            self.respond(200, result)
        except Exception as e:
            self.respond(200, {'out': f'error: {e}'})


def cleanup_and_exit(signum=None, frame=None):
    """Graceful termination handler on SIGINT or SIGTERM."""
    print("\nShutting down Deadlock Lab server...")
    stop_managed_process()
    stop_all_workers()
    sys.exit(0)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8080
    print(f"OS Lab UI running at: http://127.0.0.1:{port}   (Press Ctrl+C to stop)")

    # Register termination signals for clean child process cleanup
    signal.signal(signal.SIGINT, cleanup_and_exit)
    try:
        signal.signal(signal.SIGTERM, cleanup_and_exit)
    except (ValueError, AttributeError):
        pass

    server = ThreadingHTTPServer(('127.0.0.1', port), LabHTTPRequestHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        cleanup_and_exit()


if __name__ == '__main__':
    main()
