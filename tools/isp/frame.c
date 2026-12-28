/* SPDX-License-Identifier: GPL-2.0-or-later
 * QEMU ARM Linux only. Stream a frozen pre-ISP frame to stdout without libc.
 */
#include <asm/unistd.h>
#include <stdint.h>

static long call(int nr, long a, long b, long c, long d, long e, long f)
{
    register long r0 asm("r0") = a, r1 asm("r1") = b, r2 asm("r2") = c;
    register long r3 asm("r3") = d, r4 asm("r4") = e, r5 asm("r5") = f;
    register long r7 asm("r7") = nr;
    asm volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3),
                 "r"(r4), "r"(r5), "r"(r7) : "memory", "cc");
    return r0;
}

static int equal(const char *a, const char *b)
{
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}

static int stream(long *stack)
{
    const char *arg = stack[0] == 2 ? (const char *)stack[2] : "";
    int raw = equal(arg, "raw");
    if (!raw && !equal(arg, "rgb")) return 2;
    long fd = call(__NR_open, (long)"/dev/mem", 0, 0, 0, 0, 0);
    if (fd < 0) return 3;
    const uint32_t *p = (const uint32_t *)call(__NR_mmap2, 0, 2461696,
                                             1, 1, fd, 0x52000);
    if ((uintptr_t)p >= 0xfffff001u) return 4;
    static const uint32_t layout[] = {
        0x494d4143, 0x31305053, 1, 640, 480, 64, 4095,
        4096, 614400, 618496, 1843200, 2461696
    };
    for (unsigned i = 0; i < sizeof(layout) / sizeof(*layout); i++) {
        if (p[i] != layout[i]) return 5;
    }
    const char *data = (const char *)p + p[raw ? 7 : 9];
    unsigned size = p[raw ? 8 : 10];
    while (size) {
        long n = call(__NR_write, 1, (long)data, size, 0, 0, 0);
        if (n == -4) continue;
        if (n <= 0) return 6;
        data += n;
        size -= n;
    }
    return 0;
}

asm(".global _start\n_start: mov r0, sp\n b guest_main");
void guest_main(long *stack)
{
    call(__NR_exit, stream(stack), 0, 0, 0, 0, 0);
    __builtin_unreachable();
}
