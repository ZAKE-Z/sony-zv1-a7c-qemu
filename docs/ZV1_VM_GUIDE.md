# ZV-1（DSC-ZV-1）QEMU 虚拟机指南

> 目标：在 QEMU 11.1.2 里启动原厂 ZV-1 FW 2.01 固件到**原厂菜单可交互**。

## 1. 核心架构

板级源码位于 [zv1/board/](../zv1/board/)（基于 `zve10-qemu` 的 QEMU 11.1.2 源码树）：
- 机器模型：`sony_zv1.c`（`-M sony-zv1`），注册片段见 `hw_arm_Kconfig.txt`、`hw_arm_meson.build.txt`、`arm-softmmu_default.mak.txt`。
- 启动契约（对齐真机 `kemco.txt`）：
  - `bootstub @ 0x0`、`ATAGS @ 0x10000`、`kemco` 参数串 `@ 0x103000`、`pgd @ 0x104000`、`kernel @ 0x108000`、`initrd @ 0x700000`、`r1 = machine id 0xDA9`
  - 内存：`DDR0 1GiB @ 0x0` + `DDR1 224MiB @ 0x80000000`
- 关键外设：A9MPCore GIC + L2x0、PL011（`tx-level-irq`）、9×`sony-hwtimer`、SDHCI + eMMC（补充 `DUAL_VOLTAGE_CARD` OCR）、XDMAC、DMP SMAPH GPU（`dmp_smaph.c` / `dmp_shader.c`）、VPH 显示（`cxd90014_vph.c` / `sony_fbview.c`）、LDEC LZ77 解码。
- 机器属性：`kemco=`、`backup=`（预加载 `Backup.bin` 到 `0x02E80000`）、`avcam=`（预加载 `av-cam.bin` 到 `0x035C6000`）、`clock-flag=`。

## 2. 构建步骤

将 `zv1/board/` 下的文件按对应路径放入 QEMU 11.1.2（`zve10-qemu`）源码树，并覆盖 `zv1/board/host-speed/` 中的宿主侧加速文件：

```bash
cp -r zv1/board/host-speed/* <qemu-src>/
# 将 sony_zv1.c、camera_isp.h、zv1_lab*.h、zv1_radio.h 和 zv1_optics.h 一起放进 hw/arm/
# 将 cxd90014_vph.c、dmp_smaph.{c,h}、dmp_shader.{c,h}、sony_fbview.c、sony_hwtimer.c 放入对应 hw/ 子目录
# 按 hw_arm_Kconfig.txt / hw_arm_meson.build.txt / arm-softmmu_default.mak.txt 注册 sony-zv1
ninja -C <qemu-src>/build-zve10 -j$(nproc) qemu-system-arm
```

宿主侧加速补丁说明见 [zv1/board/host-speed/README.md](../zv1/board/host-speed/README.md)（参考上游 `AlphaPrism-dev/emulators` PR #15）。

## 3. 运行与回归脚本

脚本位于 [zv1/scripts/](../zv1/scripts/)：
- `zv1_init.py <run_id> [keys...]`：创建独立 `init-<run_id>.qcow2` 覆盖层，启动到原厂菜单并注入按键、截屏。
- `zv1_clock2.c` / `build-clock.sh`：机内时间助手与 UIPC 按键注入器。
- `check_menu.py` / `frame_check.py` / `menu_pixels.py`：菜单像素与回归检查脚本。
- `zv1_attach.py`：附着运行中的隔离 VM 实例。
- `zv1_ui.py` / `zv1_keyd.py`（支持 `fn` 键 `0x7095`）/ `zv1_web_refresher.py` / `zv1_view_loop.sh`：实时画面刷新与按键守护脚本（使用前请按本机路径修改环境变量或默认路径）。
- `tools/vm_touch.py` / `tools/vm_photo.py`：单指/双指触控轨迹回放（经客户机 `I-TpMain` 队列 `/usr/bin/sndcmd.elf`）与离线缩放平移测试工具，用法见 [TESTING_NEW_FEATURES.md](TESTING_NEW_FEATURES.md#touch)。

启动前请通过环境变量（如 `ZV1_BOOTDIR`、`ZV1_BASE`、`ZV1_DRIVE_OPTS`、`ZV1_DEBUG`、`ZV1_GDB`、`QEMU_IMG`）指向你自行从机身/官方包准备的输入目录。

[固定 ISP 前级输入与 SD 卡运行方法](ISP_AND_SD.md)

[ZV-1 隔离无线、合成对焦与防抖：启动、客体命令、回读和验收](ZV1_LAB.md)
