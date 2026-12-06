/*
 * banker.c - Dijkstra's Banker's Algorithm for Deadlock Avoidance.
 *
 * Concepts demonstrated:
 *   - Deadlock Avoidance: The system evaluates resource allocations dynamically.
 *   - Safe State: A state is safe if there exists at least one sequence <P_1, ..., P_n>
 *     in which all processes can eventually obtain their maximum resources and finish.
 *   - Need Matrix: Need[i][j] = Max[i][j] - Allocation[i][j].
 *   - Safety Algorithm: Uses a Work vector initialized to Available and simulates
 *     releasing resources as processes satisfy Need <= Work.
 *
 * Input format (stdin):
 *   <n_processes> <m_resources>
 *   <Allocation matrix: n rows x m columns>
 *   <Max matrix: n rows x m columns>
 *   <Available vector: 1 row x m columns>
 *
 * Build:
 *   gcc -Wall -O1 -o build/banker src/banker.c
 *
 * Run:
 *   ./build/banker < data/safe.txt
 *   ./build/banker < data/unsafe.txt
 */

#include <stdio.h>
#include <stdbool.h>

#define MAX_PROCESSES 16
#define MAX_RESOURCES 16

/* Read an n x m matrix from stdin, returning true on success */
static bool read_matrix(int rows, int cols, int matrix[MAX_PROCESSES][MAX_RESOURCES], const char *name) {
    for (int i = 0; i < rows; i++) {
        for (int j = 0; j < cols; j++) {
            if (scanf("%d", &matrix[i][j]) != 1) {
                fprintf(stderr, "Error: Failed to read %s matrix at [%d][%d]\n", name, i, j);
                return false;
            }
            if (matrix[i][j] < 0) {
                fprintf(stderr, "Error: Negative value in %s matrix at [%d][%d]\n", name, i, j);
                return false;
            }
        }
    }
    return true;
}

/* Read an m-element vector from stdin, returning true on success */
static bool read_vector(int cols, int vector[MAX_RESOURCES], const char *name) {
    for (int j = 0; j < cols; j++) {
        if (scanf("%d", &vector[j]) != 1) {
            fprintf(stderr, "Error: Failed to read %s vector at [%d]\n", name, j);
            return false;
        }
        if (vector[j] < 0) {
            fprintf(stderr, "Error: Negative value in %s vector at [%d]\n", name, j);
            return false;
        }
    }
    return true;
}

int main(void) {
    int num_processes = 0;
    int num_resources = 0;

    if (scanf("%d %d", &num_processes, &num_resources) != 2) {
        fprintf(stderr, "Error: Expected process and resource counts (e.g. '4 4')\n");
        return 1;
    }

    if (num_processes <= 0 || num_processes > MAX_PROCESSES ||
        num_resources <= 0 || num_resources > MAX_RESOURCES) {
        fprintf(stderr, "Error: Process count (1-%d) and resource count (1-%d) out of range\n",
                MAX_PROCESSES, MAX_RESOURCES);
        return 1;
    }

    int allocation[MAX_PROCESSES][MAX_RESOURCES];
    int max[MAX_PROCESSES][MAX_RESOURCES];
    int need[MAX_PROCESSES][MAX_RESOURCES];
    int available[MAX_RESOURCES];
    long long work[MAX_RESOURCES];
    bool finish[MAX_PROCESSES] = { false };
    int safe_sequence[MAX_PROCESSES];
    int finished_count = 0;

    if (!read_matrix(num_processes, num_resources, allocation, "Allocation")) {
        return 1;
    }
    if (!read_matrix(num_processes, num_resources, max, "Max")) {
        return 1;
    }
    if (!read_vector(num_resources, available, "Available")) {
        return 1;
    }
    for (int j = 0; j < num_resources; j++) {
        work[j] = available[j];
    }

    /* Compute and print the Need matrix: Need = Max - Allocation */
    for (int i = 0; i < num_processes; i++) {
        printf("Need P%d:", i + 1);
        for (int j = 0; j < num_resources; j++) {
            if (allocation[i][j] > max[i][j]) {
                fprintf(stderr, "\nError: Allocation exceeds Max for P%d on resource %d (%d > %d)\n",
                        i + 1, j + 1, allocation[i][j], max[i][j]);
                return 1;
            }
            need[i][j] = max[i][j] - allocation[i][j];
            printf(" %d", need[i][j]);
        }
        printf("\n");
    }

    /* Safety algorithm loop: find process i where finish[i] == false and Need[i] <= Work */
    bool progress = true;
    while (progress) {
        progress = false;
        for (int i = 0; i < num_processes; i++) {
            if (!finish[i]) {
                bool can_finish = true;
                for (int j = 0; j < num_resources; j++) {
                    if (need[i][j] > work[j]) {
                        can_finish = false;
                        break;
                    }
                }

                if (can_finish) {
                    printf("P%d can finish: Need<=Work, Work += Alloc ->", i + 1);
                    for (int j = 0; j < num_resources; j++) {
                        work[j] += allocation[i][j];
                        printf(" %lld", work[j]);
                    }
                    printf("\n");

                    finish[i] = true;
                    safe_sequence[finished_count++] = i + 1;
                    progress = true;
                }
            }
        }
    }

    /* Result evaluation */
    if (finished_count == num_processes) {
        printf("SAFE sequence: ");
        for (int i = 0; i < num_processes; i++) {
            printf("P%d%s", safe_sequence[i], (i < num_processes - 1) ? " -> " : "\n");
        }
        return 0;
    } else {
        printf("UNSAFE: no safe sequence (deadlock possible)\n");
        return 1;
    }
}
