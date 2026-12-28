/*
 * Sony ZV-1 (DSC-ZV1, CXD900x0 gen1) machine for the genuine 3.0.27_nl-rt106+
 * firmware kernel, booting from a real-body flash dump.
 *
 * Boot contract (verified against the real kemco.txt and the A7C research):
 *  - kernel raw image at PA 0x00108000 (TEXT_OFFSET), entry there
 *  - initrd at PA 0x00700000 (kemco: initrd=0x700000,8M)
 *  - r2 = 0x00103000 pointing at a NUL-terminated "kemco ..." string
 *    (the kernel's setup_arch checks strncmp(ptr, "kemco", 5))
 *  - ATAGS are also placed at PA 0x00010000 for reference
 *  - the bootloader prepopulates the early page table at PA 0x00104000
 *    (pgd[0x600] maps VA 0x60000000 -> PA 0x00000000)
 *  - DDR0 1 GiB @ 0, DDR1 224 MiB @ 0x80000000 (real kemco mem lines)
 *  - 4 x Cortex-A5 (CXD900X0 MPCore; -cpu cortex-a9 accepted for bring-up)
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "qemu/units.h"
#include "qemu/bswap.h"
#include "qemu/log.h"
#include "qemu/timer.h"
#include "qemu/error-report.h"
#include "qapi/error.h"
#include "hw/arm/boot.h"
#include "hw/arm/machines-qom.h"
#include "hw/core/boards.h"
#include "monitor/qdev.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/sysbus.h"
#include "hw/char/pl011.h"
#include "hw/cpu/a9mpcore.h"
#include "hw/core/loader.h"
#include "hw/misc/unimp.h"
#include "hw/sd/sd.h"
#include "hw/sd/sdhci.h"
#include "system/system.h"
#include "system/reset.h"
#include "system/address-spaces.h"
#include "system/blockdev.h"
#include "system/block-backend.h"
#include "target/arm/cpu-qom.h"
#include "camera_isp.h"
#include "zv1_lab_mmio.h"

#define ZV1_DDR0_BASE      0x00000000
#define ZV1_DDR1_BASE      0x80000000
#define ZV1_DDR1_SIZE      (224 * MiB)
#define ZV1_MPCORE_BASE    0xf8000000
#define ZV1_L2C_BASE       (ZV1_MPCORE_BASE + 0x2000)
#define ZV1_UART0_BASE     0xf2000000
#define ZV1_UART0_IRQ      150
#define ZV1_UART3_BASE     0xf2003000
#define ZV1_UART3_IRQ      120
#define ZV1_TIMER_BASE     0xf2403000
#define ZV1_TIMER_IRQ      153
#define ZV1_NUM_TIMERS     9 /* tick/sched 0..4, Sony UTM 5..8 */
#define ZV1_KERNEL_ENTRY   0x00108000
#define ZV1_INITRD_ADDR    0x00700000
#define ZV1_INITRD_MAX     (8 * MiB)
#define ZV1_ATAGS_ADDR     0x00010000
#define ZV1_KEMCO_ADDR     0x00103000
#define ZV1_KEMCO_MAX      (ZV1_KERNEL_ENTRY - ZV1_KEMCO_ADDR)
#define ZV1_PGD_ADDR       0x00104000
#define ZV1_MACHINE_ID     0xDA9
#define ZV1_MAX_CPUS       4
#define ZV1_STUB0_ADDR     0x00001000
#define ZV1_SMPSTUB_ADDR   0x00001200
#define ZV1_SMP_MBOX       0xFE005010
#define ZV1_SRAM_BASE      0xFE000000
#define ZV1_SRAM_SIZE      (1 * MiB)
#define ZV1_IO_BASE        0xF0000000ULL
#define ZV1_IO_SIZE        (0xFD000000ULL - ZV1_IO_BASE)
#define ZV1_CRCDC_BASE     0xF2A31000ULL
#define ZV1_EMMC0_BASE     0xF0304000ULL
#define ZV1_EMMC0_IRQ      227
#define ZV1_EMMC_CAPAREG   0x05e830b0ULL
#define ZV1_LIRO_FW_ADDR   0x035c6000ULL
#define ZV1_SUGI_CLK_BASE  0xF3400000ULL
#define ZV1_GPU_BASE       0xF1000000ULL
#define ZV1_GPU_IRQ        76
#define ZV1_VPH_BASE       0xF3440000ULL
#define ZV1_SYSV_BASE      0xF3402000ULL
#define ZV1_SYSV_IRQ       98
#define ZV1_VPH_IRQ_OUT0   101
#define ZV1_VPH_IRQ_OUT1   102
#define ZV1_XDMAC_BASE     0xF0000000ULL
#define ZV1_XDMAC_SIZE     0x20000ULL
#define ZV1_XDMAC_IRQ      189
#define ZV1_PCIE0_DBI      0xF0140000ULL
#define ZV1_PCIE_STRIDE    0x40000ULL
#define ZV1_PCIE_CTRL_OFF  0x20000ULL
#define ZV1_PCIE_LINK_UP   0x40000000U

/* Default cmdline: real kemco with console=ttynull replaced by ttyAM0. */
static const char zv1_cmdline[] =
    "ramdisk_size=8192 rw noatime noalign lpj=1757184 "
    "page_alloc.minkb=128 page_alloc.lokb=1024 page_alloc.hikb=1280 "
    "heap_profile.records=0 snsc_workqueue.kipid=130 manage.irqd=129 "
    "softirq.sirqd=123 adrs_conv.debug=1 adrs_conv.null=Y "
    "exception.reboot=1 exception.console_option=115200n8 wdt.timeout=500 "
    "warm.mode=2 warm.tmo=100000 warm.resume_drop=0 warm.boot_drop=0 "
    "warm.ignore_drop=1 basic.prof_path=/log/ssbi_prof.bin "
    "snsc_boot_time.us=Y cache_l2x0.wait=3 pgd.n=15 cache_l2x0.prio=130 "
    "cfg.uart=9 error.led=0,0 cfg.poff=0,10 gpio.port=0x0 gpio.bitmask=0x100 "
    "cmpr.path=/system/sabin/ssboot.bin cmpr.path2=/system/sabin/ssboot_any.bin "
    "cgroup_disable=memory console=ttyAM0,115200 amba2.console=1 "
    "xrstreq=1 wdt.mode=1 stack_usage=n cxd900x0.bam=N mmu.dac=Y "
    "exec.coremode=1 ip=off tmonitor.addr=0xF00000 tmonitor.size=0x8000 "
    "tmonitor.mask=0 rootfstype=ext2 root=/dev/ram0 init=/sbin/init "
    "initrd=0x700000,8M pm.resume=0x20021054 pm.sus_error=0x20021060 "
    "pm.ddr_ctrl=sref pm.ddr_ctrl2=sref pm.pasr1=0xff pm.pasr2=0xff "
    "pm.pasr3=0xff wbi_memclr=0x200210e8 em_console=0x200210ec "
    "wbimem=0x1000@0x20021000 wbimem=0xEC000@0x20028000 "
    "wbimem=0x8000@0x20145000 wbimem=0x500000@0x03085000 "
    "wbimem=0x96D000@0x11000000 wbimem=0x2948000@0x20200000 "
    "wbimem=0x200000@0x25E00000 cmpr.mem=0x8000@0x15A00000 "
    "warm.mem_dst=0xC00000@0x15B00000 warm.mem_work=0x600000@0x16700000 "
    "wbi_cmpr.waddr=0x6AA00000 wbi_cmpr.wsize=0x100000 wbi_cmpr.nbuf=12 "
    "boottime=0x20000@0x03585000 klog.addr=0x035A5000 klog.size=0x20000 "
    "alog.addr=0x03524FC0 alog.size=0x60040 alog.clock=cpu "
    "mem=1G@0 memrsv=1M@0 memrsv=0x8000@0xF00000 "
    "memrsv=0x1A5E000@0x02E68000 memrsv=0xB0EB000@0x0A915000 "
    "memrsv=678M@0x15A00000:uc mem=224M@0x80000000@1 "
    "memrsv=224M@0x80000000:uc";

