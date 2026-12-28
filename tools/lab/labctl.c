/* SPDX-License-Identifier: GPL-2.0-or-later
 * Freestanding ARM Linux client for the QEMU-only LAB1 interface.
 * One controlling process at a time, one line of state per command.
 */
#include <asm/unistd.h>
#include <stdint.h>
#include "zv1_lab.h"
#include "zv1_radio.h"
#include "zv1_optics.h"

static volatile uint32_t *lab;
#define REG(offset) lab[(offset) / 4]

static long call(int nr, long a, long b, long c, long d, long e, long f)
{
    register long r0 asm("r0") = a, r1 asm("r1") = b, r2 asm("r2") = c;
    register long r3 asm("r3") = d, r4 asm("r4") = e, r5 asm("r5") = f;
    register long r7 asm("r7") = nr;
    asm volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3),
                 "r"(r4), "r"(r5), "r"(r7) : "memory", "cc");
    return r0;
}

#define sys(n,a,b,c) call(__NR_##n, (long)(a), (long)(b), (long)(c), 0, 0, 0)

static void fail(const char *message)
{
    unsigned n = 0;
    while (message[n]) {
        n++;
    }
    sys(write, 2, message, n);
    sys(exit, 64, 0, 0);
    __builtin_unreachable();
}

static void transfer(char *buf, unsigned len, int output)
{
    while (len) {
        long n = output ? sys(write, 1, buf, len) : sys(read, 0, buf, len);
        if (n == -4) {
            continue;
        }
        if (n <= 0) {
            fail(output ? "write failed\n" : "expected 19200 Y8 bytes\n");
        }
        buf += n;
        len -= n;
    }
}

static int equal(const char *a, const char *b)
{
    while (*a && *a == *b) {
        a++;
        b++;
    }
    return *a == *b;
}

static int number(const char *p, int lo, int hi)
{
    int neg = *p == '-';
    int v = 0;
    p += neg;
    if (!*p) {
        fail("missing integer\n");
    }
    for (; *p; p++) {
        if (*p < '0' || *p > '9' || v > 6553) {
            fail("invalid integer\n");
        }
        v = v * 10 + *p - '0';
    }
    v = neg ? -v : v;
    if (v < lo || v > hi) {
        fail("out of range\n");
    }
    return v;
}

static void map_lab(void)
{
    long fd = sys(open, "/dev/mem", 2, 0);
    if (fd < 0) {
        fail("no /dev/mem\n");
    }
    lab = (volatile uint32_t *)call(__NR_mmap2, 0, LAB_SIZE, 3, 1, fd,
                                    ZV1_LAB_BASE >> 12);
    sys(close, fd, 0, 0);
    if ((uintptr_t)lab >= 0xfffff001u || REG(LAB_ID) != ZV1_LAB_MAGIC) {
        fail("missing LAB1; set ZV1_LAB=1 or A7C_LAB=1 for the matching VM\n");
    }
}

static uint32_t frame[LAB_BYTES / 4];

/* Optional read-only CAMISP01 bridge. Average 4x4 linear-light pixels.
 * The Y8 result is for motion tests only; retain RGB16 for colour work.
 */
static void from_isp(uint8_t *pixels)
{
    static const uint32_t layout[] = {
        0x494d4143, 0x31305053, 1, 640, 480, 64, 4095,
        4096, 614400, 618496, 1843200, 2461696
    };
    long fd = sys(open, "/dev/mem", 0, 0);
    const uint32_t *p = (const uint32_t *)call(__NR_mmap2, 0, 2461696,
                                               1, 1, fd, 0x52000);
    sys(close, fd, 0, 0);
    if ((uintptr_t)p >= 0xfffff001u) {
        fail("cannot map CAMISP01\n");
    }
    for (unsigned i = 0; i < sizeof(layout) / sizeof(*layout); i++) {
        if (p[i] != layout[i]) {
            fail("missing CAMISP01; set CAMERA_ISP_INPUT at launch\n");
        }
    }
    const uint16_t *rgb = (const uint16_t *)((const char *)p + p[9]);
    for (unsigned y = 0; y < LAB_HEIGHT; y++) {
        for (unsigned x = 0; x < LAB_WIDTH; x++) {
            uint32_t sum = 0;
            for (unsigned j = 0; j < 4; j++) {
                const uint16_t *row = rgb + ((4 * y + j) * 640 + 4 * x) * 3;
                for (unsigned i = 0; i < 12; i += 3) {
                    sum += 54 * row[i] + 183 * row[i+1] + 19 * row[i+2];
                }
            }
            pixels[y * LAB_WIDTH + x] = (sum + 2048 * 257) / (4096 * 257);
        }
    }
}

