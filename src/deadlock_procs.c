/*
 * deadlock_procs.c - Reproducible process-level deadlock using file locks.
 *
 * Concepts demonstrated:
 *   - Process Concurrency: Forking independent child processes with separate address spaces.
 *   - Kernel File Locking: Using flock() with LOCK_EX (exclusive lock).
 *   - Kernel Detection Limitations: Unlike fcntl(F_SETLK) which can return EDEADLK
 *     in some POSIX implementations, BSD flock() never detects deadlocks; processes
 *     block indefinitely in the kernel (wchan shows flock_lock_inode_wait).
 *   - Recovery: Demonstrates parent waiting for child status; when a victim child
 *     is terminated with SIGTERM, flock() cleans up its locks, allowing the survivor
 *     process to proceed.
 *
 * Build:
 *   gcc -Wall -O1 -o build/deadlock_procs src/deadlock_procs.c
 *
 * Run:
 *   ./build/deadlock_procs
 */

#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/file.h>
#include <sys/wait.h>
#include <unistd.h>

/* Worker process logic: attempts to acquire lock on file1, then file2 */
static void child_worker(const char *name, const char *file1, const char *file2) {
    int fd1 = open(file1, O_CREAT | O_RDWR, 0644);
    if (fd1 < 0) {
        perror("open file1");
        exit(1);
    }

    int fd2 = open(file2, O_CREAT | O_RDWR, 0644);
    if (fd2 < 0) {
        perror("open file2");
        close(fd1);
        exit(1);
    }

    /* Acquire first lock */
    if (flock(fd1, LOCK_EX) != 0) {
        perror("flock file1");
        close(fd1);
        close(fd2);
        exit(1);
    }
    printf("[%s pid=%d] holds %s\n", name, getpid(), file1);
    fflush(stdout);

    /* Sleep introduces window for the sibling process to acquire its first lock */
    sleep(1);

    /* Request second lock (blocks if held by sibling) */
    printf("[%s] wants %s ...\n", name, file2);
    fflush(stdout);

    if (flock(fd2, LOCK_EX) != 0) {
        perror("flock file2");
        flock(fd1, LOCK_UN);
        close(fd1);
        close(fd2);
        exit(1);
    }

    /* Critical section (reached only after recovery or when no deadlock exists) */
    printf("[%s] got both\n", name);
    fflush(stdout);

    flock(fd2, LOCK_UN);
    flock(fd1, LOCK_UN);
    close(fd2);
    close(fd1);
    exit(0);
}

int main(void) {
    const char *lock_file_A = "/tmp/oslab_A.lock";
    const char *lock_file_B = "/tmp/oslab_B.lock";

    printf("parent pid=%d\n", getpid());
    fflush(stdout);

    /* Child 1: locks A, then requests B */
    pid_t pid1 = fork();
    if (pid1 < 0) {
        perror("fork child 1");
        return 1;
    }
    if (pid1 == 0) {
        child_worker("P1", lock_file_A, lock_file_B);
    }

    /* Child 2: locks B, then requests A (circular dependency) */
    pid_t pid2 = fork();
    if (pid2 < 0) {
        perror("fork child 2");
        return 1;
    }
    if (pid2 == 0) {
        child_worker("P2", lock_file_B, lock_file_A);
    }

    /* Parent monitors child completion and recovery signals */
    int status;
    while (wait(&status) > 0) {
        if (WIFSIGNALED(status)) {
            printf("child killed by signal %d (recovery victim)\n", WTERMSIG(status));
        } else {
            printf("child finished normally (status %d)\n", WEXITSTATUS(status));
        }
        fflush(stdout);
    }

    puts("all children done");
    return 0;
}
