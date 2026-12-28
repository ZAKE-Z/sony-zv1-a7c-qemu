/* SPDX-License-Identifier: GPL-2.0-or-later
 * Optional, immutable sensor fixture for the two development machines.
 * Keep this header identical in both hw/arm overlays.
 */
#ifndef HW_ARM_CAMERA_ISP_H
#define HW_ARM_CAMERA_ISP_H

static void camera_isp_init(MemoryRegion *sysmem)
{
    const char *path = getenv("CAMERA_ISP_INPUT");
    enum {
        WIDTH = 640, HEIGHT = 480, HEADER = 4096, RAW = WIDTH * HEIGHT * 2,
        RGB = WIDTH * HEIGHT * 6, SIZE = HEADER + RAW + RGB,
    };
    static const uint32_t layout[] = {
        1, WIDTH, HEIGHT, 64, 4095, HEADER, RAW, HEADER + RAW, RGB, SIZE,
    };
    g_autoptr(GChecksum) hash = NULL;
    g_autofree uint8_t *buf = NULL;
    uint8_t digest[32];
    gsize len = sizeof(digest);
    FILE *in;
    MemoryRegion *rom;
    unsigned int i;

    if (!path || !*path) {
        return;
    }
    in = fopen(path, "rb");
    if (!in) {
        error_report("CAMERA_ISP_INPUT: %s: %s", path, strerror(errno));
        exit(EXIT_FAILURE);
    }
    buf = g_malloc(SIZE);
    if (fread(buf, 1, SIZE, in) != SIZE || fgetc(in) != EOF ||
        ferror(in) || memcmp(buf, "CAMISP01", 8)) {
        error_report("CAMERA_ISP_INPUT: invalid length or magic");
        exit(EXIT_FAILURE);
    }
    fclose(in);
    for (i = 0; i < ARRAY_SIZE(layout); i++) {
        if (ldl_le_p(buf + 8 + 4 * i) != layout[i]) {
            error_report("CAMERA_ISP_INPUT: invalid layout field %u", i);
            exit(EXIT_FAILURE);
        }
    }
    for (i = 80; i < HEADER; i++) {
        if (buf[i]) {
            error_report("CAMERA_ISP_INPUT: nonzero reserved field");
            exit(EXIT_FAILURE);
        }
    }
    hash = g_checksum_new(G_CHECKSUM_SHA256);
    g_checksum_update(hash, buf + HEADER, RAW + RGB);
    g_checksum_get_digest(hash, digest, &len);
    if (memcmp(digest, buf + 48, sizeof(digest))) {
        error_report("CAMERA_ISP_INPUT: payload SHA-256 mismatch");
        exit(EXIT_FAILURE);
    }
    rom = g_new0(MemoryRegion, 1);
    memory_region_init_rom(rom, NULL, "camera.isp.input", SIZE, &error_fatal);
    memcpy(memory_region_get_ram_ptr(rom), buf, SIZE);
    memory_region_add_subregion(sysmem, 0x52000000, rom);
    info_report("CAMERA_ISP_INPUT: CAMISP01 RGGB12 + linear RGB16 at 0x52000000");
}
#endif
