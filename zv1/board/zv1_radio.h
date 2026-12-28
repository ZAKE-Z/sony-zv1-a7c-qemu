/* SPDX-License-Identifier: GPL-2.0-or-later
 * Offline ZV-1 lab radio model, shared by the board and guest tools.
 * All identifiers refer to the fixed fixtures below. No host I/O.
 */
#ifndef ZV1_RADIO_H
#define ZV1_RADIO_H

#include <stdint.h>

/* Power takes 0/1, ID commands take a nonzero ID, all others take 0. */
enum {
    ZV1_RADIO_WIFI_POWER      = 1,
    ZV1_RADIO_WIFI_SCAN       = 2,
    ZV1_RADIO_WIFI_CONNECT    = 3,  /* AP ID */
    ZV1_RADIO_WIFI_DISCONNECT = 4,
    ZV1_RADIO_BT_POWER        = 5,
    ZV1_RADIO_BT_SCAN         = 6,
    ZV1_RADIO_BT_PAIR         = 7,  /* peer ID */
    ZV1_RADIO_BT_UNPAIR       = 8,  /* peer ID */
    ZV1_RADIO_BT_CONNECT      = 9,  /* peer ID */
    ZV1_RADIO_BT_DISCONNECT   = 10,
    ZV1_RADIO_BT_PRESS        = 11, /* one shutter press from Lab-Remote */
    ZV1_RADIO_AIRPLANE       = 12, /* 1: drop both links; 0: allow manual power */
    ZV1_RADIO_RESET          = 13, /* clear radio state only */
};

enum {
    ZV1_RADIO_OK        = 0,
    ZV1_RADIO_BAD_ARG   = 1, /* includes unknown commands */
    ZV1_RADIO_OFF       = 2,
    ZV1_RADIO_NOT_FOUND = 3,
    ZV1_RADIO_REJECTED  = 4,
    ZV1_RADIO_BAD_STATE = 5,
};

/* Word indices. Masks use bit (ID - 1); connected ID 0 means disconnected. */
enum {
    ZV1_RADIO_R_WIFI_ON     = 0,
    ZV1_RADIO_R_WIFI_SEEN   = 1,
    ZV1_RADIO_R_WIFI_ID     = 2,
    ZV1_RADIO_R_BT_ON       = 3,
    ZV1_RADIO_R_BT_SEEN     = 4,
    ZV1_RADIO_R_BT_PAIRED   = 5,
    ZV1_RADIO_R_BT_ID       = 6,
    ZV1_RADIO_R_BT_PRESSES  = 7,
    ZV1_RADIO_R_AIRPLANE    = 8,
};

enum {
    ZV1_RADIO_BT_REMOTE_ID = 1,
    ZV1_RADIO_DENIED_ID    = 3, /* visible but rejects connections/pairing */
    ZV1_RADIO_MAX_ID       = 3,
    ZV1_RADIO_SCAN_MASK    = (1u << ZV1_RADIO_MAX_ID) - 1,
};

static inline const char *zv1_radio_wifi_name(unsigned id)
{
    static const char *const names[] = { "", "Lab-A", "Lab-B", "Lab-Guest" };

    return id < sizeof(names) / sizeof(names[0]) ? names[id] : "";
}

static inline const char *zv1_radio_bt_name(unsigned id)
{
    static const char *const names[] = { "", "Lab-Remote", "Lab-Phone", "Lab-Pad" };

    return id < sizeof(names) / sizeof(names[0]) ? names[id] : "";
}

/* Zero initialization is a full reset, including the bond list. */
typedef struct Zv1Radio {
    uint32_t wifi_on;
    uint32_t wifi_seen;
    uint32_t wifi_id;
    uint32_t bt_on;
    uint32_t bt_seen;
    uint32_t bt_paired;
    uint32_t bt_id;
    uint32_t bt_presses;
    uint32_t airplane;
} Zv1Radio;

static inline uint32_t zv1_radio_read(const Zv1Radio *s, unsigned index)
{
    switch (index) {
    case ZV1_RADIO_R_WIFI_ON:
        return s->wifi_on;
    case ZV1_RADIO_R_WIFI_SEEN:
        return s->wifi_seen;
    case ZV1_RADIO_R_WIFI_ID:
        return s->wifi_id;
    case ZV1_RADIO_R_BT_ON:
        return s->bt_on;
    case ZV1_RADIO_R_BT_SEEN:
        return s->bt_seen;
    case ZV1_RADIO_R_BT_PAIRED:
        return s->bt_paired;
    case ZV1_RADIO_R_BT_ID:
        return s->bt_id;
    case ZV1_RADIO_R_BT_PRESSES:
        return s->bt_presses;
    case ZV1_RADIO_R_AIRPLANE:
        return s->airplane;
    default:
        return 0;
    }
}

