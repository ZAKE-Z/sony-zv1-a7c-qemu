/* SPDX-License-Identifier: GPL-2.0-or-later
 * Optional deterministic test peripheral. No DMA, host radios or network
 * backends. The two fixed-size Y8 buffers belong to this machine only.
 */
#ifndef HW_ARM_ZV1_LAB_MMIO_H
#define HW_ARM_ZV1_LAB_MMIO_H

#include "zv1_lab.h"
#include "zv1_radio.h"
#include "zv1_optics.h"

typedef struct Zv1Lab {
    MemoryRegion mmio;
    uint32_t seq;
    /* Optional board display sink. Only completed frames and resets publish. */
    void (*publish)(const uint8_t *pixels);
    struct {
        uint32_t arg, cmd, rc;
        Zv1Radio radio;
        Zv1Optics optics;
        uint8_t input[LAB_BYTES], output[LAB_BYTES];
    } state;
} Zv1Lab;

static void zv1_lab_reset(void *opaque)
{
    Zv1Lab *s = opaque;

    s->seq = 0;
    memset(&s->state, 0, sizeof(s->state));
    if (s->publish) {
        s->publish(s->state.output);
    }
}

static uint64_t zv1_lab_read(void *opaque, hwaddr off, unsigned size)
{
    Zv1Lab *s = opaque;

    switch (off) {
    case LAB_ID:
        return ZV1_LAB_MAGIC;
    case LAB_ARG:
        return s->state.arg;
    case LAB_CMD:
        return s->state.cmd;
    case LAB_RC:
        return s->state.rc;
    case LAB_SEQ:
        return s->seq;
    case LAB_RADIO ... LAB_RADIO + 127:
        return zv1_radio_read(&s->state.radio, (off - LAB_RADIO) / 4);
    case LAB_OPTICS ... LAB_OPTICS + 127:
        return zv1_optics_read(&s->state.optics, (off - LAB_OPTICS) / 4);
    case LAB_INPUT ... LAB_INPUT + LAB_BYTES - 4:
        return ldl_le_p(s->state.input + (off - LAB_INPUT));
    case LAB_OUTPUT ... LAB_OUTPUT + LAB_BYTES - 4:
        return ldl_le_p(s->state.output + (off - LAB_OUTPUT));
    default:
        return 0;
    }
}

static void zv1_lab_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    Zv1Lab *s = opaque;
    uint32_t arg = s->state.arg;

    switch (off) {
    case LAB_ARG:
        s->state.arg = value;
        break;
    case LAB_CMD:
        s->state.cmd = value;
        if (!value && !arg) {
            memset(&s->state, 0, sizeof(s->state));
        } else if (value >= 1 && value < 32) {
            s->state.rc = zv1_radio_command(&s->state.radio, value, arg);
        } else if (value >= 32 && value < 64) {
            s->state.rc = zv1_optics_command(&s->state.optics, value, arg,
                                             s->state.input, s->state.output);
        } else {
            s->state.rc = 1;
        }
        if (!s->state.rc && s->publish &&
            (value == 0 || value == ZV1_OPTICS_FRAME)) {
            s->publish(s->state.output);
        }
        s->seq++;
        break;
    case LAB_INPUT ... LAB_INPUT + LAB_BYTES - 4:
        stl_le_p(s->state.input + (off - LAB_INPUT), value);
        break;
    }
}

static const MemoryRegionOps zv1_lab_ops = {
    .read = zv1_lab_read,
    .write = zv1_lab_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

/* Keep the original ZV-1 register ABI, but opt in independently per board. */
static Zv1Lab *camera_lab_init(MemoryRegion *sysmem, const char *option,
                               const char *region)
{
    const char *mode = getenv(option);
    Zv1Lab *s;

    QEMU_BUILD_BUG_ON((int)LAB_BYTES != (int)ZV1_OPTICS_SIZE);
    if (!mode || !*mode || !strcmp(mode, "0")) {
        return NULL;
    }
    if (strcmp(mode, "1")) {
        error_report("%s must be 0 or 1", option);
        exit(EXIT_FAILURE);
    }
    s = g_new0(Zv1Lab, 1);
    memory_region_init_io(&s->mmio, NULL, &zv1_lab_ops, s, region, LAB_SIZE);
    memory_region_add_subregion(sysmem, ZV1_LAB_BASE, &s->mmio);
    qemu_register_reset(zv1_lab_reset, s);
    info_report("%s: isolated radio and optics models at 0x%x", option, ZV1_LAB_BASE);
    return s;
}

#endif
