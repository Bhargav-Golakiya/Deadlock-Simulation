/*
 * dlwatch.c - LD_PRELOAD runtime deadlock detector for pthread mutexes.
 *
 * Concepts demonstrated:
 *   - Deadlock Detection: Runtime wait-for graph construction and cycle detection.
 *   - Dynamic Interception: Overriding pthread_mutex_lock/unlock via dlsym(RTLD_NEXT).
 *   - Deadlock Recovery: Process termination via SIGTERM when DLWATCH_ACTION=kill.
 *
 * Build:
 *   gcc -Wall -O1 -shared -fPIC -o build/libdlwatch.so src/dlwatch.c -ldl -pthread
 *
 * Usage:
 *   LD_PRELOAD=./build/libdlwatch.so ./build/deadlock_threads
 *   LD_PRELOAD=./build/libdlwatch.so DLWATCH_ACTION=kill ./build/deadlock_threads
 */

#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/syscall.h>

#define MAX_MUTEXES 256
#define MAX_THREADS 64

/* Real pthread function pointers retrieved via dlsym */
static int (*real_mutex_lock)(pthread_mutex_t *) = NULL;
static int (*real_mutex_unlock)(pthread_mutex_t *) = NULL;
static int (*real_mutex_trylock)(pthread_mutex_t *) = NULL;

/* Internal mutex protecting tracking data structures */
static pthread_mutex_t tracker_lock = PTHREAD_MUTEX_INITIALIZER;

/* Mutex tracking table: which thread currently owns each mutex */
static void *tracked_mutexes[MAX_MUTEXES];
static long mutex_owners[MAX_MUTEXES];
static int num_mutexes = 0;

/* Thread tracking table: which mutex each thread is currently waiting for */
static long tracked_threads[MAX_THREADS];
static void *thread_waiting_for[MAX_THREADS];
static int num_threads = 0;

static long get_current_tid(void) {
    return (long)syscall(SYS_gettid);
}

/* Resolve real pthread library symbols once */
static void init_real_functions(void) {
    if (real_mutex_lock != NULL) {
        return;
    }
    real_mutex_lock = dlsym(RTLD_NEXT, "pthread_mutex_lock");
    real_mutex_unlock = dlsym(RTLD_NEXT, "pthread_mutex_unlock");
    real_mutex_trylock = dlsym(RTLD_NEXT, "pthread_mutex_trylock");
}

/* Read-only lookup for a mutex; returns index or -1 */
static int find_mutex_index(const void *mutex) {
    for (int i = 0; i < num_mutexes; i++) {
        if (tracked_mutexes[i] == mutex) {
            return i;
        }
    }
    return -1;
}

/* Find or register a mutex in the tracking table */
static int get_or_add_mutex(void *mutex) {
    int idx = find_mutex_index(mutex);
    if (idx >= 0) {
        return idx;
    }
    if (num_mutexes < MAX_MUTEXES) {
        tracked_mutexes[num_mutexes] = mutex;
        mutex_owners[num_mutexes] = 0;
        return num_mutexes++;
    }
    return -1;
}

/* Read-only lookup for a thread; returns index or -1 */
static int find_thread_index(long tid) {
    for (int i = 0; i < num_threads; i++) {
        if (tracked_threads[i] == tid) {
            return i;
        }
    }
    return -1;
}

/* Find or register a thread in the tracking table */
static int get_or_add_thread(long tid) {
    int idx = find_thread_index(tid);
    if (idx >= 0) {
        return idx;
    }
    if (num_threads < MAX_THREADS) {
        tracked_threads[num_threads] = tid;
        thread_waiting_for[num_threads] = NULL;
        return num_threads++;
    }
    return -1;
}

/*
 * Intercepted pthread_mutex_lock:
 * 1. Record that current thread is waiting for mutex 'm'.
 * 2. Call real pthread_mutex_lock (blocks if held by another thread).
 * 3. Clear waiting state and record current thread as owner.
 */
int pthread_mutex_lock(pthread_mutex_t *m) {
    init_real_functions();
    long tid = get_current_tid();

    real_mutex_lock(&tracker_lock);
    int thread_idx = get_or_add_thread(tid);
    if (thread_idx >= 0) {
        thread_waiting_for[thread_idx] = m;
    }
    get_or_add_mutex(m);
    real_mutex_unlock(&tracker_lock);

    int result = real_mutex_lock(m);

    real_mutex_lock(&tracker_lock);
    if (thread_idx >= 0) {
        thread_waiting_for[thread_idx] = NULL;
    }
    int mutex_idx = get_or_add_mutex(m);
    if (result == 0 && mutex_idx >= 0) {
        mutex_owners[mutex_idx] = tid;
    }
    real_mutex_unlock(&tracker_lock);

    return result;
}

/* Intercepted pthread_mutex_trylock */
int pthread_mutex_trylock(pthread_mutex_t *m) {
    init_real_functions();
    int result = real_mutex_trylock(m);
    if (result == 0) {
        real_mutex_lock(&tracker_lock);
        int mutex_idx = get_or_add_mutex(m);
        if (mutex_idx >= 0) {
            mutex_owners[mutex_idx] = get_current_tid();
        }
        real_mutex_unlock(&tracker_lock);
    }
    return result;
}