static const char *zv1_kemco_file;
static const char *zv1_backup_file;
static const char *zv1_avcam_file;

static bool zv1_clock_flag;

static bool zv1_get_clock_flag(Object *obj, Error **errp)
{
    return zv1_clock_flag;
}

static void zv1_set_clock_flag(Object *obj, bool value, Error **errp)
{
    zv1_clock_flag = value;
}

static char *zv1_get_kemco(Object *obj, Error **errp)
{
    return g_strdup(zv1_kemco_file ?: "");
}

static void zv1_set_kemco(Object *obj, const char *value, Error **errp)
{
    g_free((gpointer)zv1_kemco_file);
    zv1_kemco_file = g_strdup(value);
}

static char *zv1_get_backup(Object *obj, Error **errp)
{
    return g_strdup(zv1_backup_file ?: "");
}

static void zv1_set_backup(Object *obj, const char *value, Error **errp)
{
    g_free((gpointer)zv1_backup_file);
    zv1_backup_file = g_strdup(value);
}

static char *zv1_get_avcam(Object *obj, Error **errp)
{
    return g_strdup(zv1_avcam_file ?: "");
}

static void zv1_set_avcam(Object *obj, const char *value, Error **errp)
{
    g_free((gpointer)zv1_avcam_file);
    zv1_avcam_file = g_strdup(value);
}

/* ---- generic little-endian register backing ---------------------------- */

typedef struct Zv1Regs Zv1Regs;
struct Zv1Regs {
    MemoryRegion mmio;
    uint32_t *regs;
    size_t count;
    uint32_t (*read_hook)(Zv1Regs *s, hwaddr off, uint32_t v);
    const char *log_name;
};

static uint64_t zv1_regs_read(void *opaque, hwaddr off, unsigned size)
{
    Zv1Regs *s = opaque;
    size_t idx = (off & (s->count * 4 - 1)) >> 2;
    uint32_t v = s->regs[idx];

    if (s->read_hook) {
        v = s->read_hook(s, off & ~3u, v);
    }
    if (size >= 4) {
        return v;
    }
    return (v >> ((off & 3) * 8)) & ((1u << (size * 8)) - 1);
}

static void zv1_regs_write(void *opaque, hwaddr off, uint64_t value,
                           unsigned size)
{
    Zv1Regs *s = opaque;
    size_t idx = (off & (s->count * 4 - 1)) >> 2;
    unsigned sh = (off & 3) * 8;
    uint32_t mask = size >= 4 ? 0xffffffffu :
                    (((1u << (size * 8)) - 1) << sh);
    s->regs[idx] = (s->regs[idx] & ~mask) | (((uint32_t)value << sh) & mask);
}

static const MemoryRegionOps zv1_regs_ops = {
    .read = zv1_regs_read,
    .write = zv1_regs_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
    .impl.min_access_size = 1,
    .impl.max_access_size = 4,
};

static Zv1Regs *zv1_create_regs(MemoryRegion *sysmem, const char *name,
                                hwaddr base, size_t size,
                                uint32_t (*hook)(Zv1Regs *, hwaddr, uint32_t),
                                int priority)
{
    Zv1Regs *s = g_new0(Zv1Regs, 1);

    s->count = size / 4;
    s->regs = g_new0(uint32_t, s->count);
    s->read_hook = hook;
    s->log_name = name;
    memory_region_init_io(&s->mmio, NULL, &zv1_regs_ops, s, name, size);
    if (priority) {
        memory_region_add_subregion_overlap(sysmem, base, &s->mmio, priority);
    } else {
        memory_region_add_subregion(sysmem, base, &s->mmio);
    }
    return s;
}

static uint32_t zv1_crcdc_read(Zv1Regs *s, hwaddr off, uint32_t v)
{
    /* CRCDC clock control: +0x30 bit 0 ready (E0423). */
    if (off == 0x30) {
        v |= 0x1;
    }
    qemu_log_mask(LOG_UNIMP, "zv1.crcdc: read +0x%" HWADDR_PRIx " -> 0x%x\n",
                  off, v);
    return v;
}

static uint32_t zv1_sugi_read(Zv1Regs *s, hwaddr off, uint32_t v)
{
    /* grm_gles polls 0xF3400080 for the Sugilite power-up acknowledge. */
    if (off == 0x80) {
        return 0x15;
    }
    return v;
}

static uint32_t zv1_f2a_read(Zv1Regs *s, hwaddr off, uint32_t v)
{
    /* F2A clock/reset controller: ready bits consumed by av-cam/LIRO and
     * the kernel clock drivers (same contract as qemu-a7c). */
    if (off == 0x04) {
        return v | 0x1;
    }
    if (off == 0x2c) {
        return v | 0x2;
    }
    if (off == 0x30) {
        return 0; /* self-clearing trigger */
    }
    return v;
}

typedef struct Zv1Ldec Zv1Ldec;
static Zv1Ldec *zv1_ldec;
static void zv1_ldec_pump(Zv1Ldec *s);

/* ---- XDMAC (BOSS DMAC) minimal model: 2 units x 4 channels ---- */
typedef struct Zv1XdmcTimer {
    struct Zv1Xdmc *s;
    int ch;
} Zv1XdmcTimer;

typedef struct Zv1Xdmc {
    MemoryRegion mmio;
    uint32_t regs[8][12];      /* channel registers 0x00..0x2c */
    bool armed[8];
    uint32_t status[8];        /* XDDSD @ 0x20 */
    qemu_irq irq[8];
    QEMUTimer *timer[8];
    int start_logs;
} Zv1Xdmc;

static Zv1Xdmc *zv1_xdmc;

static void zv1_xdmc_complete(void *opaque)
{
    Zv1XdmcTimer *t = opaque;
    Zv1Xdmc *s = t->s;
    int ch = t->ch;

    s->status[ch] = 8;
    qemu_irq_raise(s->irq[ch]);
}

/* ---- LDEC (BOSS lossless decoder) minimal model ---------------------- */
#define ZV1_LDEC_BASE      0xF2903000ULL
#define ZV1_LDEC_SIZE      0x1000ULL
#define ZV1_LDEC_IN_BASE   0xF0020000ULL
#define ZV1_LDEC_IN_SIZE   0x10000ULL
#define ZV1_LDEC_IRQ       171

struct Zv1Ldec {
    MemoryRegion regs_mmio;
    MemoryRegion in_mmio;
    uint32_t regs[0x1000 / 4];
    uint32_t int_state;
    uint32_t in_count;
    uint8_t *in;
    size_t inlen;
    bool running;
    int write_logs;
    qemu_irq irq;
};

