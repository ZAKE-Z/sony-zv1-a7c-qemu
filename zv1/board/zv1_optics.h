/* SPDX-License-Identifier: GPL-2.0-or-later
 * Deterministic, single-depth Y8 scene for the optional development board.
 * Shared with the guest CLI. Whole-pixel motion is positive right/down.
 */
#ifndef ZV1_OPTICS_H
#define ZV1_OPTICS_H

#include <stdint.h>
#include <string.h>

enum {
    ZV1_OPTICS_WIDTH = 160,
    ZV1_OPTICS_HEIGHT = 120,
    ZV1_OPTICS_SIZE = ZV1_OPTICS_WIDTH * ZV1_OPTICS_HEIGHT,
    ZV1_OPTICS_MAX_FOCUS = 1000,
    ZV1_OPTICS_MAX_SHAKE = 32,
};

enum {
    ZV1_OPTICS_RESET      = 32, /* 0; reset model only, leave frame RAM alone */
    ZV1_OPTICS_SET_MODE   = 33, /* AF-S, AF-C or MF */
    ZV1_OPTICS_SET_POINT  = 34, /* x in bits 15:0, y in 31:16 */
    ZV1_OPTICS_SET_TARGET = 35, /* best focus for this scene, 0..1000 */
    ZV1_OPTICS_SET_LENS   = 36, /* initial/manual lens position, 0..1000 */
    ZV1_OPTICS_SET_STAB   = 37, /* off, standard or active */
    ZV1_OPTICS_TRIGGER    = 38, /* 0; rearm AF, invalid in MF */
    ZV1_OPTICS_FRAME      = 39, /* signed 16-bit dx,dy packed like x,y */
};

enum { ZV1_OPTICS_AF_S, ZV1_OPTICS_AF_C, ZV1_OPTICS_MF };
enum { ZV1_OPTICS_OFF, ZV1_OPTICS_STANDARD, ZV1_OPTICS_ACTIVE };
enum {
    ZV1_OPTICS_IDLE,
    ZV1_OPTICS_SEEKING,
    ZV1_OPTICS_LOCKED,
    ZV1_OPTICS_LOW_CONTRAST,
    ZV1_OPTICS_MANUAL,
};

enum {
    ZV1_OPTICS_R_MODE = 0,
    ZV1_OPTICS_R_STATUS,
    ZV1_OPTICS_R_X,
    ZV1_OPTICS_R_Y,
    ZV1_OPTICS_R_TARGET,
    ZV1_OPTICS_R_LENS,
    ZV1_OPTICS_R_STAB,
    ZV1_OPTICS_R_FRAME,
    ZV1_OPTICS_R_DX,       /* 8..11: signed displacements as 32-bit words */
    ZV1_OPTICS_R_DY,
    ZV1_OPTICS_R_RX,
    ZV1_OPTICS_R_RY,
    ZV1_OPTICS_R_CONTRAST, /* AF window before defocus, 0..255 */
    ZV1_OPTICS_R_SHARPNESS, /* same window in the rendered frame, 0..255 */
    ZV1_OPTICS_R_BLUR,     /* last rendered box radius, 0..8 */
    ZV1_OPTICS_R_ERROR,    /* live absolute target/lens difference */
};

typedef struct Zv1Optics {
    int mode, status;
    int point_x, point_y; /* relative to center for zero initialization */
    int target, lens, stab;
    uint32_t frame;
    int dx, dy, rx, ry;
    int contrast, sharpness, blur;
} Zv1Optics;

static inline uint32_t zv1_optics_pack(int x, int y)
{
    return ((uint32_t)y << 16) | ((uint32_t)x & 0xffffu);
}

static inline int zv1_optics_s16(uint32_t word)
{
    return (int)(word & 0x7fffu) - (int)(word & 0x8000u);
}

static inline int zv1_optics_clip(int value, int lo, int hi)
{
    return value < lo ? lo : (value > hi ? hi : value);
}

static inline int zv1_optics_diff(int a, int b)
{
    return a > b ? a - b : b - a;
}

