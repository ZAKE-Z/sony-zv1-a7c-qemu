/* SPDX-License-Identifier: GPL-2.0-or-later
 * Local adapter for lab_replay.py. One invocation per stabilization mode.
 * The private pipe carries native uint32_t words and raw Y8 buffers.
 */
#include <stdio.h>
#include "../../zv1/board/zv1_optics.h"

int main(void)
{
    Zv1Optics scene = { 0 };
    uint8_t input[ZV1_OPTICS_SIZE], output[ZV1_OPTICS_SIZE];
    uint32_t args[4], step[2], words[ZV1_OPTICS_R_ERROR + 1];
    const unsigned setup[] = {
        ZV1_OPTICS_SET_MODE, ZV1_OPTICS_SET_POINT,
        ZV1_OPTICS_SET_LENS, ZV1_OPTICS_SET_STAB,
    };

    if (fread(input, 1, sizeof(input), stdin) != sizeof(input) ||
        fread(args, sizeof(args), 1, stdin) != 1) {
        return 1;
    }
    for (unsigned i = 0; i < sizeof(setup) / sizeof(*setup); i++) {
        if (zv1_optics_command(&scene, setup[i], args[i], NULL, NULL)) {
            return 2;
        }
    }
    for (;;) {
        size_t n = fread(step, 1, sizeof(step), stdin);
        if (!n && feof(stdin)) {
            return fflush(stdout) ? 4 : 0;
        }
        if (n != sizeof(step) ||
            zv1_optics_command(&scene, ZV1_OPTICS_SET_TARGET, step[0], NULL, NULL) ||
            zv1_optics_command(&scene, ZV1_OPTICS_FRAME, step[1], input, output)) {
            return 3;
        }
        for (unsigned i = 0; i < sizeof(words) / sizeof(*words); i++) {
            words[i] = zv1_optics_read(&scene, i);
        }
        if (fwrite(words, sizeof(words), 1, stdout) != 1 ||
            fwrite(output, sizeof(output), 1, stdout) != 1 || fflush(stdout)) {
            return 4;
        }
    }
}