#define ZV1_LDEC_MAX_IN  (8 << 20)
#define ZV1_LDEC_MAX_OUT (16 << 20)

/* Sony LZ77 stream format used by the LDEC block (see the a6000 / a6400
 * BOSS LDEC models): 0x0f stored chunk, 0xf0 compressed chunk.  Returns the
 * decoded length, -1 on malformed input, or the current decoded length if
 * the last chunk is not yet complete. */
static long zv1_lz77_stream(const uint8_t *in, size_t inlen, uint8_t *out,
                            size_t cap, bool *complete)
{
    static const uint8_t lens[16] = {
        3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 32, 64
    };
    size_t i = 0, op = 0;

    *complete = false;
    while (i < inlen) {
        uint8_t type = in[i];

        if (type == 0x0f) {                 /* stored chunk */
            uint32_t l;
            if (i + 4 > inlen) {
                return (long)op;
            }
            l = in[i + 2] | (in[i + 3] << 8);
            if (i + 4 + l > inlen) {
                return (long)op;
            }
            if (op + l > cap) {
                return -1;
            }
            memcpy(out + op, in + i + 4, l);
            op += l;
            i += 4 + l;
            continue;
        }
        if (type != 0xf0) {
            return -1;
        }
        {
            size_t j = i + 1, o = op;
            bool end = false;

            while (!end) {
                uint8_t flags;
                if (j >= inlen) {
                    return (long)op;
                }
                flags = in[j++];
                for (int bit = 0; bit < 8 && !end; bit++) {
                    if ((flags >> bit) & 1) {
                        uint8_t d0, d1;
                        uint32_t l, bd;
                        if (j + 2 > inlen) {
                            return (long)op;
                        }
                        d0 = in[j];
                        d1 = in[j + 1];
                        j += 2;
                        l = lens[d0 >> 4];
                        bd = ((uint32_t)(d0 & 0xf) << 8) | d1;
                        if (bd == 0) {
                            end = true;
                            break;
                        }
                        if (o + l > cap) {
                            return -1;
                        }
                        for (uint32_t k = 0; k < l; k++, o++) {
                            out[o] = o >= bd ? out[o - bd] : 0;
                        }
                    } else {
                        if (j >= inlen) {
                            return (long)op;
                        }
                        if (o >= cap) {
                            return -1;
                        }
                        out[o++] = in[j++];
                    }
                }
            }
            op = o;
            i = j;
        }
    }
    *complete = true;
    return (long)op;
}

static void zv1_ldec_finish(Zv1Ldec *s, uint32_t status)
{
    s->running = false;
    s->int_state = status;
    if (status) {
        qemu_irq_raise(s->irq);
    } else {
        qemu_irq_lower(s->irq);
    }
}

static void zv1_ldec_pump(Zv1Ldec *s)
{
    uint32_t pages;
    size_t cap;
    g_autofree uint8_t *out = NULL;
    bool complete = false;
    long n;

    if (!s || !s->running) {
        return;
    }
    pages = s->regs[0x0c >> 2];
    cap = (size_t)pages * 4096;
    if (!pages || cap > ZV1_LDEC_MAX_OUT) {
        zv1_ldec_finish(s, 4);
        return;
    }
    out = g_malloc0(cap);
    n = zv1_lz77_stream(s->in, s->inlen, out, cap, &complete);
    if (n < 0) {
        if (s->write_logs < 5000) {
            s->write_logs++;
            fprintf(stderr, "zv1.ldec: bad stream inlen=%zu pages=%u\n",
                    s->inlen, pages);
        }
        zv1_ldec_finish(s, 4);
        return;
    }
    if (complete && (size_t)n > cap - 4096 && (size_t)n <= cap) {
        if (s->write_logs < 5000) {
            s->write_logs++;
            fprintf(stderr, "zv1.ldec: decoded inlen=%zu -> out=%ld/%zu "
                    "dst=%08x\n", s->inlen, n, cap,
                    s->regs[0x10 >> 2]);
        }
        address_space_write(&address_space_memory, s->regs[0x10 >> 2],
                            MEMTXATTRS_UNSPECIFIED, out, n);
        zv1_ldec_finish(s, 1);
    }
}

static uint64_t zv1_ldec_regs_read(void *opaque, hwaddr off, unsigned size)
{
    Zv1Ldec *s = opaque;
    uint32_t v;

    if (off >= ZV1_LDEC_SIZE || (off & 3)) {
        return 0;
    }
    if (off == 0x34) {
        /* interrupt status: success (1) after decoding, 4 = error */
        v = s->int_state;
        if (s->write_logs < 5000) {
            s->write_logs++;
            fprintf(stderr, "zv1.ldec[%lld]: read int_state=%u\n",
                    (long long)(g_get_monotonic_time() / 1000), v);
        }
        s->int_state = 0;
        qemu_irq_lower(s->irq);
        return v;
    }
    return s->regs[off >> 2];
}

static void zv1_ldec_regs_write(void *opaque, hwaddr off, uint64_t value,
                                unsigned size)
{
    Zv1Ldec *s = opaque;
    uint32_t old;

    if (off >= ZV1_LDEC_SIZE || (off & 3)) {
        return;
    }
    old = s->regs[off >> 2];
    if (s->write_logs < 5000) {
        s->write_logs++;
        fprintf(stderr, "zv1.ldec[%lld]: write off=%03x val=%08x\n",
                (long long)(g_get_monotonic_time() / 1000),
                (unsigned)off, (unsigned)value);
    }
    if (off == 0x04) {
        s->regs[off >> 2] = value;
        if (value & 1) {                 /* hold / reset */
            s->running = false;
            s->int_state = 0;
            qemu_irq_lower(s->irq);
        } else if (old & 1) {            /* released: start a new job */
            s->inlen = 0;
            s->in_count = 0;
            s->running = true;
            s->int_state = 0;
            qemu_irq_lower(s->irq);
        }
        return;
    }
    if (off == 0x30) {                   /* acknowledge */
        s->regs[off >> 2] = value;
        qemu_irq_lower(s->irq);
        return;
    }
    s->regs[off >> 2] = value;
}

static uint64_t zv1_ldec_in_read(void *opaque, hwaddr off, unsigned size)
{
    return 0;
}

static void zv1_ldec_in_write(void *opaque, hwaddr off, uint64_t value,
                              unsigned size)
{
    Zv1Ldec *s = opaque;

    if (!s->running || s->inlen + size > ZV1_LDEC_MAX_IN) {
        return;
    }
    for (unsigned i = 0; i < size; i++) {
        s->in[s->inlen++] = value >> (8 * i);
    }
    s->in_count += size;
}

static const MemoryRegionOps zv1_ldec_regs_ops = {
    .read = zv1_ldec_regs_read,
    .write = zv1_ldec_regs_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
    .impl.min_access_size = 1,
    .impl.max_access_size = 4,
};

static const MemoryRegionOps zv1_ldec_in_ops = {
    .read = zv1_ldec_in_read,
    .write = zv1_ldec_in_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
    .impl.min_access_size = 1,
    .impl.max_access_size = 4,
};

