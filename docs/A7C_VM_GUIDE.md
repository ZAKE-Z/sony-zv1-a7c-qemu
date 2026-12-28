# A7C（ILCE-7C）QEMU 虚拟机指南

> 路线：基于社区全功能仿真器 `qemu-a7c`（QEMU v10.1.0）+ 本仓库 `qemu-overlay/` 修复（含 `A7cDfe` E:62 修复）+ 宿主侧性能优化。已实现**拍摄画面 / 播放 / MENU 菜单可导航，且 300s+ 稳定无 E:62 报错**。

## 1. 相对上游的关键修复与增强

完整源码位于 [a7c/board/qemu-overlay/](../a7c/board/qemu-overlay/) 与 [a7c/board/qemu-v10.1.0-sony-a7c.patch](../a7c/board/qemu-v10.1.0-sony-a7c.patch)：

1. **E:62（「相机错误」）修复（2026-12-25）**：
   - 在 `qemu-overlay/hw/arm/sony_a7c.c` 中补齐 `A7cDfe`（P2S unit 1 共享的 DFE 中断控制器，路由 GIC 136 / bit 18），并在 `qemu-overlay/hw/display/cxd90014_vph.c` 中支持可配置 `v_us`。
   - 修复后在 A7C 虚拟机中实测 300s+ 零 E:62 报错。
2. **PL011 `cts-asserted`**：配合 `ttyBT` 的 `CRTSCTS` 流控，让 HCI TX 队列正常排空。
3. **`A7C_CAKEY_POKE` 门控**：仅在显式设为 `1` 时启用，默认更贴近真机行为。
4. **宿主侧性能补丁（[a7c/board/host-speed/](../a7c/board/host-speed/)）**：
   - `TB_JMP_CACHE_BITS` 12 → 14、`tcg_tb_lookup()` 缓存、`-icount` 下跳过空 AioContext 唤醒、eMMC 64 KiB 读前缓冲、关闭 `-fzero-call-used-regs=used-gpr`。
   - `cxd90045_cam.c` live view 平面采样缓存：开机到拍摄画面从 63.9s 降至 **52.2s**。
   - 关于 `rr_parallel_time` 的评估见 [rr_parallel_time_结论.md](../a7c/board/host-speed/rr_parallel_time_结论.md)。

## 2. 构建步骤

1. 准备 QEMU v10.1.0 源码树并应用 `a7c/board/qemu-v10.1.0-sony-a7c.patch`。
2. 覆盖 `a7c/board/qemu-overlay/` 中的全部文件（已包含最新的 E:62 修复版 `sony_a7c.c` 与 `cxd90014_vph.c`）。
   **编译依赖**：从仓库根将双机共享的 LAB1 头文件一同放入新源码树，运行时未启用 LAB1 也需要这些头文件。`QEMU_SRC` 指向已应用补丁的独立构建副本。
   ```bash
   cp zv1/board/{zv1_lab,zv1_lab_mmio,zv1_radio,zv1_optics}.h "$QEMU_SRC/hw/arm/"
   ```
3. 覆盖 `a7c/board/host-speed/` 中的全部 QEMU 宿主加速文件（`accel/`、`tcg/`、`util/`、`hw/sd/`、`meson.build`）。
4. 确保 `configs/devices/arm-softmmu/default.mak` 启用 `CONFIG_SONY_A7C=y`，`hw/arm/Kconfig` 的 `SONY_A7C` 选中 `SD`/`SDHCI`/`SPLIT_IRQ`，`hw/{display,misc,usb}/meson.build` 包含对应 `.c` 文件。
5. 编译：
   ```bash
   ninja -C <qemu-build> -j$(nproc) qemu-system-arm qemu-img
   ```

## 3. 提取输入并运行

```bash
# 从本人合法提取的 A7C 全片 eMMC 转储中生成 fw/ 与 img/a7c_emmc.img
python3 a7c/scripts/a7c_extract.py <转储目录>

# 以完整外设模式启动（建议搭配 A7C_DRIVE_OPTS=snapshot=on 或独立 qcow2 覆盖层）
A7C_FULL=1 A7C_APPEND="loglevel=4" A7C_DRIVE_OPTS=cache=unsafe bash a7c/scripts/run.sh
```

常用环境变量：
- `A7C_FULL=1`：开启 `-icount shift=2`、`evsel=on`、电源微控 slot C、读卡器、USB、`A7C_SCREEN=vph`、live view、lens reply。
- `A7C_FRESH=1`：丢弃旧覆盖层重新启动（默认复用 `emmc.qcow2`）。
- `A7C_KEEP_OVERLAY=1`：保留覆盖层使设置跨重启留存。
- `A7C_HOSTWIN=<file>`：映射 16 MiB 宿主机共享内存窗到客户机 `PA 0x50000000`。
- `A7C_GDB=1`：开启 GDB stub。
- `A7C_VPH_DEBUG=1`：开启 VPH 显示调试输出。
- `A7C_LAB=1`：开启隔离开发外设，启动器加入 `-nic none`。配合 `A7C_LIVEVIEW_SOURCE=lab` 可将 LAB1 输出送到取景画面，参见 [A7C LAB1 验证](A7C_LAB.md)。

其他实用脚本（位于 [a7c/scripts/](../a7c/scripts/)）：`a7c_menu_run.py`、`a7c_rsp.py`（轻量级 Python RSP 调试客户端）、`panel_ctl.py`、`e62catch.py`、`wbi.py`、`bench/`。
触控回放与离线缩放测试工具见仓库根目录 `tools/vm_touch.py`、`tools/vm_photo.py`，用法见 [TESTING_NEW_FEATURES.md](TESTING_NEW_FEATURES.md#touch)。

[固定 ISP 前级输入与 SD 卡运行方法](ISP_AND_SD.md)
