/* SPDX-License-Identifier: GPL-2.0-or-later
 * ARM Linux guest helper for CAMERA_SD_MODE=dev, QEMU only.
 * Expose the first FAT32 partition of the development SDHCI as a single
 * FUSE file. Linux loop + vfat then handle directories and file allocation.
 * No host directory, native reader, eMMC or camera backup is mapped here.
 */
#include <asm/unistd.h>
#include <asm/stat.h>
#include <linux/fuse.h>
#include <linux/loop.h>
#include <stdint.h>

#define RAW_DIR "/mnt/sdhost"
#define MNT "/mnt/sd"
#define LOOP "/dev/loop7"
#define BASE 0x51000000
#define REG(n) host[(n) / 4]
typedef uint32_t u32;
static volatile u32 *host;
static u32 start, sectors;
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
#define msg(s) sys(write, 1, s, sizeof(s) - 1)
static void hex(u32 v)
{
    char b[9];
    for (int i = 7; i >= 0; --i, v >>= 4) b[i] = "0123456789abcdef"[v & 15];
    b[8] = '\n';
    sys(write, 1, b, sizeof(b));
}
static void die(const char *what, long rc)
{
    int n = 0;
    while (what[n]) n++;
    msg("sdslot: ");
    sys(write, 1, what, n);
    msg(" ");
    hex(rc);
    sys(exit, 1, 0, 0);
    __builtin_unreachable();
}
static int check(const char *name, long rc)
{
    if (rc < 0) die(name, rc);
    return rc;
}
static int request(unsigned cmd, u32 arg, unsigned response, u32 mode)
{
    REG(0x30) = ~0u;
    REG(0x08) = arg;
    REG(0x0c) = cmd << 24 | response << 16 | mode;
    u32 status = REG(0x30);
    if ((status & 0xffff8001) != 1) {
        msg("SD command "); hex(cmd);
        msg("SD status "); hex(status);
        return -5;
    }
    return 0;
}
static u32 command(unsigned cmd, u32 arg, unsigned response)
{
    if (request(cmd, arg, response, 0)) die("command", cmd);
    return REG(0x10);
}
/* The emulated host completes a polled PIO word synchronously. */
static int sector(u32 lba, u32 *buf, int write)
{
    REG(4) = (1u << 16) | 512;
    if (request(write ? 24 : 17, lba, 0x3a, write ? 2 : 0x12) ||
        (REG(0x10) & 0xfdffe008u) ||
        !(REG(0x24) & (write ? 0x400 : 0x800))) return -5;
    for (int i = 0; i < 128; i++) {
        if (write) REG(0x20) = buf[i];
        else buf[i] = REG(0x20);
    }
    return (REG(0x30) & 0xffff8002) == 2 ? 0 : -5;
}
static u32 little(const unsigned char *p)
{
    return p[0] | (u32)p[1] << 8 | (u32)p[2] << 16 | (u32)p[3] << 24;
}
static void init_card(void)
{
    int fd = check("mem", sys(open, "/dev/mem", 2, 0));
    host = (volatile u32 *)call(__NR_mmap2, 0, 4096, 3, 1, fd, BASE >> 12);
    if ((u32)host >= 0xfffff001u) die("map", (long)host);
    sys(close, fd, 0, 0);
    if (REG(0x40) != 0x05e830b0 || !(REG(0x24) & 0x10000)) {
        die("no development SDHCI", REG(0x40));
    }
    REG(0x2c) = 1u << 24;
    REG(0x28) = 0x0f00;
    REG(0x2c) = 0xe0005;
    REG(0x34) = 0xffff0033;
    REG(0x38) = 0;
    command(0, 0, 0);
    if (command(8, 0x1aa, 0x1a) != 0x1aa) die("CMD8", REG(0x10));
    for (int i = 0; ; i++) {
        command(55, 0, 0x1a);
        u32 ocr = command(41, 0x40ff8000, 2);
        if ((ocr >> 30) == 3) break;
        if (i >= 99) die("SDHC OCR", ocr);
        u32 ts[] = {0, 1000000};
        sys(nanosleep, ts, 0, 0);
    }
    command(2, 0, 9);
    u32 rca = command(3, 0, 0x1a) & 0xffff0000;
    command(9, rca, 9);
    /* R2 omits the CRC byte, C_SIZE[69:48] becomes RSPREG1[29:8]. */
    u32 capacity = (((REG(0x14) >> 8) & 0x3fffff) + 1) << 10;
    command(7, rca, 0x1b);
    command(16, 512, 0x1a);
    u32 block[128];
    const unsigned char *p = (const unsigned char *)block;
    check("MBR", sector(0, block, 0));
    start = little(p + 454);
    sectors = little(p + 458);
    if (p[510] != 85 || p[511] != 170 || (p[450] != 12 && p[450] != 11) ||
        !start || !sectors || start >= capacity || sectors > capacity - start) {
        die("invalid MBR or capacity", capacity);
    }
    check("VBR", sector(start, block, 0));
    if (p[11] || p[12] != 2 || p[510] != 85 || p[511] != 170 ||
        little(p + 32) > sectors) die("invalid FAT32 partition", start);
    msg("SDHC start "); hex(start);
    msg("SDHC sectors "); hex(sectors);
}
static void attr(struct fuse_attr *a, int file)
{
    a->ino = file ? 2 : 1;
    a->mode = file ? 0100600 : 0040700;
    a->nlink = file ? 1 : 2;
    a->size = file ? (uint64_t)sectors << 9 : 0;
    a->blocks = file ? sectors : 0;
    a->blksize = 4096;
}
static int transfer(uint64_t off, u32 size, u32 *buf, int write)
{
    if ((off | size) & 511 || size > 65536 || off > ((uint64_t)sectors << 9) ||
        size > ((uint64_t)sectors << 9) - off) return -22;
    u32 lba = start + (off >> 9);
    for (; size; size -= 512, buf += 128, lba++) {
        if (sector(lba, buf, write)) return -5;
    }
    return 0;
}
static void serve(void)
{
    static uint64_t input[8448], output[8448];
    struct fuse_in_header *in = (void *)input;
    struct fuse_out_header *out = (void *)output;
    void *data = in + 1, *body = out + 1;
    int fd = sys(open, "/dev/fuse", 2, 0);
    if (fd < 0) {
        sys(mknod, "/mnt/sdfuse", 0020600, 10 * 256 + 229);
        fd = check("open fuse", sys(open, "/mnt/sdfuse", 2, 0));
    }
    /* Static storage avoids a compiler-generated memcpy in this -nostdlib helper. */
    static char options[] = "fd=0,rootmode=40000,user_id=0,group_id=0,max_read=65536";
    if (fd > 9) die("fd", fd);
    options[3] = '0' + fd;
    check("mount fuse", call(__NR_mount, (long)"sdslot", (long)RAW_DIR,
                             (long)"fuse", 6, (long)options, 0));
    msg("SD_FUSE_READY\n");
    for (;;) {
        long got = sys(read, fd, input, sizeof(input));
        if (got == -4) continue;
        if (got == -19 || !got) break;
        if (got < (long)sizeof(*in)) die("read fuse", got);
        for (int i = 0; i < 256; i++) ((volatile unsigned char *)output)[i] = 0;
        out->unique = in->unique;
        u32 n = 0;
        switch (in->opcode) {
        case FUSE_INIT: {
            struct fuse_init_out *v = body;
            v->major = 7; v->minor = 12; v->max_write = 65536;
            n = FUSE_COMPAT_22_INIT_OUT_SIZE;
            break;
        }
        case FUSE_LOOKUP: {
            struct fuse_entry_out *v = body;
            if (got != sizeof(*in) + 5 || little(data) != 0x64726163 ||
                ((char *)data)[4]) { out->error = -2; break; }
            v->nodeid = 2; v->entry_valid = v->attr_valid = 60;
            attr(&v->attr, 1);
            n = sizeof(*v);
            break;
        }
        case FUSE_GETATTR: {
            struct fuse_attr_out *v = body;
            v->attr_valid = 60;
            attr(&v->attr, in->nodeid == 2);
            n = sizeof(*v);
            break;
        }
        case FUSE_OPEN:
            n = sizeof(struct fuse_open_out);
            break;
        case FUSE_READ: {
            struct fuse_read_in *v = data;
            n = v->size;
            out->error = transfer(v->offset, n, body, 0);
            break;
        }
        case FUSE_WRITE: {
            struct fuse_write_in *v = data;
            struct fuse_write_out *result = body;
            if ((u32)got != sizeof(*in) + sizeof(*v) + v->size) { out->error = -22; break; }
            out->error = transfer(v->offset, v->size, (u32 *)(v + 1), 1);
            result->size = v->size;
            n = sizeof(*result);
            break;
        }
        case FUSE_FORGET:
            continue;
        case FUSE_DESTROY:
            return;
        case FUSE_FLUSH: case FUSE_FSYNC: case FUSE_RELEASE: case FUSE_ACCESS:
            break;
        default:
            out->error = -38;
        }
        out->len = sizeof(*out) + (out->error ? 0 : n);
        if (sys(write, fd, output, out->len) != (long)out->len) die("write fuse", in->opcode);
    }
}
static void attach(void)
{
    int raw = check("card file", sys(open, RAW_DIR "/card", 0400002, 0));
    int loop = check("loop", sys(open, LOOP, 0400002, 0));
    check("LOOP_SET_FD", sys(ioctl, loop, LOOP_SET_FD, raw));
    int rc = call(__NR_mount, (long)LOOP, (long)MNT, (long)"vfat",
                  2 | 4 | 1024, 0, 0);
    if (rc < 0) {
        sys(ioctl, loop, LOOP_CLR_FD, 0);
        die("mount vfat", rc);
    }
    msg("SD_MOUNTED\n");
}
static void detach(void)
{
    struct loop_info64 info;
    int loop = check("loop", sys(open, LOOP, 0400002, 0));
    check("LOOP_GET_STATUS64", sys(ioctl, loop, LOOP_GET_STATUS64, &info));
    struct stat64 st;
    check("stat backing", sys(stat64, RAW_DIR "/card", &st, 0));
    if (info.lo_inode != st.st_ino || info.lo_device != st.st_dev) {
        die("unexpected loop backing", info.lo_inode);
    }
    check("umount vfat", sys(umount2, MNT, 0, 0));
    check("LOOP_CLR_FD", sys(ioctl, loop, LOOP_CLR_FD, 0));
    sys(close, loop, 0, 0);
    /* Linux 3.0 can defer the last fput after LOOP_CLR_FD. */
    for (int i = 0; ; i++) {
        int rc = sys(umount2, RAW_DIR, 0, 0);
        if (!rc) break;
        if (rc != -16 || i >= 100) die("umount fuse", rc);
        u32 ts[] = {0, 10000000};
        sys(nanosleep, ts, 0, 0);
    }
    msg("SD_UNMOUNTED\n");
}
asm(".global _start\n_start: mov r0, sp\n b guest_main");
void guest_main(long *stack)
{
    char action = stack[0] == 2 ? *(char *)stack[2] : 0;
    switch (action) {
    case 's': init_card(); serve(); break;
    case 'm': attach(); break;
    case 'u': detach(); break;
    case 'p': init_card(); break;
    default: die("QEMU only: serve | mount | unmount | probe", 0);
    }
    sys(exit, 0, 0, 0);
}