static inline uint32_t zv1_optics_read(const Zv1Optics *s, unsigned index)
{
    if (!s) {
        return 0;
    }
    switch (index) {
    case ZV1_OPTICS_R_MODE:      return (uint32_t)s->mode;
    case ZV1_OPTICS_R_STATUS:    return (uint32_t)s->status;
    case ZV1_OPTICS_R_X:
        return (uint32_t)(s->point_x + ZV1_OPTICS_WIDTH / 2);
    case ZV1_OPTICS_R_Y:
        return (uint32_t)(s->point_y + ZV1_OPTICS_HEIGHT / 2);
    case ZV1_OPTICS_R_TARGET:    return (uint32_t)s->target;
    case ZV1_OPTICS_R_LENS:      return (uint32_t)s->lens;
    case ZV1_OPTICS_R_STAB:      return (uint32_t)s->stab;
    case ZV1_OPTICS_R_FRAME:     return s->frame;
    case ZV1_OPTICS_R_DX:        return (uint32_t)s->dx;
    case ZV1_OPTICS_R_DY:        return (uint32_t)s->dy;
    case ZV1_OPTICS_R_RX:        return (uint32_t)s->rx;
    case ZV1_OPTICS_R_RY:        return (uint32_t)s->ry;
    case ZV1_OPTICS_R_CONTRAST:  return (uint32_t)s->contrast;
    case ZV1_OPTICS_R_SHARPNESS: return (uint32_t)s->sharpness;
    case ZV1_OPTICS_R_BLUR:      return (uint32_t)s->blur;
    case ZV1_OPTICS_R_ERROR:
        return (uint32_t)zv1_optics_diff(s->target, s->lens);
    default:
        return 0;
    }
}

static inline int zv1_optics_residual(int motion, int stab)
{
    if (stab == ZV1_OPTICS_STANDARD) {
        return motion - zv1_optics_clip(motion / 2, -4, 4);
    }
    if (stab == ZV1_OPTICS_ACTIVE) {
        return motion - zv1_optics_clip(motion, -8, 8);
    }
    return motion;
}

/* Mean absolute horizontal/vertical neighbor difference over a 17x17
 * viewfinder window. Keep the window inside the frame even at a corner.
 * For AF, project it back onto the unblurred scene using residual motion.
 */
static inline int zv1_optics_detail(const uint8_t *image, int x, int y,
                                    int rx, int ry)
{
    enum { W = ZV1_OPTICS_WIDTH, H = ZV1_OPTICS_HEIGHT, N = 17,
           EDGES = 2 * N * (N - 1) };
    int x0 = zv1_optics_clip(x - N / 2, 0, W - N) - rx;
    int y0 = zv1_optics_clip(y - N / 2, 0, H - N) - ry;
    int sum = 0;
    int i, j;

    for (j = 0; j < N; j++) {
        const uint8_t *row = image + W * zv1_optics_clip(y0 + j, 0, H - 1);
        const uint8_t *prev = image + W * zv1_optics_clip(y0 + j - 1, 0, H - 1);

        for (i = 0; i < N; i++) {
            int col = zv1_optics_clip(x0 + i, 0, W - 1);
            if (i) {
                int left = zv1_optics_clip(x0 + i - 1, 0, W - 1);
                sum += zv1_optics_diff(row[col], row[left]);
            }
            if (j) {
                sum += zv1_optics_diff(row[col], prev[col]);
            }
        }
    }
    return (sum + EDGES / 2) / EDGES;
}

/* AF-S holds either result until rearmed. AF-C retries on every frame.
 * The known scene depth gives direction; local texture gates motion and
 * sets the slew rate. MF never moves the lens automatically.
 */
static inline void zv1_optics_focus(Zv1Optics *s)
{
    int step;

    if (s->mode == ZV1_OPTICS_MF ||
        (s->mode == ZV1_OPTICS_AF_S &&
         (s->status == ZV1_OPTICS_LOCKED ||
          s->status == ZV1_OPTICS_LOW_CONTRAST))) {
        return;
    }
    if (s->contrast < 4) {
        s->status = ZV1_OPTICS_LOW_CONTRAST;
        return;
    }
    step = s->contrast < 8 ? 50 : 100;
    s->lens += zv1_optics_clip(s->target - s->lens, -step, step);
    s->status = s->lens == s->target ? ZV1_OPTICS_LOCKED : ZV1_OPTICS_SEEKING;
}

/* Shift and box-filter with replicated borders. Sliding column sums need
 * one scanline of scratch and just one rounding per pixel (sum <= 73695).
 */
