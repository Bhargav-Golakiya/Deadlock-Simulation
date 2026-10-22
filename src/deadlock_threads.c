/*
 * deadlock_threads.c - Reproducible thread deadlock using POSIX mutexes.
 *
 * Concepts demonstrated:
 *   - The Four Coffman Conditions for Deadlock:
 *       1. Mutual Exclusion: Mutexes A and B can each be held by only one thread.
 *       2. Hold and Wait: T1 holds A while requesting B; T2 holds B while requesting A.
 *       3. No Preemption: Mutexes cannot be forcibly reclaimed from a thread.
 *       4. Circular Wait: T1 -> waits for B (held by T2) -> waits for A (held by T1).
 *   - Kernel State: Both threads block in the kernel futex system call (futex_wait).
 *
 * Build:
 *   gcc -Wall -O1 -pthread -o build/deadlock_threads src/deadlock_threads.c
 *
 * Run:
 *   ./build/deadlock_threads   (hangs indefinitely due to deadlock; terminate with Ctrl+C)
 */

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/syscall.h>

/* Two shared resources protected by standard POSIX mutexes */
static pthread_mutex_t mutex_A = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t mutex_B = PTHREAD_MUTEX_INITIALIZER;

/* Retrieve kernel thread ID (TID) for diagnostics */
static long get_kernel_tid(void) {
    return (long)syscall(SYS_gettid);
}

/* Thread 1: Acquires mutex A first, then requests mutex B */
static void *thread_1_worker(void *arg) {
    pthread_mutex_lock(&mutex_A);
    printf("[T1 tid=%ld] holds A\n", get_kernel_tid());
    fflush(stdout);

    /* Sleep introduces an intentional scheduling window so T2 can acquire B */
    sleep(1);

    printf("[T1] wants B...\n");
    fflush(stdout);
    pthread_mutex_lock(&mutex_B);

    /* Critical section (unreachable when deadlocked) */
    printf("[T1] got both\n");
    pthread_mutex_unlock(&mutex_B);
    pthread_mutex_unlock(&mutex_A);
    return arg;
}

/* Thread 2: Acquires mutex B first, then requests mutex A (inverted order) */
static void *thread_2_worker(void *arg) {
    pthread_mutex_lock(&mutex_B);
    printf("[T2 tid=%ld] holds B\n", get_kernel_tid());
    fflush(stdout);

    /* Sleep introduces an intentional scheduling window so T1 can acquire A */
    sleep(1);

    printf("[T2] wants A...\n");
    fflush(stdout);
    pthread_mutex_lock(&mutex_A);

    /* Critical section (unreachable when deadlocked) */
    printf("[T2] got both\n");
    pthread_mutex_unlock(&mutex_A);
    pthread_mutex_unlock(&mutex_B);
    return arg;
}

int main(void) {
    printf("pid=%d\n", getpid());
    fflush(stdout);

    pthread_t thread1, thread2;

    if (pthread_create(&thread1, NULL, thread_1_worker, NULL) != 0) {
        perror("pthread_create thread1");
        return 1;
    }

    if (pthread_create(&thread2, NULL, thread_2_worker, NULL) != 0) {
        perror("pthread_create thread2");
        return 1;
    }

    if (pthread_join(thread1, NULL) != 0) {
        perror("pthread_join thread1");
        return 1;
    }
    if (pthread_join(thread2, NULL) != 0) {
        perror("pthread_join thread2");
        return 1;
    }

    puts("finished (no deadlock)");
    return 0;
}
