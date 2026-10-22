/*
 * oslab_hello.c - Introductory Linux Kernel Module for Phase 4.
 *
 * Concepts demonstrated:
 *   - Kernel Space vs User Space: Code running in Ring 0 with kernel privileges.
 *   - Module Lifecycle: Initialization (module_init) and cleanup (module_exit).
 *   - Kernel Logging: Output to the kernel ring buffer using pr_info(), visible via dmesg.
 *
 * Compilation & Testing (Run inside an Ubuntu VM with kernel headers installed):
 *   make -C kmod
 *   sudo insmod kmod/oslab_hello.ko
 *   dmesg | tail -n 5
 *   sudo rmmod oslab_hello
 *   dmesg | tail -n 5
 */

#include <linux/init.h>
#include <linux/module.h>
#include <linux/kernel.h>

MODULE_LICENSE("GPL");
MODULE_AUTHOR("OS Lab Team");
MODULE_DESCRIPTION("Deadlock Lab Introduction Kernel Module");
MODULE_VERSION("1.0");

/* Module initialization callback (invoked when module is inserted into kernel) */
static int __init oslab_hello_init(void) {
    pr_info("oslab: Linux Deadlock Lab kernel module loaded successfully\n");
    return 0;
}

/* Module cleanup callback (invoked when module is removed from kernel) */
static void __exit oslab_hello_exit(void) {
    pr_info("oslab: Linux Deadlock Lab kernel module unloaded cleanly\n");
}

module_init(oslab_hello_init);
module_exit(oslab_hello_exit);