static void load(const char *source)
{
    uint8_t *pixels = (uint8_t *)frame;
    if (equal(source, "load")) {
        char extra;
        long n;
        transfer((char *)frame, LAB_BYTES, 0);
        do {
            n = sys(read, 0, &extra, 1);
        } while (n == -4);
        if (n != 0) {
            fail("expected exactly 19200 Y8 bytes\n");
        }
    } else if (equal(source, "isp")) {
        from_isp(pixels);
    } else {
        int flat = equal(source, "flat");
        for (unsigned y = 0; y < LAB_HEIGHT; y++) {
            for (unsigned x = 0; x < LAB_WIDTH; x++) {
                /* A ramp plus sharp edges across every focus area. */
                unsigned v = ((x / 5 + y / 7) & 1) * 160 + (x + 2 * y) % 80;
                pixels[y * LAB_WIDTH + x] = flat ? 128 : v;
            }
        }
    }
    for (unsigned i = 0; i < LAB_BYTES / 4; i++) {
        REG(LAB_INPUT + i * 4) = frame[i];
    }
}

static void dump(unsigned offset)
{
    for (unsigned i = 0; i < LAB_BYTES / 4; i++) {
        frame[i] = REG(offset + i * 4);
    }
    transfer((char *)frame, LAB_BYTES, 1);
}

static char line[1024];
static unsigned used;

static void append(const char *p)
{
    while (*p) {
        if (used == sizeof(line)) {
            fail("status overflow\n");
        }
        line[used++] = *p++;
    }
}

static void field(const char *name, int64_t value)
{
    char buf[12];
    char *p = buf + sizeof(buf);
    uint32_t v = value < 0 ? -value : value;
    *--p = 0;
    do {
        *--p = '0' + v % 10;
        v /= 10;
    } while (v);
    append(" ");
    append(name);
    append(value < 0 ? "=-" : "=");
    append(p);
}

static void radio_status(void)
{
    static const char *const names[] = {
        [ZV1_RADIO_R_WIFI_ON] = "wifi",
        [ZV1_RADIO_R_WIFI_SEEN] = "aps",
        [ZV1_RADIO_R_WIFI_ID] = "ap",
        [ZV1_RADIO_R_BT_ON] = "bt",
        [ZV1_RADIO_R_BT_SEEN] = "peers",
        [ZV1_RADIO_R_BT_PAIRED] = "paired",
        [ZV1_RADIO_R_BT_ID] = "peer",
        [ZV1_RADIO_R_BT_PRESSES] = "presses",
        [ZV1_RADIO_R_AIRPLANE] = "airplane",
    };
    for (unsigned i = 0; i < sizeof(names) / sizeof(*names); i++) {
        field(names[i], REG(LAB_RADIO + 4 * i));
    }
}

static void scan_list(unsigned op)
{
    int wifi = op == ZV1_RADIO_WIFI_SCAN;
    unsigned index = wifi ? ZV1_RADIO_R_WIFI_SEEN : ZV1_RADIO_R_BT_SEEN;
    unsigned mask = REG(LAB_RADIO + 4 * index);
    for (unsigned id = 1; id <= ZV1_RADIO_MAX_ID; id++) {
        if (mask & (1u << (id - 1))) {
            append(wifi ? "AP" : "BT");
            field("id", id);
            append(" ");
            append(wifi ? zv1_radio_wifi_name(id) : zv1_radio_bt_name(id));
            append("\n");
        }
    }
}

static unsigned radio_command(int n, char **args, uint32_t *arg)
{
    static const struct {
        const char *group, *action;
        unsigned op;
        int param; /* -1 takes an ID */
    } commands[] = {
        {"wifi", "on", ZV1_RADIO_WIFI_POWER, 1},
        {"wifi", "off", ZV1_RADIO_WIFI_POWER, 0},
        {"wifi", "scan", ZV1_RADIO_WIFI_SCAN, 0},
        {"wifi", "connect", ZV1_RADIO_WIFI_CONNECT, -1},
        {"wifi", "disconnect", ZV1_RADIO_WIFI_DISCONNECT, 0},
        {"bt", "on", ZV1_RADIO_BT_POWER, 1},
        {"bt", "off", ZV1_RADIO_BT_POWER, 0},
        {"bt", "scan", ZV1_RADIO_BT_SCAN, 0},
        {"bt", "pair", ZV1_RADIO_BT_PAIR, -1},
        {"bt", "unpair", ZV1_RADIO_BT_UNPAIR, -1},
        {"bt", "connect", ZV1_RADIO_BT_CONNECT, -1},
        {"bt", "disconnect", ZV1_RADIO_BT_DISCONNECT, 0},
        {"bt", "press", ZV1_RADIO_BT_PRESS, 0},
        {"airplane", "on", ZV1_RADIO_AIRPLANE, 1},
        {"airplane", "off", ZV1_RADIO_AIRPLANE, 0},
        {"radio", "reset", ZV1_RADIO_RESET, 0},
    };
    for (unsigned i = 0; i < sizeof(commands) / sizeof(*commands); i++) {
        int p = commands[i].param;
        if (n == 2 + (p < 0) && equal(args[0], commands[i].group) &&
            equal(args[1], commands[i].action)) {
            *arg = p < 0 ? number(args[2], 0, 65535) : p;
            return commands[i].op;
        }
    }
    return 0;
}

