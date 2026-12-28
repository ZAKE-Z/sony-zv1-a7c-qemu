/* SPDX-License-Identifier: GPL-2.0-or-later
 * ZV-1 development VM only. Offsets in bytes, aligned LE32 accesses.
 */
#ifndef HW_ARM_ZV1_LAB_H
#define HW_ARM_ZV1_LAB_H

#define ZV1_LAB_BASE 0x53000000u
#define ZV1_LAB_MAGIC 0x3142414cu /* LAB1 */

enum {
    LAB_ID = 0,
    LAB_ARG = 4,
    LAB_CMD = 8,       /* Write to execute synchronously. 0 resets both models. */
    LAB_RC = 12,
    LAB_SEQ = 16,      /* Includes rejected commands; only machine reset clears it. */
    LAB_RADIO = 0x100, /* 32 read-only words per model */
    LAB_OPTICS = 0x200,
    LAB_INPUT = 0x1000,
    LAB_OUTPUT = 0x6000,
    LAB_SIZE = 0xb000,
    LAB_WIDTH = 160,
    LAB_HEIGHT = 120,
    LAB_BYTES = LAB_WIDTH * LAB_HEIGHT,
};

#endif
