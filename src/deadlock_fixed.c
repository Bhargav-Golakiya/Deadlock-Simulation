/*
 * deadlock_fixed.c - Deadlock prevention via strict global lock hierarchy.
 *
 * Concepts demonstrated:
 *   - Deadlock Prevention: Eliminating at least one of the four necessary conditions
 *     at design time. Here, we break the "Circular Wait" condition.
 *   - Global Lock Ordering: All threads are required to acquire resources in a predefined,
 *     monotonically increasing order: Lock A (resource 1) -> Lock B (resource 2).
 *   - Result: Both threads request A before B, eliminating circular dependency.
 *
 * Build:
 *   gcc -Wall -O1 -pthread -o build/deadlock_fixed src/deadlock_fixed.c
 *
 * Run:
 *   ./build/deadlock_fixed   (runs to completion cleanly without blocking)
 */

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

/* Global resources: resource A is ordered before resource B (A < B) */
static pthread_mutex_t mutex_A = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t mutex_B = PTHREAD_MUTEX_INITIALIZER;

/* Both threads execute this worker, enforcing the same acquisition order: A then B */
static void *ordered_worker(void *arg) {
    const char *thread_name = (const char *)arg;

    /* Step 1: Always acquire mutex A first */
    pthread_mutex_lock(&mutex_A);
    printf("[%s] holds A\n", thread_name);
    fflush(stdout);

    sleep(1);

    /* Step 2: Acquire mutex B second */
    pthread_mutex_lock(&mutex_B);
    printf("[%s] got A and B\n", thread_name);
    fflush(stdout);

    /* Step 3: Release locks in reverse order of acquisition */
    pthread_mutex_unlock(&mutex_B);
    pthread_mutex_unlock(&mutex_A);

    return NULL;
}

int main(void) {
    pthread_t thread1, thread2;

    if (pthread_create(&thread1, NULL, ordered_worker, "T1") != 0) {
        perror("pthread_create thread1");
        return 1;
    }
    if (pthread_create(&thread2, NULL, ordered_worker, "T2") != 0) {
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

    puts("finished: no deadlock (lock ordering)");
    return 0;
}
