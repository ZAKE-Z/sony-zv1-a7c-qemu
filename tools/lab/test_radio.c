/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "../../zv1/board/zv1_radio.h"

#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Exercise the numeric command/word ABI independently of its enum values. */
static void command(Zv1Radio *s, unsigned op, unsigned arg, unsigned expected)
{
    Zv1Radio before = *s;
    unsigned rc = zv1_radio_command(s, op, arg);
    unsigned i;

    if (rc != expected) {
        fprintf(stderr, "op=%u arg=%u: rc=%u, expected %u\n",
                op, arg, rc, expected);
        exit(EXIT_FAILURE);
    }
    if (rc) {
        for (i = 0; i < 32; i++) {
            assert(zv1_radio_read(s, i) == zv1_radio_read(&before, i));
        }
    }
    for (i = 9; i < 32; i++) {
        assert(zv1_radio_read(s, i) == 0);
    }
    assert(zv1_radio_read(s, 32) == 0);
    assert(zv1_radio_read(s, UINT_MAX) == 0);
}

static void check_words(const Zv1Radio *s, unsigned wifi, unsigned aps,
                        unsigned ap, unsigned bt, unsigned peers,
                        unsigned paired, unsigned peer, unsigned presses)
{
    const unsigned words[] = { wifi, aps, ap, bt, peers, paired, peer, presses };
    unsigned i;

    for (i = 0; i < 8; i++) {
        assert(zv1_radio_read(s, i) == words[i]);
    }
}

static void test_fixtures(void)
{
    assert(!strcmp(zv1_radio_wifi_name(1), "Lab-A"));
    assert(!strcmp(zv1_radio_wifi_name(2), "Lab-B"));
    assert(!strcmp(zv1_radio_wifi_name(3), "Lab-Guest"));
    assert(!strcmp(zv1_radio_bt_name(1), "Lab-Remote"));
    assert(!strcmp(zv1_radio_bt_name(2), "Lab-Phone"));
    assert(!strcmp(zv1_radio_bt_name(3), "Lab-Pad"));
    assert(!*zv1_radio_wifi_name(0) && !*zv1_radio_wifi_name(UINT_MAX));
    assert(!*zv1_radio_bt_name(0) && !*zv1_radio_bt_name(4));
}

static void test_validation(void)
{
    Zv1Radio s = { 0 };
    unsigned op;

    check_words(&s, 0, 0, 0, 0, 0, 0, 0, 0);
    command(&s, 0, 0, 1);
    command(&s, 12, 2, 1);
    command(&s, 13, 1, 1);
    for (op = 14; op <= 32; op++) {
        command(&s, op, 0, 1);
    }
    command(&s, UINT_MAX, UINT_MAX, 1);
    for (op = 1; op <= 11; op++) {
        if (op == 1 || op == 5) {
            command(&s, op, 2, 1);
        } else if (op == 3 || (op >= 7 && op <= 9)) {
            command(&s, op, 0, 1);
            command(&s, op, 1, 2);
        } else {
            command(&s, op, 1, 1);
            command(&s, op, 0, 2);
        }
    }
    command(&s, 1, 1, 0);
    command(&s, 5, 1, 0);
    command(&s, 3, 4, 3);
    command(&s, 7, UINT_MAX, 3);
    command(&s, 8, 33, 3);
    command(&s, 9, 256, 3);
    command(&s, 4, 0, 5);
    command(&s, 8, 1, 5);
    command(&s, 9, 1, 5);
    command(&s, 10, 0, 5);
    command(&s, 11, 0, 5);
}

static void test_links(void)
{
    Zv1Radio s = { 0 };

    command(&s, 1, 1, 0); /* Wi-Fi on, scan, connect */
    command(&s, 2, 0, 0);
    command(&s, 3, 1, 0);
    command(&s, 6, 0, 2); /* BT still off */
    check_words(&s, 1, 7, 1, 0, 0, 0, 0, 0);
    command(&s, 3, 2, 0);
    command(&s, 5, 1, 0); /* BT on, scan, pair both usable peers */
    command(&s, 6, 0, 0);
    command(&s, 7, 1, 0);
    command(&s, 7, 2, 0);
    check_words(&s, 1, 7, 2, 1, 7, 3, 0, 0);
    command(&s, 9, 1, 0);
    command(&s, 11, 0, 0);
    command(&s, 11, 0, 0);
    command(&s, 9, 1, 0); /* repeat connect and power-on preserve session */
    command(&s, 1, 1, 0);
    command(&s, 5, 1, 0);
    command(&s, 3, 3, 4);
    command(&s, 7, 3, 4);
    command(&s, 9, 3, 4);
    command(&s, 9, UINT_MAX, 3);
    check_words(&s, 1, 7, 2, 1, 7, 3, 1, 2);

    command(&s, 9, 2, 0); /* phone cannot send shutter presses */
    command(&s, 11, 0, 5);
    check_words(&s, 1, 7, 2, 1, 7, 3, 2, 0);
    command(&s, 9, 1, 0);
    command(&s, 11, 0, 0);
    command(&s, 8, 2, 0); /* removing a different peer keeps the link */
    command(&s, 9, 2, 5);
    check_words(&s, 1, 7, 2, 1, 7, 1, 1, 1);
    command(&s, 10, 0, 0);
    command(&s, 4, 0, 0);
    check_words(&s, 1, 7, 0, 1, 7, 1, 0, 0);

    command(&s, 3, 1, 0);
    command(&s, 9, 1, 0);
    command(&s, 11, 0, 0);
    command(&s, 1, 0, 0);
    check_words(&s, 0, 0, 0, 1, 7, 1, 1, 1);
    command(&s, 5, 0, 0);
    check_words(&s, 0, 0, 0, 0, 0, 1, 0, 0);
    command(&s, 9, 1, 2);
    command(&s, 1, 1, 0);
    command(&s, 5, 1, 0);
    check_words(&s, 1, 0, 0, 1, 0, 1, 0, 0);
    command(&s, 3, 2, 0); /* reconnect by known ID without rescanning */
    command(&s, 9, 1, 0);
    command(&s, 11, 0, 0);
    command(&s, 8, 1, 0); /* removing active peer drops link and counter */
    check_words(&s, 1, 0, 2, 1, 0, 0, 0, 0);
    command(&s, 7, 2, 0);
    command(&s, 12, 1, 0);
    check_words(&s, 0, 0, 0, 0, 0, 2, 0, 0);
    assert(zv1_radio_read(&s, 8) == 1);
    command(&s, 1, 1, 5);
    command(&s, 5, 1, 5);
    command(&s, 13, 0, 0);
    check_words(&s, 0, 0, 0, 0, 0, 0, 0, 0);
    assert(zv1_radio_read(&s, 8) == 1);
    command(&s, 12, 0, 0);
    assert(zv1_radio_read(&s, 8) == 0);
    command(&s, 1, 1, 0);
    memset(&s, 0, sizeof(s)); /* board reset */
    check_words(&s, 0, 0, 0, 0, 0, 0, 0, 0);
}

int main(void)
{
    test_fixtures();
    test_validation();
    test_links();
    puts("ZV-1 offline radio tests passed");
    return 0;
}