static uint64_t zv1_xdmc_read(void *opaque, hwaddr off, unsigned size)
{
    Zv1Xdmc *s = opaque;
    int ch = 0;
    unsigned roff = off;

    if (off >= 0x10) {
        unsigned unit = off >> 16;
        unsigned in = off & 0xffff;
        if (unit <= 1 && in >= 0x10 && ((in - 0x10) % 0x30) < 0x30) {
            ch = unit * 4 + (in - 0x10) / 0x30;
            if (ch >= 8) return 0;
            roff = (in - 0x10) % 0x30;
        } else {
            return 0;
        }
    } else {
        return 0;
    }
    if (roff == 0x20) {
        return s->status[ch];
    }
    if (roff < 0x30) {
        return s->regs[ch][roff >> 2];
    }
    return 0;
}

static void zv1_xdmc_write(void *opaque, hwaddr off, uint64_t value,
                           unsigned size)
{
    Zv1Xdmc *s = opaque;
    unsigned unit, in, roff;
    int ch;

    if (off < 0x10) return;
    unit = off >> 16;
    in = off & 0xffff;
    if (unit > 1 || in < 0x10) return;
    ch = unit * 4 + (in - 0x10) / 0x30;
    roff = (in - 0x10) % 0x30;
    if (ch >= 8) return;

    if (roff == 0x20) {
        /* XDDSD: driver clears completion by writing 0 */
        if (s->start_logs < 5000) {
            fprintf(stderr, "zv1.xdmac[%lld]: ch=%d status write %08x -> clear/lower\n",
                    (long long)(g_get_monotonic_time() / 1000), ch, (unsigned)value);
        }
        if ((value & 0xffffffffu) == 0) {
            s->status[ch] = 0;
            qemu_irq_lower(s->irq[ch]);
        } else {
            s->status[ch] = value;
        }
        return;
    }
    if (roff >= 0x30) return;
    s->regs[ch][roff >> 2] = value;
    /* Both start_wait and start_transfer program XDES before XDPC.
     * start_wait clears its wait state in between those two writes. */
    if (roff == 0x1c) {
        s->armed[ch] = value & 1;
        return;
    }
    if (roff == 0x18 && s->armed[ch]) {
        s->armed[ch] = false;
        if (s->start_logs < 5000) {
            s->start_logs++;
            fprintf(stderr, "zv1.xdmac[%lld]: ch=%d tbc=%08x ssa=%08x dsa=%08x "
                    "sac=%08x dac=%08x dcc=%08x dpc=%08x des=%08x\n",
                    (long long)(g_get_monotonic_time() / 1000),
                    ch, s->regs[ch][0], s->regs[ch][1], s->regs[ch][2],
                    s->regs[ch][3], s->regs[ch][4], s->regs[ch][5],
                    s->regs[ch][6], s->regs[ch][7]);
        }
        {
            uint32_t tbc = s->regs[ch][0];
            uint32_t ssa = s->regs[ch][1];
            uint32_t dsa = s->regs[ch][2];
            size_t left = (size_t)tbc + 1;
            uint8_t buf[256];

            while (left) {
                size_t n = MIN(left, sizeof(buf));
                address_space_read(&address_space_memory, ssa,
                                   MEMTXATTRS_UNSPECIFIED, buf, n);
                address_space_write(&address_space_memory, dsa,
                                    MEMTXATTRS_UNSPECIFIED, buf, n);
                ssa += n;
                dsa += n;
                left -= n;
            }
            if (zv1_ldec && s->regs[ch][2] >= ZV1_LDEC_IN_BASE &&
                s->regs[ch][2] < ZV1_LDEC_IN_BASE + ZV1_LDEC_IN_SIZE) {
                if (s->start_logs <= 5000) {
                    fprintf(stderr, "zv1.ldec[%lld]: dma delivered %u bytes (in_count=%u)\n",
                            (long long)(g_get_monotonic_time() / 1000),
                            (unsigned)((size_t)tbc + 1), zv1_ldec->in_count);
                }
                zv1_ldec_pump(zv1_ldec);
            }
        }
        /* Model nonzero transfer latency before the completion IRQ. */
        timer_mod(s->timer[ch],
                  qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000000);
    }
}

static const MemoryRegionOps zv1_xdmc_ops = {
    .read = zv1_xdmc_read,
    .write = zv1_xdmc_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
    .impl.min_access_size = 1,
    .impl.max_access_size = 4,
};

static uint32_t zv1_pcie_read(Zv1Regs *s, hwaddr off, uint32_t v)
{
    if (off == ZV1_PCIE_CTRL_OFF) {
        v |= ZV1_PCIE_LINK_UP;
    }
    return v;
}

/*
 * The stock kernel describes mmc0 as a local SD host, not a PCIe reader.
 * Its UDIF records for mmc0..2 use F0300000 + n * 0x1000, IRQ 218 + n * 3.
 * Keep development access separate from the firmware's card detect input.
 */
static uint32_t zv1_card_gpio(Zv1Regs *s, hwaddr off, uint32_t value)
{
    if (off == 0x10) {
        value = (value | BIT(16)) & ~BIT(25);
    }
    return value;
}

static void zv1_create_sd(MemoryRegion *sysmem, qemu_irq *irq)
{
    DriveInfo *di = drive_get(IF_SD, 0, 1);
    bool dev = g_strcmp0(getenv("CAMERA_SD_MODE"), "dev") == 0;
    DeviceState *host, *card;

    if (!di) {
        return;
    }
    host = qdev_new(TYPE_SYSBUS_SDHCI);
    qdev_prop_set_uint8(host, "sd-spec-version", 3);
    qdev_prop_set_uint64(host, "capareg", ZV1_EMMC_CAPAREG);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(host), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(host), 0, dev ? 0x51000000 : 0xF0300000);
    if (!dev) {
        sysbus_connect_irq(SYS_BUS_DEVICE(host), 0, irq[218 - 32]);
        zv1_create_regs(sysmem, "zv1.gpio-cd", 0xF2915000, 0x100,
                        zv1_card_gpio, 1);
    }
    card = qdev_new(TYPE_SD_CARD);
    qdev_prop_set_drive_err(card, "drive", blk_by_legacy_dinfo(di), &error_fatal);
    qdev_realize_and_unref(card, qdev_get_child_bus(host, "sd-bus"),
                           &error_fatal);
}

/* ---- catch-all register file for unmodelled 0xF0000000..0xFCFFFFFF ---- */

typedef struct Zv1Catchall {
    MemoryRegion mmio;
    GHashTable *regs;
    GHashTable *counts;         /* per-offset access count for log rate limit */
} Zv1Catchall;

static bool zv1_catchall_should_log(Zv1Catchall *s, gpointer key)
{
    unsigned n = GPOINTER_TO_UINT(g_hash_table_lookup(s->counts, key));

    g_hash_table_insert(s->counts, key, GUINT_TO_POINTER(n + 1));
    return n < 8;
}

static uint64_t zv1_catchall_read(void *opaque, hwaddr off, unsigned size)
{
    Zv1Catchall *s = opaque;
    gpointer key = GUINT_TO_POINTER((uint32_t)(off >> 2));
    uint32_t w = GPOINTER_TO_UINT(g_hash_table_lookup(s->regs, key));
    uint64_t v = (w >> ((off & 3) * 8)) & (size >= 4 ? 0xffffffffu :
                                           ((1u << (size * 8)) - 1));

    if (zv1_catchall_should_log(s, key)) {
        qemu_log_mask(LOG_UNIMP, "zv1.io: unimplemented read  "
                      "(size %u, offset 0x%07" HWADDR_PRIx ")\n", size, off);
    }
    return v;
}

