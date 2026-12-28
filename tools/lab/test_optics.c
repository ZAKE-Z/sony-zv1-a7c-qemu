/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <assert.h>
#include <stdio.h>

#include "../../zv1/board/zv1_optics.h"

enum { W = 160, H = 120 };
static uint8_t input[W * H], output[W * H];

static void set(Zv1Optics *s, unsigned op, uint32_t arg)
{
    assert(zv1_optics_command(s, op, arg, NULL, NULL) == 0);
}

static void frame(Zv1Optics *s, int dx, int dy)
{
    uint32_t n = zv1_optics_read(s, ZV1_OPTICS_R_FRAME);
    assert(zv1_optics_command(s, ZV1_OPTICS_FRAME, zv1_optics_pack(dx, dy),
                              input, output) == 0);
    assert(zv1_optics_read(s, ZV1_OPTICS_R_FRAME) == n + 1u);
}

static void checkerboard(int delta)
{
    int x, y;
    for (y = 0; y < H; y++) {
        for (x = 0; x < W; x++) {
            input[y * W + x] = (uint8_t)(((x + y) & 1) * delta);
        }
    }
}

static void test_abi(void)
{
    static const uint32_t expected[32] = {
        2, 4, 0, 119, 1000, 1, 1, 1,
        (uint32_t)-13, 12, (uint32_t)-9, 8, 0, 0, 8, 999,
    };
    static const struct {
        unsigned op;
        uint32_t arg;
        unsigned result;
    } invalid[] = {
        { 31, 0, 1 }, { 40, 0, 1 }, { 63, 0, 1 }, { 64, 0, 1 },
        { 32, 1, 1 }, { 33, 3, 1 }, { 34, W, 1 }, { 34, H << 16, 1 },
        { 34, UINT32_MAX, 1 }, { 35, 1001, 1 }, { 36, UINT32_MAX, 1 },
        { 37, 3, 1 }, { 38, 1, 1 }, { 38, 0, 5 }, { 39, 33, 1 },
        { 39, 0xffdf, 1 }, { 39, 33u << 16, 1 }, { 39, 0xffdf0000u, 1 },
        { 39, 0x8000, 1 }, { 39, 0x7fff0000u, 1 },
    };
    Zv1Optics s = { 0 }, before;
    unsigned i;

    assert(ZV1_OPTICS_SIZE == sizeof(input));
    assert(zv1_optics_read(&s, 2) == 80 && zv1_optics_read(&s, 3) == 60);
    assert(zv1_optics_pack(-13, 12) == 0x000cfff3u);
    memset(input, 255, sizeof(input));
    set(&s, 33, 2);
    set(&s, 34, 119u << 16);
    set(&s, 35, 1000);
    set(&s, 36, 1);
    set(&s, 37, 1);
    assert(zv1_optics_command(&s, 39, 0x000cfff3u, input, output) == 0);
    assert(memcmp(input, output, sizeof(input)) == 0);
    for (i = 0; i < 32; i++) {
        assert(zv1_optics_read(&s, i) == expected[i]);
    }
    assert(zv1_optics_read(&s, 32) == 0);
    assert(zv1_optics_read(&s, UINT32_MAX) == 0);
    assert(zv1_optics_read(NULL, 2) == 0);

    memcpy(&before, &s, sizeof(s));
    memset(output, 42, sizeof(output));
    for (i = 0; i < sizeof(invalid) / sizeof(invalid[0]); i++) {
        assert(zv1_optics_command(&s, invalid[i].op, invalid[i].arg,
                                  input, output) == invalid[i].result);
    }
    assert(zv1_optics_command(NULL, 39, 0, input, output) == 5);
    assert(zv1_optics_command(&s, 39, 0, NULL, output) == 5);
    assert(zv1_optics_command(&s, 39, 0, input, NULL) == 5);
    assert(zv1_optics_command(&s, 39, 0, input, input) == 5);
    assert(memcmp(&s, &before, sizeof(s)) == 0);
    assert(zv1_optics_command(&s, 32, 0, input, output) == 0);
    for (i = 0; i < sizeof(input); i++) {
        assert(input[i] == 255 && output[i] == 42);
    }
    for (i = 0; i < 32; i++) {
        assert(zv1_optics_read(&s, i) == (i == 2 ? 80u : i == 3 ? 60u : 0u));
    }
    s.frame = UINT32_MAX;
    frame(&s, 0, 0);
}

static void test_single_af(void)
{
    Zv1Optics s = { 0 };

    checkerboard(255);
    set(&s, ZV1_OPTICS_SET_TARGET, 240);
    frame(&s, 0, 0);
    assert(s.mode == ZV1_OPTICS_AF_S && s.status == ZV1_OPTICS_SEEKING);
    assert(s.lens == 100 && s.blur == 2);
    assert(s.contrast == 255 && s.sharpness == 11);
    frame(&s, 0, 0);
    assert(s.lens == 200 && s.blur == 1 && s.sharpness == 29);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_LOCKED && s.lens == 240);
    assert(s.blur == 0 && s.sharpness == 255);
    assert(memcmp(input, output, sizeof(input)) == 0);

    set(&s, ZV1_OPTICS_SET_TARGET, 0);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_LOCKED && s.lens == 240 && s.blur == 2);
    set(&s, ZV1_OPTICS_TRIGGER, 0);
    assert(s.status == ZV1_OPTICS_IDLE);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_SEEKING && s.lens == 140);
    memset(input, 50, sizeof(input));
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_LOW_CONTRAST && s.lens == 140);
    checkerboard(255);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_LOW_CONTRAST && s.lens == 140);
    set(&s, ZV1_OPTICS_SET_LENS, 100);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_LOCKED && s.lens == 0);
}