/* Intercepted pthread_mutex_unlock: release ownership */
int pthread_mutex_unlock(pthread_mutex_t *m) {
    init_real_functions();
    real_mutex_lock(&tracker_lock);
    int mutex_idx = find_mutex_index(m);
    if (mutex_idx >= 0) {
        mutex_owners[mutex_idx] = 0;
    }
    real_mutex_unlock(&tracker_lock);

    return real_mutex_unlock(m);
}

/*
 * Cycle detection in the wait-for graph:
 * Follows edges: thread T -> waits for mutex M -> owned by thread T' -> ...
 * Purely read-only: does NOT insert new entries into tables.
 * Returns the cycle length, or 0 if no cycle was found.
 */
static int find_cycle(long *cycle_threads, void **cycle_mutexes) {
    for (int start = 0; start < num_threads; start++) {
        long current_thread = tracked_threads[start];
        int path_len = 0;
        long thread_path[MAX_THREADS];
        void *mutex_path[MAX_THREADS];

        for (int step = 0; step < num_threads; step++) {
            if (path_len >= MAX_THREADS) {
                break;
            }

            int t_idx = find_thread_index(current_thread);
            if (t_idx < 0 || thread_waiting_for[t_idx] == NULL) {
                break;
            }

            void *waiting_mutex = thread_waiting_for[t_idx];
            int m_idx = find_mutex_index(waiting_mutex);
            if (m_idx < 0 || mutex_owners[m_idx] == 0) {
                break;
            }

            thread_path[path_len] = current_thread;
            mutex_path[path_len] = waiting_mutex;
            path_len++;

            long owner_thread = mutex_owners[m_idx];

            /* Check if we reached a thread already in our path -> cycle found */
            for (int j = 0; j < path_len; j++) {
                if (thread_path[j] == owner_thread) {
                    int cycle_count = 0;
                    for (int q = j; q < path_len; q++) {
                        cycle_threads[cycle_count] = thread_path[q];
                        cycle_mutexes[cycle_count] = mutex_path[q];
                        cycle_count++;
                    }
                    return cycle_count;
                }
            }

            current_thread = owner_thread;
        }
    }
    return 0;
}

/*
 * Background watchdog thread:
 * Periodically checks for circular wait conditions in the wait-for graph.
 */
static void *watchdog_thread(void *arg) {
    (void)arg;
    const char *action = getenv("DLWATCH_ACTION");
    long last_cycle_signature = -1;
    int stable_count = 0;

    for (;;) {
        usleep(500000); /* 500ms check interval */

        long cycle_threads[MAX_THREADS];
        void *cycle_mutexes[MAX_THREADS];

        real_mutex_lock(&tracker_lock);
        int cycle_len = find_cycle(cycle_threads, cycle_mutexes);
        real_mutex_unlock(&tracker_lock);

        if (cycle_len == 0) {
            stable_count = 0;
            last_cycle_signature = -1;
            continue;
        }

        /* 2-tick stability check to avoid false alarms during transient locks */
        long current_signature = cycle_threads[0];
        if (current_signature == last_cycle_signature) {
            stable_count++;
        } else {
            last_cycle_signature = current_signature;
            stable_count = 1;
        }

        if (stable_count < 2) {
            continue;
        }

        pid_t current_pid = getpid();
        fprintf(stderr, "\n=== DLWATCH: DEADLOCK DETECTED (circular wait, pid %d) ===\n", current_pid);

        /* Write deadlock report for ui/server.py and monitoring scripts */
        FILE *json_file = fopen("/tmp/oslab_deadlock.json", "w");
        if (json_file != NULL) {
            fprintf(json_file, "{\"pid\":%d,\"cycle\":[", current_pid);
        }

        for (int i = 0; i < cycle_len; i++) {
            long next_thread = cycle_threads[(i + 1) % cycle_len];
            fprintf(stderr, "  thread %ld waits for mutex %p held by thread %ld\n",
                    cycle_threads[i], cycle_mutexes[i], next_thread);

            if (json_file != NULL) {
                fprintf(json_file, "%s{\"thread\":%ld,\"waits_mutex\":\"%p\",\"held_by\":%ld}",
                        (i > 0) ? "," : "", cycle_threads[i], cycle_mutexes[i], next_thread);
            }
        }

        fprintf(stderr, "  cycle: ");
        for (int i = 0; i < cycle_len; i++) {
            fprintf(stderr, "T%ld -> M%p -> ", cycle_threads[i], cycle_mutexes[i]);
        }
        fprintf(stderr, "T%ld\n", cycle_threads[0]);

        if (json_file != NULL) {
            fprintf(json_file, "]}\n");
            fclose(json_file);
        }

        if (action != NULL && strcmp(action, "kill") == 0) {
            fprintf(stderr, "  RECOVERY: terminating process %d (threads cannot be safely preempted individually)\n",
                    current_pid);
            kill(current_pid, SIGTERM);
            return NULL;
        } else {
            fprintf(stderr, "  (set DLWATCH_ACTION=kill to auto-recover via process termination)\n");
            sleep(3600);
        }
    }

    return NULL;
}

/*
 * Library constructor:
 * Runs automatically when libdlwatch.so is loaded via LD_PRELOAD.
 */
__attribute__((constructor))
static void dlwatch_init(void) {
    init_real_functions();
    pthread_t tid;
    int (*real_pthread_create)(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *) =
        dlsym(RTLD_NEXT, "pthread_create");

    if (real_pthread_create != NULL) {
        real_pthread_create(&tid, NULL, watchdog_thread, NULL);
    }
}