static inline void zv1_radio_bt_link(Zv1Radio *s, unsigned id)
{
    if (s->bt_id != id) {
        s->bt_id = id;
        s->bt_presses = 0;
    }
}

/* Scanning populates the visible list; known IDs may be used directly.
 * Errors leave the entire state unchanged, including any live links.
 */
static inline unsigned zv1_radio_command(Zv1Radio *s, unsigned op, unsigned arg)
{
    uint32_t bit;
    int takes_id;

    if (op == ZV1_RADIO_RESET && !arg) {
        *s = (Zv1Radio){ .airplane = s->airplane };
        return ZV1_RADIO_OK;
    }
    if (op == ZV1_RADIO_AIRPLANE && arg <= 1) {
        if (arg) {
            *s = (Zv1Radio){ .airplane = 1, .bt_paired = s->bt_paired };
        } else {
            s->airplane = 0;
        }
        return ZV1_RADIO_OK;
    }
    if (op == ZV1_RADIO_WIFI_POWER || op == ZV1_RADIO_BT_POWER) {
        if (arg > 1) {
            return ZV1_RADIO_BAD_ARG;
        }
        if (arg && s->airplane) {
            return ZV1_RADIO_BAD_STATE;
        }
        if (op == ZV1_RADIO_WIFI_POWER) {
            s->wifi_on = arg;
            if (!arg) {
                s->wifi_seen = 0;
                s->wifi_id = 0;
            }
        } else {
            s->bt_on = arg;
            if (!arg) {
                s->bt_seen = 0;
                zv1_radio_bt_link(s, 0); /* keep bonds across power cycles */
            }
        }
        return ZV1_RADIO_OK;
    }

    if (op < ZV1_RADIO_WIFI_SCAN || op > ZV1_RADIO_BT_PRESS) {
        return ZV1_RADIO_BAD_ARG;
    }
    takes_id = op == ZV1_RADIO_WIFI_CONNECT || op == ZV1_RADIO_BT_PAIR ||
               op == ZV1_RADIO_BT_UNPAIR || op == ZV1_RADIO_BT_CONNECT;
    if (takes_id != (arg != 0)) {
        return ZV1_RADIO_BAD_ARG;
    }
    if (!(op < ZV1_RADIO_BT_POWER ? s->wifi_on : s->bt_on)) {
        return ZV1_RADIO_OFF;
    }
    if (arg > ZV1_RADIO_MAX_ID) {
        return ZV1_RADIO_NOT_FOUND;
    }
    if (arg == ZV1_RADIO_DENIED_ID && op != ZV1_RADIO_BT_UNPAIR) {
        return ZV1_RADIO_REJECTED;
    }
    bit = arg ? 1u << (arg - 1) : 0;

    switch (op) {
    case ZV1_RADIO_WIFI_SCAN:
        s->wifi_seen = ZV1_RADIO_SCAN_MASK;
        break;
    case ZV1_RADIO_WIFI_CONNECT:
        s->wifi_id = arg;
        break;
    case ZV1_RADIO_WIFI_DISCONNECT:
        if (!s->wifi_id) {
            return ZV1_RADIO_BAD_STATE;
        }
        s->wifi_id = 0;
        break;
    case ZV1_RADIO_BT_SCAN:
        s->bt_seen = ZV1_RADIO_SCAN_MASK;
        break;
    case ZV1_RADIO_BT_PAIR:
        s->bt_paired |= bit;
        break;
    case ZV1_RADIO_BT_UNPAIR:
        if (!(s->bt_paired & bit)) {
            return ZV1_RADIO_BAD_STATE;
        }
        s->bt_paired &= ~bit;
        if (s->bt_id == arg) {
            zv1_radio_bt_link(s, 0);
        }
        break;
    case ZV1_RADIO_BT_CONNECT:
        if (!(s->bt_paired & bit)) {
            return ZV1_RADIO_BAD_STATE;
        }
        zv1_radio_bt_link(s, arg);
        break;
    case ZV1_RADIO_BT_DISCONNECT:
        if (!s->bt_id) {
            return ZV1_RADIO_BAD_STATE;
        }
        zv1_radio_bt_link(s, 0);
        break;
    case ZV1_RADIO_BT_PRESS:
        if (s->bt_id != ZV1_RADIO_BT_REMOTE_ID) {
            return ZV1_RADIO_BAD_STATE;
        }
        s->bt_presses++;
        break;
    default:
        return ZV1_RADIO_BAD_ARG;
    }
    return ZV1_RADIO_OK;
}

#endif /* ZV1_RADIO_H */