static void zv1_catchall_write(void *opaque, hwaddr off, uint64_t value,
                               unsigned size)
{
    Zv1Catchall *s = opaque;
    gpointer key = GUINT_TO_POINTER((uint32_t)(off >> 2));
    uint32_t w = GPOINTER_TO_UINT(g_hash_table_lookup(s->regs, key));
    unsigned sh = (off & 3) * 8;
    uint32_t mask = size >= 4 ? 0xffffffffu :
                    ((1u << (size * 8)) - 1) << sh;

    w = (w & ~mask) | (((uint32_t)value << sh) & mask);
    g_hash_table_insert(s->regs, key, GUINT_TO_POINTER(w));
    if (zv1_catchall_should_log(s, key)) {
        qemu_log_mask(LOG_UNIMP, "zv1.io: unimplemented write "
                      "(size %u, offset 0x%07" HWADDR_PRIx ", value 0x%0*" PRIx64
                      ")\n", size, off, size * 2, value);
    }
}

static const MemoryRegionOps zv1_catchall_ops = {
    .read = zv1_catchall_read,
    .write = zv1_catchall_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
    .impl.min_access_size = 1,
    .impl.max_access_size = 4,
};

/* ---- ATAGS / PGD / boot stubs ------------------------------------------ */

/* ATAGS: core, DDR0, DDR1, cmdline, initrd2, none (kept for reference). */
static void zv1_write_atags(uint32_t initrd_size)
{
    uint32_t buf[512];
    uint32_t *p = buf;
    uint32_t words;
    int clen = strlen(zv1_cmdline) + 1;

    *p++ = 5; *p++ = 0x54410001; *p++ = 0; *p++ = 4096; *p++ = 0;
    *p++ = 4; *p++ = 0x54410002; *p++ = 0x40000000; *p++ = 0;
    *p++ = 4; *p++ = 0x54410002; *p++ = ZV1_DDR1_SIZE; *p++ = ZV1_DDR1_BASE;
    words = (clen + 3) / 4;
    *p++ = 2 + words; *p++ = 0x54410009;
    memset(p, 0, words * 4);
    memcpy(p, zv1_cmdline, clen);
    p += words;
    *p++ = 4; *p++ = 0x54420005; *p++ = ZV1_INITRD_ADDR; *p++ = initrd_size;
    *p++ = 0; *p++ = 0;

    rom_add_blob_fixed("zv1-atags", buf, (p - buf) * 4, ZV1_ATAGS_ADDR);
}

/* The real EXBL leaves the early page table populated: one 1 MiB section at
 * pgd[0x600] so the head code's __va() works before setup_arch. */
static void zv1_write_pgd(void)
{
    uint32_t pgd[4096];

    memset(pgd, 0, sizeof(pgd));
    pgd[0x600] = 0x00011c0e;
    rom_add_blob_fixed("zv1-pgd", pgd, sizeof(pgd), ZV1_PGD_ADDR);
}

/* Boot params: write the NUL-terminated "kemco ..." string to 0x103000. */
static void zv1_write_kemco(const char *extra)
{
    g_autofree char *params = NULL;
    const char *append;

    if (zv1_kemco_file && *zv1_kemco_file) {
        gchar *data = NULL;
        gsize len = 0;
        if (!g_file_get_contents(zv1_kemco_file, &data, &len, NULL) || len == 0) {
            error_report("sony-zv1: could not read kemco file '%s'",
                         zv1_kemco_file);
            exit(1);
        }
        /* Ensure NUL termination; keep the real file text as is. */
        if (data[len - 1] != '\0') {
            data = g_realloc(data, len + 1);
            data[len] = '\0';
            len++;
        }
        if (len > ZV1_KEMCO_MAX) {
            error_report("sony-zv1: kemco params too long (%zu)", len);
            exit(1);
        }
        rom_add_blob_fixed("zv1-kemco", data, len, ZV1_KEMCO_ADDR);
        g_free(data);
        return;
    }

    append = extra ?: "";
    if (g_str_has_prefix(append, "kemco")) {
        params = g_strdup(append);
    } else if (*append) {
        params = g_strdup_printf("kemco %s", append);
    } else {
        params = g_strdup("kemco ");
    }
    if (strlen(params) + 1 > ZV1_KEMCO_MAX) {
        error_report("sony-zv1: kemco boot parameters too long");
        exit(1);
    }
    rom_add_blob_fixed("zv1-kemco", params, strlen(params) + 1, ZV1_KEMCO_ADDR);
}

/*
 * Sony's boot chain preloads /setting/Backup.bin into the reserved DDR area
 * whose physical address is stored in the first little-endian word of the
 * file.  backup.ko is then insmod'ed with Backup_load=0, so backupfile_init()
 * validates the already-resident image at that address instead of copying the
 * file itself.  Without this preload, backup_init() fails with file_load and
 * every module depending on Backup_* (including mcmn_drv -> mcmnd_api_*)
 * fails to load.
 */