static void optics_status(void)
{
    static const char *const names[] = {
        [ZV1_OPTICS_R_MODE] = "af",
        [ZV1_OPTICS_R_STATUS] = "focus",
        [ZV1_OPTICS_R_X] = "x",
        [ZV1_OPTICS_R_Y] = "y",
        [ZV1_OPTICS_R_TARGET] = "target",
        [ZV1_OPTICS_R_LENS] = "lens",
        [ZV1_OPTICS_R_STAB] = "stab",
        [ZV1_OPTICS_R_FRAME] = "frame",
        [ZV1_OPTICS_R_DX] = "dx",
        [ZV1_OPTICS_R_DY] = "dy",
        [ZV1_OPTICS_R_RX] = "rx",
        [ZV1_OPTICS_R_RY] = "ry",
        [ZV1_OPTICS_R_CONTRAST] = "contrast",
        [ZV1_OPTICS_R_SHARPNESS] = "sharpness",
        [ZV1_OPTICS_R_BLUR] = "blur",
        [ZV1_OPTICS_R_ERROR] = "error",
    };
    for (unsigned i = 0; i < sizeof(names) / sizeof(*names); i++) {
        uint32_t v = REG(LAB_OPTICS + 4 * i);
        if (i >= ZV1_OPTICS_R_DX && i <= ZV1_OPTICS_R_RY) {
            field(names[i], (int32_t)v);
        } else {
            field(names[i], v);
        }
    }
}

static unsigned optics_command(int n, char **args, uint32_t *arg)
{
    if (n == 1 && equal(args[0], "trigger")) {
        return ZV1_OPTICS_TRIGGER;
    }
    if (n == 2 && equal(args[0], "optics") && equal(args[1], "reset")) {
        return ZV1_OPTICS_RESET;
    }
    if (n == 2 && equal(args[0], "af")) {
        if (equal(args[1], "s")) {
            *arg = ZV1_OPTICS_AF_S;
        } else if (equal(args[1], "c")) {
            *arg = ZV1_OPTICS_AF_C;
        } else if (equal(args[1], "mf")) {
            *arg = ZV1_OPTICS_MF;
        } else {
            return 0;
        }
        return ZV1_OPTICS_SET_MODE;
    }
    if (n == 2 && equal(args[0], "stab")) {
        if (equal(args[1], "off")) {
            *arg = ZV1_OPTICS_OFF;
        } else if (equal(args[1], "standard")) {
            *arg = ZV1_OPTICS_STANDARD;
        } else if (equal(args[1], "active")) {
            *arg = ZV1_OPTICS_ACTIVE;
        } else {
            return 0;
        }
        return ZV1_OPTICS_SET_STAB;
    }
    if (n == 2 && (equal(args[0], "lens") || equal(args[0], "target"))) {
        *arg = number(args[1], 0, 65535);
        return equal(args[0], "lens") ? ZV1_OPTICS_SET_LENS : ZV1_OPTICS_SET_TARGET;
    }
    if (n == 3 && equal(args[0], "point")) {
        *arg = zv1_optics_pack(number(args[1], 0, 65535), number(args[2], 0, 65535));
        return ZV1_OPTICS_SET_POINT;
    }
    if (n == 3 && equal(args[0], "step")) {
        *arg = zv1_optics_pack(number(args[1], -32768, 32767),
                               number(args[2], -32768, 32767));
        return ZV1_OPTICS_FRAME;
    }
    return 0;
}

static int run(int n, char **args)
{
    unsigned op = 0, rc = 0;
    uint32_t arg = 0;
    const char *cmd = n ? args[0] : "";

    map_lab();
    if (n == 1 && (equal(cmd, "dump") || equal(cmd, "input"))) {
        dump(equal(cmd, "dump") ? LAB_OUTPUT : LAB_INPUT);
        return 0;
    }
    if (n == 1 && (equal(cmd, "load") || equal(cmd, "chart") ||
                   equal(cmd, "flat") || equal(cmd, "isp"))) {
        load(cmd);
    } else if (n != 1 || !equal(cmd, "status")) {
        op = radio_command(n, args, &arg);
        if (!op) {
            op = optics_command(n, args, &arg);
        }
        if (!op && !(n == 1 && equal(cmd, "reset"))) {
            fail("labctl: status/reset, wifi/bt/airplane/radio, chart/flat/isp/load, "
                 "af/point/target/lens/stab/trigger/step/optics, input/dump\n");
        }
        REG(LAB_ARG) = arg;
        REG(LAB_CMD) = op;
        rc = REG(LAB_RC);
        if (!rc && (op == ZV1_RADIO_WIFI_SCAN || op == ZV1_RADIO_BT_SCAN)) {
            scan_list(op);
        }
    }
    append("LAB1");
    field("seq", REG(LAB_SEQ));
    field("op", REG(LAB_CMD));
    field("rc", REG(LAB_RC));
    radio_status();
    optics_status();
    append("\n");
    transfer(line, used, 1);
    return rc;
}

asm(".global _start\n_start: mov r0, sp\n b guest_main");
void guest_main(long *stack)
{
    sys(exit, run(stack[0] - 1, (char **)(stack + 2)), 0, 0);
    __builtin_unreachable();
}