static void test_tracking(void)
{
    Zv1Optics s = { 0 };

    set(&s, ZV1_OPTICS_SET_MODE, ZV1_OPTICS_AF_C);
    set(&s, ZV1_OPTICS_SET_TARGET, 170);
    checkerboard(3);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_LOW_CONTRAST && s.lens == 0);
    checkerboard(4);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_SEEKING && s.lens == 50);
    checkerboard(7);
    frame(&s, 0, 0);
    assert(s.lens == 100);
    checkerboard(8);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_LOCKED && s.lens == 170);
    set(&s, ZV1_OPTICS_SET_TARGET, 25);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_SEEKING && s.lens == 70);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_LOCKED && s.lens == 25);
}

static void test_focus_point(void)
{
    Zv1Optics s = { 0 };
    int x, y;

    memset(input, 0, sizeof(input));
    for (y = H - 17; y < H; y++) {
        for (x = W - 17; x < W; x++) {
            input[y * W + x] = (uint8_t)(((x + y) & 1) * 255);
        }
    }
    set(&s, ZV1_OPTICS_SET_TARGET, 100);
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_LOW_CONTRAST && s.lens == 0);
    set(&s, ZV1_OPTICS_SET_POINT, zv1_optics_pack(W - 1, H - 1));
    frame(&s, 0, 0);
    assert(s.status == ZV1_OPTICS_LOCKED && s.contrast == 255);
    set(&s, ZV1_OPTICS_SET_MODE, ZV1_OPTICS_AF_C);
    frame(&s, 17, 17);
    assert(s.status == ZV1_OPTICS_LOW_CONTRAST);
    assert(s.contrast == 0 && s.sharpness == 0);
    frame(&s, -32, -32);
    assert(s.contrast == 0 && s.sharpness == 0);
    set(&s, ZV1_OPTICS_SET_POINT, zv1_optics_pack(119, 79));
    frame(&s, -32, -32);
    assert(s.status == ZV1_OPTICS_LOCKED && s.sharpness == 255);
    set(&s, ZV1_OPTICS_SET_POINT, 0);
    frame(&s, 32, 32);
    assert(s.status == ZV1_OPTICS_LOW_CONTRAST && s.sharpness == 0);
}

/* Direct convolution oracle independent of the sliding window renderer. */
static uint8_t reference_pixel(int x, int y, int r)
{
    int i, j, sum = 0;
    int area = (2 * r + 1) * (2 * r + 1);
    for (j = y - r; j <= y + r; j++) {
        int row = j < 0 ? 0 : j >= H ? H - 1 : j;
        for (i = x - r; i <= x + r; i++) {
            int col = i < 0 ? 0 : i >= W ? W - 1 : i;
            sum += input[row * W + col];
        }
    }
    return (uint8_t)((sum + area / 2) / area);
}

static void test_manual_and_stabilization(void)
{
    static const struct {
        int stab, dx, dy, rx, ry, error;
    } sequence[] = {
        { 0,   6,  -5,   6,  -5,    0 },
        { 1,   6,  -5,   3,  -3,    0 },
        { 2,   6,  -5,   0,   0,    0 },
        { 1,  -1,   1,  -1,   1,    1 },
        { 2,  -8,   8,   0,   0,  125 },
        { 2, -10,   9,  -2,   1,  126 },
        { 0,   0,   0,   0,   0,  375 },
        { 0, -32,  32, -32,  32,  500 },
        { 1,  32, -32,  28, -28,  625 },
        { 2, -32, -32, -24, -24,  750 },
        { 1,  -7,   9,  -4,   5,  875 },
        { 0,  32,  32,  32,  32, 1000 },
    };
    Zv1Optics s = { 0 };
    uint8_t original[W * H];
    unsigned i;
    int x, y;

    for (y = 0; y < H; y++) {
        for (x = 0; x < W; x++) {
            input[y * W + x] = (uint8_t)(17 * x + 43 * y + x * y);
        }
    }
    memcpy(original, input, sizeof(input));
    set(&s, ZV1_OPTICS_SET_MODE, ZV1_OPTICS_MF);
    set(&s, ZV1_OPTICS_SET_LENS, 1000);
    for (i = 0; i < sizeof(sequence) / sizeof(sequence[0]); i++) {
        int radius = (sequence[i].error + 124) / 125;
        set(&s, ZV1_OPTICS_SET_TARGET, (uint32_t)(1000 - sequence[i].error));
        set(&s, ZV1_OPTICS_SET_STAB, (uint32_t)sequence[i].stab);
        frame(&s, sequence[i].dx, sequence[i].dy);
        assert(s.status == ZV1_OPTICS_MANUAL && s.lens == 1000);
        assert(s.rx == sequence[i].rx && s.ry == sequence[i].ry);
        assert(s.blur == radius);
        assert(memcmp(input, original, sizeof(input)) == 0);
        for (y = 0; y < H; y++) {
            for (x = 0; x < W; x++) {
                assert(output[y * W + x] ==
                       reference_pixel(x - s.rx, y - s.ry, radius));
            }
        }
    }
}

int main(void)
{
    test_abi();
    test_single_af();
    test_tracking();
    test_focus_point();
    test_manual_and_stabilization();
    puts("zv1 optics: PASS (ABI, AF-S, AF-C, ROI, MF, stabilization, pixels)");
    return 0;
}