static void zv1_write_backup(void)
{
    g_autofree gchar *data = NULL;
    gsize len = 0;
    const uint8_t *p;
    uint32_t addr;

    if (!zv1_backup_file || !*zv1_backup_file) {
        return;
    }
    if (!g_file_get_contents(zv1_backup_file, &data, &len, NULL) ||
        len < 4) {
        error_report("sony-zv1: could not read backup file '%s'",
                     zv1_backup_file);
        exit(1);
    }
    p = (const uint8_t *)data;
    addr = (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
    if ((uint64_t)addr + len > 1 * GiB) {
        error_report("sony-zv1: backup image 0x%x+%zu out of DDR0",
                     addr, len);
        exit(1);
    }
    rom_add_blob_fixed("zv1-backup", data, len, addr);
}

/*
 * The real boot chain also preloads /system/av-cam.bin (the LIRO firmware)
 * to physical 0x035c6000, inside the same reserved DDR area.  liro.ko checks
 * for the 0x4c49524f magic and the entry table at VA 0x635c6000; in the QEMU
 * boot path nothing else populates that memory, so expose an optional
 * machine property to place the image there.
 */
static void zv1_write_avcam(void)
{
    g_autofree gchar *data = NULL;
    gsize len = 0;

    if (!zv1_avcam_file || !*zv1_avcam_file) {
        return;
    }
    if (!g_file_get_contents(zv1_avcam_file, &data, &len, NULL) ||
        len == 0) {
        error_report("sony-zv1: could not read avcam file '%s'",
                     zv1_avcam_file);
        exit(1);
    }
    if ((uint64_t)ZV1_LIRO_FW_ADDR + len > 1 * GiB) {
        error_report("sony-zv1: avcam image 0x%" PRIx64 "+%zu out of DDR0",
                     (uint64_t)ZV1_LIRO_FW_ADDR, len);
        exit(1);
    }
    rom_add_blob_fixed("zv1-avcam", data, len, ZV1_LIRO_FW_ADDR);
}

/*
 * Boot stubs in the reserved first megabyte (standing in for EXBL):
 *  - CPU0 programs GICD_ITARGETSR8..63 (per-CPU timer targets) and
 *    ICFGR6/ICFGR8 edge triggers, then r0=0, r1=machine id, r2=kemco block,
 *    jump to the kernel at 0x108000.
 *  - CPU1..3 wait at 0x1200 for the kernel to publish its secondary entry
 *    at 0xFE005010 + 4*(cpu-1) and issue SEV.
 */
static const uint32_t zv1_stub0[] = {
    0xe59f3038,             /* ldr r3, =0xF8001820 (ITARGETSR8)  */
    0xe59f4038,             /* ldr r4, =0xF8001900               */
    0xe28f604c,             /* add r6, pc, #0x4c (table @ +0x5c) */
    0xe4965004,             /* 1: ldr r5, [r6], #4               */
    0xe4835004,             /* str r5, [r3], #4                  */
    0xe1530004,             /* cmp r3, r4                        */
    0x3afffffb,             /* blo 1b                            */
    0xe59f3024,             /* ldr r3, =0xF8001C18 (ICFGR6)      */
    0xe59f5024,             /* ldr r5, =0x28A0                   */
    0xe5835000,             /* str r5, [r3]                      */
    0xe59f5020,             /* ldr r5, =0x00800028               */
    0xe5835008,             /* str r5, [r3, #8] (ICFGR8)         */
    0xe3a00000,             /* mov r0, #0                        */
    0xe59f1018,             /* ldr r1, =ZV1_MACHINE_ID           */
    0xe59f2018,             /* ldr r2, =ZV1_KEMCO_ADDR           */
    0xe3a0f942,             /* mov pc, #0x108000                 */
    0xf8001820,
    0xf8001900,
    0xf8001c18,
    0x000028a0,
    0x00800028,
    ZV1_MACHINE_ID,
    ZV1_KEMCO_ADDR,
};

static const uint32_t zv1_smpstub[] = {
    0xee103fb0,             /* mrc p15, 0, r3, c0, c0, 5 (MPIDR) */
    0xe2033003,             /* and r3, r3, #3                    */
    0xe2433001,             /* sub r3, r3, #1                    */
    0xe59f2014,             /* ldr r2, =0xFE005010               */
    0xe0822103,             /* add r2, r2, r3, lsl #2            */
    0xe320f002,             /* 1: wfe                            */
    0xe5920000,             /* ldr r0, [r2]                      */
    0xe3500000,             /* cmp r0, #0                        */
    0x0afffffb,             /* beq 1b                            */
    0xe12fff10,             /* bx r0                             */
    0xfe005010,
};

static void zv1_spi_targets(uint32_t *words, unsigned ncpu)
{
    uint8_t t[256 - 32];
    static const struct { int irq; unsigned cpu; } percpu[] = {
        { 153, 0 }, { 155, 1 }, { 156, 2 }, { 157, 3 },
        { 158, 0 }, { 159, 1 }, { 160, 2 }, { 161, 3 },
    };

    memset(t, 0x01, sizeof(t));
    for (size_t i = 0; i < ARRAY_SIZE(percpu); i++) {
        if (percpu[i].cpu < ncpu) {
            t[percpu[i].irq - 32] = 1u << percpu[i].cpu;
        }
    }
    for (int i = 0; i < 56; i++) {
        words[i] = cpu_to_le32(t[4 * i] | (t[4 * i + 1] << 8) |
                               (t[4 * i + 2] << 16) |
                               ((uint32_t)t[4 * i + 3] << 24));
    }
}

static void zv1_write_stubs(unsigned ncpu)
{
    uint32_t blob0[ARRAY_SIZE(zv1_stub0) + 56];
    uint32_t smp[ARRAY_SIZE(zv1_smpstub)];
    size_t i;

    for (i = 0; i < ARRAY_SIZE(zv1_stub0); i++) {
        blob0[i] = cpu_to_le32(zv1_stub0[i]);
    }
    zv1_spi_targets(&blob0[ARRAY_SIZE(zv1_stub0)], ncpu);
    rom_add_blob_fixed("zv1.stub0", blob0, sizeof(blob0), ZV1_STUB0_ADDR);

    for (i = 0; i < ARRAY_SIZE(zv1_smpstub); i++) {
        smp[i] = cpu_to_le32(zv1_smpstub[i]);
    }
    rom_add_blob_fixed("zv1.smpstub", smp, sizeof(smp), ZV1_SMPSTUB_ADDR);
}

static void zv1_cpu_reset(void *opaque)
{
    ARMCPU *cpu = opaque;
    CPUState *cs = CPU(cpu);

    cpu_reset(cs);
    if (cs->cpu_index == 0) {
        uint32_t mbox[3] = { 0 };
        address_space_write(&address_space_memory, ZV1_SMP_MBOX,
                            MEMTXATTRS_UNSPECIFIED, mbox, sizeof(mbox));
        cpu_set_pc(cs, ZV1_STUB0_ADDR);
    } else {
        cpu_set_pc(cs, ZV1_SMPSTUB_ADDR);
    }
}

/* ---- machine ------------------------------------------------------------ */

static void zv1_init(MachineState *machine)
{
    MemoryRegion *sysmem = get_system_memory();
    MemoryRegion *mem;
    DeviceState *mpcore;
    DeviceState *dev;
    qemu_irq irq[256 - 32];
    ARMCPU *cpus[ZV1_MAX_CPUS];
    unsigned ncpu = machine->smp.cpus;
    int i;
    Zv1Catchall *ca;
    Zv1Regs *sugi;

    if (ncpu > ZV1_MAX_CPUS) {
        error_report("sony-zv1: at most %u CPUs supported", ZV1_MAX_CPUS);
        exit(1);
    }

    memory_region_add_subregion(sysmem, ZV1_DDR0_BASE, machine->ram);

    /* DDR1: 224 MiB @ 0x80000000 (kemco mem=224M@0x80000000@1). */
    mem = g_new(MemoryRegion, 1);
    memory_region_init_ram(mem, NULL, "zv1-ddr1", ZV1_DDR1_SIZE, &error_fatal);
    memory_region_add_subregion(sysmem, ZV1_DDR1_BASE, mem);
    camera_isp_init(sysmem);
    camera_lab_init(sysmem, "ZV1_LAB", "zv1.lab");

    /* eSRAM 1 MiB @ 0xFE000000 (BOOTRAM / SMP mailbox) + extended window. */
    mem = g_new(MemoryRegion, 1);
    memory_region_init_ram(mem, NULL, "zv1-esram", ZV1_SRAM_SIZE,
                           &error_fatal);
    memory_region_add_subregion_overlap(sysmem, ZV1_SRAM_BASE, mem, 1);

    mem = g_new(MemoryRegion, 1);
    memory_region_init_ram(mem, NULL, "zv1-fe_xram",
                           0xFF000000ULL - (ZV1_SRAM_BASE + ZV1_SRAM_SIZE),
                           &error_fatal);
    memory_region_add_subregion_overlap(sysmem,
                                        ZV1_SRAM_BASE + ZV1_SRAM_SIZE,
                                        mem, -1);

    for (i = 0; i < ncpu; i++) {
        Object *cpuobj = object_new(machine->cpu_type);

        object_property_set_bool(cpuobj, "has_el3", false, &error_fatal);
        if (object_property_find(cpuobj, "has_el2")) {
            object_property_set_bool(cpuobj, "has_el2", false, &error_fatal);
        }
        if (object_property_find(cpuobj, "reset-cbar")) {
            object_property_set_int(cpuobj, "reset-cbar", ZV1_MPCORE_BASE,
                                    &error_fatal);
        }
        /* The genuine kernel BUGs unless VFP is D16 (no NEON), as on the
         * real CXD900X0 core.  QEMU's cortex-a9 defaults to VFP-D32+NEON. */
        if (object_property_find(cpuobj, "vfp-d32")) {
            object_property_set_bool(cpuobj, "vfp-d32", false, &error_fatal);
        }
        if (object_property_find(cpuobj, "neon")) {
            object_property_set_bool(cpuobj, "neon", false, &error_fatal);
        }
        qdev_realize(DEVICE(cpuobj), NULL, &error_fatal);
        cpus[i] = ARM_CPU(cpuobj);
        qemu_register_reset(zv1_cpu_reset, cpus[i]);
    }

    mpcore = qdev_new(TYPE_A9MPCORE_PRIV);
    qdev_prop_set_uint32(mpcore, "num-cpu", ncpu);
    qdev_prop_set_uint32(mpcore, "num-irq", 256);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(mpcore), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(mpcore), 0, ZV1_MPCORE_BASE);

    for (i = 0; i < ncpu; i++) {
        sysbus_connect_irq(SYS_BUS_DEVICE(mpcore), i,
                           qdev_get_gpio_in(DEVICE(cpus[i]), ARM_CPU_IRQ));
        sysbus_connect_irq(SYS_BUS_DEVICE(mpcore), i + ncpu,
                           qdev_get_gpio_in(DEVICE(cpus[i]), ARM_CPU_FIQ));
    }
    for (i = 0; i < ARRAY_SIZE(irq); i++) {
        irq[i] = qdev_get_gpio_in(mpcore, i);
    }

    /* L2 cache (CXD900X0_PL310_BASE). */
    sysbus_create_simple("l2x0", ZV1_L2C_BASE, NULL);

    /* UART0: PL011 console (ttyAM0); needs tx-level-irq behaviour. */
    dev = qdev_new(TYPE_PL011);
    qdev_prop_set_chr(dev, "chardev", serial_hd(0));
    qdev_prop_set_bit(dev, "tx-level-irq", true);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, ZV1_UART0_BASE);
    sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0, irq[ZV1_UART0_IRQ - 32]);

    /* UART3 is ttyAM1 (Bluetooth). Hardware flow control gates TX on
     * CTS. Model a ready peer so the driver can drain its output queue. */
    dev = qdev_new(TYPE_PL011);
    qdev_prop_set_chr(dev, "chardev", serial_hd(1));
    qdev_prop_set_bit(dev, "cts-asserted", true);
    qdev_prop_set_bit(dev, "tx-level-irq", true);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, ZV1_UART3_BASE);
    sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0, irq[ZV1_UART3_IRQ - 32]);

    for (i = 0; i < ZV1_NUM_TIMERS; i++) {
        DeviceState *timer = qdev_new("sony-hwtimer");
        SysBusDevice *sbd = SYS_BUS_DEVICE(timer);

        sysbus_realize_and_unref(sbd, &error_fatal);
        sysbus_mmio_map(sbd, 0, ZV1_TIMER_BASE + i * 0x100);
        sysbus_connect_irq(sbd, 0, irq[ZV1_TIMER_IRQ + i - 32]);
    }

    /* XDMAC (BOSS DMAC): 2 units x 4 channels, SPI 189..196.  The
     * Appframework thread blocks in dmac.ko's boss_hw_dmac_start_wait()
     * until the channel completion IRQ arrives. */
    {
        Zv1Xdmc *xd = g_new0(Zv1Xdmc, 1);
        int c;

        for (c = 0; c < 8; c++) {
            Zv1XdmcTimer *t = g_new0(Zv1XdmcTimer, 1);
            xd->irq[c] = irq[ZV1_XDMAC_IRQ + c - 32];
            t->s = xd;
            t->ch = c;
            xd->timer[c] = timer_new_ns(QEMU_CLOCK_VIRTUAL,
                                        zv1_xdmc_complete, t);
        }
        memory_region_init_io(&xd->mmio, NULL, &zv1_xdmc_ops, xd,
                              "zv1.xdmac", ZV1_XDMAC_SIZE);
        memory_region_add_subregion(sysmem, ZV1_XDMAC_BASE, &xd->mmio);
        zv1_xdmc = xd;
    }

    /* LDEC: BOSS lossless decoder register block + EMMC0 LDEC input
     * window.  Appframework DMAs compressed chunks into the input window
     * and waits for LDEC IRQ 171. */
    {
        Zv1Ldec *ld = g_new0(Zv1Ldec, 1);

        ld->irq = irq[ZV1_LDEC_IRQ - 32];
        ld->in = g_malloc(ZV1_LDEC_MAX_IN);
        memory_region_init_io(&ld->regs_mmio, NULL, &zv1_ldec_regs_ops, ld,
                              "zv1.ldec", ZV1_LDEC_SIZE);
        memory_region_add_subregion(sysmem, ZV1_LDEC_BASE, &ld->regs_mmio);
        memory_region_init_io(&ld->in_mmio, NULL, &zv1_ldec_in_ops, ld,
                              "zv1.ldec_in", ZV1_LDEC_IN_SIZE);
        memory_region_add_subregion(sysmem, ZV1_LDEC_IN_BASE, &ld->in_mmio);
        zv1_ldec = ld;
    }

    /* eMMC host: standard SDHCI at 0xF0304000, SPI 227 (same block as
     * CXD90045/A7C).  The genuine ALFReD emmc.ko reads the 64-bit
     * capabilities register at +0x40 and BUGs if ADMA2 (bit 19) is clear;
     * the real controller reports 0x05e830b0. */
    {
        DeviceState *sdhci = qdev_new(TYPE_SYSBUS_SDHCI);
        DriveInfo *di = drive_get(IF_SD, 0, 0);
        BlockBackend *blk = di ? blk_by_legacy_dinfo(di) : NULL;

        qdev_prop_set_uint8(sdhci, "sd-spec-version", 3);
        qdev_prop_set_uint64(sdhci, "capareg", ZV1_EMMC_CAPAREG);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(sdhci), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(sdhci), 0, ZV1_EMMC0_BASE);
        sysbus_connect_irq(SYS_BUS_DEVICE(sdhci), 0,
                           irq[ZV1_EMMC0_IRQ - 32]);
        if (blk) {
            DeviceState *card = qdev_new(TYPE_EMMC);

            qdev_prop_set_uint64(card, "boot-partition-size", 4 * MiB);
            qdev_prop_set_uint8(card, "boot-config", 0x08);
            qdev_prop_set_drive_err(card, "drive", blk, &error_fatal);
            qdev_realize_and_unref(card,
                                   qdev_get_child_bus(sdhci, "sd-bus"),
                                   &error_fatal);
        }
    }

    zv1_create_sd(sysmem, irq);

    /* CRCDC clock control (ready bit) and Sugilite clock acknowledge. */
    zv1_create_regs(sysmem, "zv1.crcdc", ZV1_CRCDC_BASE, 0x1000,
                    zv1_crcdc_read, 0);
    sugi = zv1_create_regs(sysmem, "zv1.sugi_clk", ZV1_SUGI_CLK_BASE,
                           0x10000, zv1_sugi_read, 0);
    sugi->regs[0x80 >> 2] = 0x15;

    /* F2A clock/reset blocks: av-cam polls 0xF2A0102C bit1 before bringing
     * up the VPH/engine path, and the kernel clock code reads these ready
     * bits.  Without them the LIRO thread spins forever in a tight loop. */
    {
        static const hwaddr f2a_bases[] = {
            0xF2A01000ULL, 0xF2A11000ULL, 0xF2A12000ULL,
            0xF2A21000ULL, 0xF2A22000ULL, 0xF2A30000ULL
        };
        for (size_t k = 0; k < ARRAY_SIZE(f2a_bases); k++) {
            zv1_create_regs(sysmem, "zv1.f2a_clk", f2a_bases[k], 0x1000,
                            zv1_f2a_read, 0);
        }
    }

    /* DMP SMAPH-S30 ("SUGILITE"/GPE) GPU at 0xF1000000, GIC IRQ 76.  The
     * ZV-1 grm_gles.ko exposes the same BAR/register contract as the A7C,
     * and libObj drives PSC fills, PPF transfers and P3D lists directly. */
    sysbus_create_simple("dmp-smaph-s30", ZV1_GPU_BASE,
                         irq[ZV1_GPU_IRQ - 32]);

    /* VPH display controller + SYSV frame clock (same blocks/IRQs as A7C).
     * SYSV sits inside the 0xF3400000 Sugilite clock stub window, so map it
     * with higher priority.  IRQ 98 = SYSV V, IRQ 101/102 = panel vsync. */
    {
        DeviceState *vph = qdev_new("cxd90014-vph");
        DeviceState *fb;

        qdev_set_id(vph, g_strdup("vph"), &error_fatal);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(vph), &error_fatal);
        sysbus_mmio_map_overlap(SYS_BUS_DEVICE(vph), 0, ZV1_VPH_BASE, 1);
        sysbus_mmio_map_overlap(SYS_BUS_DEVICE(vph), 1, ZV1_SYSV_BASE, 1);
        sysbus_connect_irq(SYS_BUS_DEVICE(vph), 0, irq[ZV1_SYSV_IRQ - 32]);
        sysbus_connect_irq(SYS_BUS_DEVICE(vph), 1,
                           irq[ZV1_VPH_IRQ_OUT0 - 32]);
        sysbus_connect_irq(SYS_BUS_DEVICE(vph), 2,
                           irq[ZV1_VPH_IRQ_OUT1 - 32]);

        /* Debug viewer following the latest GPU PPF display transfer. */
        fb = qdev_new("sony-fbview");
        qdev_set_id(fb, g_strdup("fbview"), &error_fatal);
        object_property_set_str(OBJECT(fb), "fb", "ppf", &error_fatal);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(fb), &error_fatal);
    }

    /* PCIe root complexes (DBI + 0x20000 ctrl, link-up bit 30). */
    for (i = 0; i < 2; i++) {
        zv1_create_regs(sysmem, i ? "zv1.pcie1" : "zv1.pcie0",
                        ZV1_PCIE0_DBI + i * ZV1_PCIE_STRIDE, ZV1_PCIE_STRIDE,
                        zv1_pcie_read, 0);
    }

    /* Sparse read-back catch-all for the rest of the SoC map. */
    ca = g_new0(Zv1Catchall, 1);
    ca->regs = g_hash_table_new(g_direct_hash, g_direct_equal);
    ca->counts = g_hash_table_new(g_direct_hash, g_direct_equal);
    memory_region_init_io(&ca->mmio, NULL, &zv1_catchall_ops, ca,
                          "zv1.io", ZV1_IO_SIZE);
    memory_region_add_subregion_overlap(sysmem, ZV1_IO_BASE, &ca->mmio, -1000);

    /* Boot deliverables: stubs, pgd, ATAGS, kemco.  The kernel and initrd
     * are provided with -kernel / -initrd and placed like the real EXBL. */
    zv1_write_stubs(ncpu);
    zv1_write_pgd();
    zv1_write_backup();
    zv1_write_avcam();
    if (zv1_clock_flag) {
        /* udate_init_clock reads the boot word pointed to by Backup
         * 0xfa00a5 on this ZV-1 dump. This is not a running RTC. */
        uint32_t flag = cpu_to_le32(1);
        rom_add_blob_fixed("zv1-clock-flag", &flag, sizeof(flag), 0x200210e4);
    }
    if (machine->kernel_filename) {
        int64_t initrd_size = 0;

        load_image_targphys(machine->kernel_filename, ZV1_KERNEL_ENTRY,
                            ZV1_INITRD_ADDR - ZV1_KERNEL_ENTRY, &error_fatal);
        if (machine->initrd_filename) {
            initrd_size = load_image_targphys(machine->initrd_filename,
                                              ZV1_INITRD_ADDR, ZV1_INITRD_MAX,
                                              &error_fatal);
        }
        zv1_write_kemco(machine->kernel_cmdline);
        zv1_write_atags(initrd_size > 0 ? (uint32_t)initrd_size : 0);
    } else {
        zv1_write_kemco(machine->kernel_cmdline);
        zv1_write_atags(0);
    }
}

