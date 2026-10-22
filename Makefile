# Linux Deadlock Lab - Top-Level Makefile
CC ?= gcc
CFLAGS ?= -Wall -Wextra -O1 -std=gnu11

TARGETS = build/deadlock_threads \
          build/deadlock_fixed \
          build/deadlock_procs \
          build/banker \
          build/libdlwatch.so

.PHONY: all clean test

all: $(TARGETS)

build:
	mkdir -p build

build/deadlock_threads: src/deadlock_threads.c | build
	$(CC) $(CFLAGS) -pthread -o $@ $<

build/deadlock_fixed: src/deadlock_fixed.c | build
	$(CC) $(CFLAGS) -pthread -o $@ $<

build/deadlock_procs: src/deadlock_procs.c | build
	$(CC) $(CFLAGS) -o $@ $<

build/banker: src/banker.c | build
	$(CC) $(CFLAGS) -o $@ $<

build/libdlwatch.so: src/dlwatch.c | build
	$(CC) $(CFLAGS) -shared -fPIC -o $@ $< -ldl -pthread

test: all
	@echo "Running Banker's algorithm safe-state test..."
	./build/banker < data/safe.txt
	@echo "Running Banker's algorithm unsafe-state test..."
	! ./build/banker < data/unsafe.txt >/dev/null 2>&1
	@echo "Banker tests passed."

clean:
	rm -rf build /tmp/oslab_*
