# 宿主侧性能补丁（2026-12-24）

本目录是 QEMU 源码树中被我们改动的文件**原样副本**（A7C = QEMU v10.1.0）。
所有改动都**只影响宿主机时间**：guest 看到的指令、访存内容与时序不变。

| 文件 | 改动 | 来源 |
|---|---|---|
| `accel/tcg/tb-jmp-cache.h` | `TB_JMP_CACHE_BITS` 12 → 14（跳转缓存 4K → 16K 项） | 上游 `0030-a6700-patch-host_speed.patch` |
| `tcg/region.c` | `tcg_tb_lookup()` 增加 1024 项按代码地址直接映射的结果缓存；插入/删除/整体重置时清空 | 同上 |
| `util/qemu-timer.c` | `-icount` 下 `qemu_clock_notify()` 跳过没有定时器的 AioContext（省掉一次 eventfd 写 + 一次抢 BQL 的主循环唤醒） | 同上 |
| `hw/sd/sd.c` | eMMC/SD 64 KiB 读前缓冲（任何写入即失效），避免每 512 字节块一次 `blk_pread()` | 同上 |
| `meson.build` | 关闭 `-fzero-call-used-regs=used-gpr`（每个 helper 返回都要清最多 18 个寄存器） | 同上 |
| `hw/misc/cxd90045_cam.c` | live view 平面按 (lb, lines, 源) 缓存一次逐像素采样：原来每帧 1024×570 ≈ 58 万次采样 + 570 次 `address_space_write`，现在只剩 570 次写，**写入 guest 的字节完全相同** | 本地 |

上游出处：<https://github.com/AlphaPrism-dev/emulators/pull/15>
（`emulators/qemu-a6700/patches/qemu-11.1.4/0030-a6700-patch-host_speed.patch`，a6700 团队 2026-12-24 的 host-speed 工作）。

## 重新应用

`setup-qemu.sh` 只会把 `qemu-overlay/` 拷进 `qemu/`，**不会**带上这些改动。
重建前请按相对路径覆盖到 QEMU 源码根：

```bash
cp -r host-speed/* <qemu 源码根>/
ninja -C <build 目录> qemu-system-arm
```

（`hw/misc/cxd90045_cam.c` 同时已同步到 `qemu-overlay/hw/misc/cxd90045_cam.c`，
`setup-qemu.sh` 会自动带上它；其余五个文件是上游 QEMU 自身的文件，需要手动覆盖。）

## rr_parallel_time 移植评估

上游 `0021` 在 QEMU 10.1.0 上不能直接应用；本次没有修改或归档相关 QEMU 源文件，也没有开启该功能。依赖、验证缺口和后续步骤见 [rr_parallel_time_结论.md](rr_parallel_time_结论.md)。
