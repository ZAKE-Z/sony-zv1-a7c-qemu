# 宿主侧性能补丁（2026-12-24）

本目录是 QEMU 源码树中被我们改动的文件**原样副本**（ZV-1 = QEMU v11.1.2）。
所有改动都**只影响宿主机时间**：guest 看到的指令、访存内容与时序不变。

| 文件 | 改动 | 来源 |
|---|---|---|
| `accel/tcg/tb-jmp-cache.h` | `TB_JMP_CACHE_BITS` 12 → 14（跳转缓存 4K → 16K 项） | 上游 `0030-a6700-patch-host_speed.patch` |
| `tcg/region.c` | `tcg_tb_lookup()` 增加 1024 项按代码地址直接映射的结果缓存；插入/删除/整体重置时清空 | 同上 |
| `util/qemu-timer.c` | `-icount` 下 `qemu_clock_notify()` 跳过没有定时器的 AioContext | 同上 |
| `hw/sd/sd.c` | ① eMMC/SD 64 KiB 读前缓冲（任何写入即失效，避免每 512 字节块一次 `blk_pread()`）；② CMD18 一次返回块内剩余字节（原来每字节一次调用 + 一次 trace） | ① 上游；② 本地（上游同款改法） |
| `meson.build` | 关闭 `-fzero-call-used-regs=used-gpr` | 上游 |

上游出处：<https://github.com/AlphaPrism-dev/emulators/pull/15>
（`emulators/qemu-a6700/patches/qemu-11.1.4/0030-a6700-patch-host_speed.patch`）。

## 重新应用

`zve10-qemu` 的 `work/qemu-src` 是解包后的 QEMU 11.1.2 源码树（不在 git 里），重建前按相对路径覆盖：

```bash
cp -r host-speed/* <zve10-qemu>/work/qemu-src/
ninja -C <zve10-qemu>/work/qemu-src/build-zve10 qemu-system-arm
```