static inline void zv1_optics_render(const Zv1Optics *s, const uint8_t *input,
                                     uint8_t *output)
{
    enum { W = ZV1_OPTICS_WIDTH, H = ZV1_OPTICS_HEIGHT };
    int columns[W] = { 0 };
    int r = s->blur;
    int area = (2 * r + 1) * (2 * r + 1);
    int x, y;

    if (!r && !s->rx && !s->ry) {
        memcpy(output, input, ZV1_OPTICS_SIZE);
        return;
    }
    for (y = -r; y <= r; y++) {
        const uint8_t *row = input + W * zv1_optics_clip(y - s->ry, 0, H - 1);
        for (x = 0; x < W; x++) {
            columns[x] += row[x];
        }
    }
    for (y = 0; y < H; y++) {
        int sum = 0;
        if (y) {
            int sy = y - s->ry;
            const uint8_t *add = input + W * zv1_optics_clip(sy + r, 0, H - 1);
            const uint8_t *sub =
                input + W * zv1_optics_clip(sy - r - 1, 0, H - 1);
            for (x = 0; x < W; x++) {
                columns[x] += add[x] - sub[x];
            }
        }
        for (x = -r; x <= r; x++) {
            sum += columns[zv1_optics_clip(x - s->rx, 0, W - 1)];
        }
        for (x = 0; x < W; x++) {
            int sx = x - s->rx;
            output[y * W + x] = (uint8_t)((sum + area / 2) / area);
            sum += columns[zv1_optics_clip(sx + r + 1, 0, W - 1)];
            sum -= columns[zv1_optics_clip(sx - r, 0, W - 1)];
        }
    }
}

/* Only FRAME needs two separate ZV1_OPTICS_SIZE-byte buffers.
 * Return 0 on success, 1 on bad command/argument, 5 on bad state.
 * Rejected requests leave both the model and the frame buffers unchanged.
 */
static inline unsigned zv1_optics_command(Zv1Optics *s, unsigned op,
                                          uint32_t arg, const uint8_t *input,
                                          uint8_t *output)
{
    int x, y;

    if (!s) {
        return 5;
    }
    switch (op) {
    case ZV1_OPTICS_RESET:
        if (arg) {
            return 1;
        }
        memset(s, 0, sizeof(*s));
        return 0;
    case ZV1_OPTICS_SET_MODE:
        if (arg > ZV1_OPTICS_MF) {
            return 1;
        }
        s->mode = (int)arg;
        break;
    case ZV1_OPTICS_SET_POINT:
        x = (int)(arg & 0xffffu);
        y = (int)(arg >> 16);
        if (x >= ZV1_OPTICS_WIDTH || y >= ZV1_OPTICS_HEIGHT) {
            return 1;
        }
        s->point_x = x - ZV1_OPTICS_WIDTH / 2;
        s->point_y = y - ZV1_OPTICS_HEIGHT / 2;
        break;
    case ZV1_OPTICS_SET_TARGET:
        if (arg > ZV1_OPTICS_MAX_FOCUS) {
            return 1;
        }
        s->target = (int)arg;
        return 0;
    case ZV1_OPTICS_SET_LENS:
        if (arg > ZV1_OPTICS_MAX_FOCUS) {
            return 1;
        }
        s->lens = (int)arg;
        break;
    case ZV1_OPTICS_SET_STAB:
        if (arg > ZV1_OPTICS_ACTIVE) {
            return 1;
        }
        s->stab = (int)arg;
        return 0;
    case ZV1_OPTICS_TRIGGER:
        if (arg) {
            return 1;
        }
        if (s->mode == ZV1_OPTICS_MF) {
            return 5;
        }
        break;
    case ZV1_OPTICS_FRAME:
        x = zv1_optics_s16(arg);
        y = zv1_optics_s16(arg >> 16);
        if (x < -ZV1_OPTICS_MAX_SHAKE || x > ZV1_OPTICS_MAX_SHAKE ||
            y < -ZV1_OPTICS_MAX_SHAKE || y > ZV1_OPTICS_MAX_SHAKE) {
            return 1;
        }
        if (!input || !output || input == output) {
            return 5;
        }
        s->dx = x;
        s->dy = y;
        s->rx = zv1_optics_residual(x, s->stab);
        s->ry = zv1_optics_residual(y, s->stab);
        x = (int)zv1_optics_read(s, ZV1_OPTICS_R_X);
        y = (int)zv1_optics_read(s, ZV1_OPTICS_R_Y);
        s->contrast = zv1_optics_detail(input, x, y, s->rx, s->ry);
        zv1_optics_focus(s);
        s->blur = (zv1_optics_diff(s->target, s->lens) + 124) / 125;
        zv1_optics_render(s, input, output);
        s->sharpness = zv1_optics_detail(output, x, y, 0, 0);
        s->frame++;
        return 0;
    default:
        return 1;
    }
    /* Setting mode, point or lens also starts a new AF acquisition. */
    s->status = s->mode == ZV1_OPTICS_MF ? ZV1_OPTICS_MANUAL : ZV1_OPTICS_IDLE;
    return 0;
}

#endif /* ZV1_OPTICS_H */