static void zv1_class_init(ObjectClass *oc, const void *data)
{
    /*
     * Upstream QEMU 11.1.2 has no cortex-a5 model (the A7C fork adds one);
     * cortex-a9 is the closest available ARMv7 MPCore and was also used by
     * the zve10 board for the same kernel family.  cortex-a7 is accepted as
     * a VFPv4 alternative for bring-up experiments.
     */
    static const char * const valid_cpu_types[] = {
        ARM_CPU_TYPE_NAME("cortex-a9"),
        ARM_CPU_TYPE_NAME("cortex-a7"),
        NULL
    };
    MachineClass *mc = MACHINE_CLASS(oc);

    mc->desc = "Sony ZV-1 (DSC-ZV1, CXD900x0 gen1)";
    mc->init = zv1_init;
    mc->max_cpus = ZV1_MAX_CPUS;
    mc->default_cpus = ZV1_MAX_CPUS;
    mc->valid_cpu_types = valid_cpu_types;
    mc->default_cpu_type = ARM_CPU_TYPE_NAME("cortex-a9");
    mc->default_ram_size = 1 * GiB;
    mc->default_ram_id = "zv1-ddr0";
    mc->ignore_memory_transaction_failures = true;
    object_class_property_add_str(OBJECT_CLASS(mc), "kemco", zv1_get_kemco,
                                  zv1_set_kemco);
    object_class_property_set_description(OBJECT_CLASS(mc), "kemco",
        "real /setting/kemco.txt boot parameters loaded at PA 0x103000");
    object_class_property_add_bool(OBJECT_CLASS(mc), "clock-flag",
                                   zv1_get_clock_flag, zv1_set_clock_flag);
    object_class_property_add_str(OBJECT_CLASS(mc), "backup", zv1_get_backup,
                                  zv1_set_backup);
    object_class_property_set_description(OBJECT_CLASS(mc), "backup",
        "real /setting/Backup.bin preloaded to its header physical address");
    object_class_property_add_str(OBJECT_CLASS(mc), "avcam", zv1_get_avcam,
                                  zv1_set_avcam);
    object_class_property_set_description(OBJECT_CLASS(mc), "avcam",
        "real /system/av-cam.bin (LIRO firmware) preloaded at PA 0x035c6000");
}

static const TypeInfo zv1_info = {
    .name = MACHINE_TYPE_NAME("sony-zv1"),
    .parent = TYPE_MACHINE,
    .class_init = zv1_class_init,
    .interfaces = arm_machine_interfaces,
};

static void zv1_machine_register_types(void)
{
    type_register_static(&zv1_info);
}
type_init(zv1_machine_register_types);
