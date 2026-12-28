/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef HW_SD_BULK_H
#define HW_SD_BULK_H

/* Return zero to use the ordinary byte path. */
size_t sd_read_block_chunk(SDState *sd, uint8_t *buf, size_t len);

#endif
