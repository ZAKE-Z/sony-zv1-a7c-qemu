# Sony ZV-1 / A7C QEMU 虚拟机（仅源码与文档，不含官方固件）

本仓库提供 **Sony DSC-ZV-1**（`sony-zv1`，QEMU 11.1.2）与 **Sony ILCE-7C / A7C**（`sony-a7c`，QEMU 10.1.0，含 `A7cDfe` E:62 修复）两台相机全系统 QEMU 虚拟机的**板级源码、补丁、宿主侧性能补丁、运行/调试脚本**，以及完整的：

1. **官方固件获取、解包与只读真机转储方法**（不含任何固件本体）
2. **如何使用这两台虚拟机开发并测试相机新功能 / 插件 / 菜单移植**

> [!IMPORTANT]
> **法律与版权声明**
> 本仓库**不包含任何索尼官方固件、升级包、内核（`vmlinux.bin`）、`initrd`、eMMC 全片转储、`Backup.bin`、`av-cam.bin`、`submicro_frames.bin`、`kemco.txt` 或任何专有 `.so` / `.elf` / UI 资源文件**，也不包含原机备份的 SHA-256 哈希文件。
> 使用者必须从索尼官方渠道自行下载对应机型固件，或从本人合法拥有的相机上通过只读方式提取所需文件。

---

## 1. 两台虚拟机概览

| 维度 | ZV-1（`sony-zv1`） | A7C（`sony-a7c`） |
|---|---|---|
| QEMU 基线 | QEMU 11.1.2（基于 `zve10-qemu` 源码树新增 `hw/arm/sony_zv1.c`） | QEMU 10.1.0（基于 `qemu-a7c` 补丁与 `qemu-overlay/`） |
| 启动效果 | 原厂 Linux 3.0.27 → 驱动链 → **原厂菜单可交互**（4 轮冷启动像素级一致） | 原厂 Linux 3.0.27 → LIRO/av-cam → **拍摄画面 / 播放 / MENU 菜单可导航** |
| E:62 错误状态 | 无 E:62 报错 | 已补齐 `A7cDfe`（P2S unit 1 DFE 中断控制器），实测稳定无 E:62 |
| 宿主机性能补丁 | `zv1/board/host-speed/`（TB 跳转缓存、lookup 缓存、64 KiB 读前缓冲等） | `a7c/board/host-speed/`（含 `cxd90045_cam.c` live view 缓存与上游 PR #15 参考） |
| 按键注入方式 | 机内 `zclock` / `zv1_clock2` 注入 UIPC 按键（方向键 / OK / MENU / FN / 变焦等） | QMP `input-send-event`（方向 / OK / MENU / FN / 播放 / 模式转盘 / 拨轮 / 快门等） |
| 调试能力 | 串口 root shell、monitor 截屏、QMP、GDB stub（`ZV1_GDB=1`） | 串口 root shell、monitor 截屏、QMP、GDB stub / 轻量 RSP（`a7c_rsp.py`） |
| 已知未解限制 | ① 机身「初始化→确定」无反应；② 原厂 SD 可枚举，拍照落卡待测；③ 无物理触屏建模；④ `udate` 靠机内助手设时 | ① 机身「初始化→确定」无反应；② 开发卡可读写，原厂 SD 路径仍受限；③ 无物理触屏建模 |

### ISP 前级与 SD 卡

[双机输入基准和运行方法](docs/ISP_AND_SD.md)提供固定的 RGGB RAW12 和线性 RGB16、24 色块与 17³ 采样图、滤镜色差报告以及独立 SDHC 开发卡。开发卡通过机内 Linux 挂载，和原厂应用的卡检测分开验收。

[ZV-1 原厂 SD 验证](docs/ZV1_NATIVE_SD.md)已确认挂载、目录查询和照片扇区读回。测试卡仍会触发 `ViewAutoRepair`，尚未验证原厂播放或拍照写卡。

### 触控测试

[触控回放工具](tools/vm_touch.py) 可向两款虚拟机的固件输入队列发送单指和双指轨迹，并通过 QMP 在本地抓屏。菜单响应取决于客户机内运行的 UI 和插件。[测试步骤和限制](docs/TESTING_NEW_FEATURES.md#touch)

[ZV-1 G4 触摸追踪](docs/ZV1_NATIVE_TOUCH.md)记录了输入校准和控件派发过程。测试已观察到按钮收到按下和释放事件，尚未复现可见的页面切换。

### ZV-1 / A7C 隔离外设测试

[LAB1 客体接口](docs/ZV1_LAB.md)默认关闭。启用后可模拟固定的 Wi-Fi 热点、蓝牙配对和遥控事件，向 AF-S、AF-C、MF 及三档防抖模型注入灰度帧与抖动序列，读回状态和完整帧。实验接口与原厂菜单服务分开验证。

[A7C LAB1 冷启动与取景验证](docs/A7C_LAB.md)：在 `A7C_LAB=1` 下选择 `A7C_LIVEVIEW_SOURCE=lab`，可在原厂拍摄界面观察逐帧对焦和防抖结果。`tools/lab/run_a7c.py` 自动新建独立覆盖层、比较像素、退出测试机并检查磁盘。

### 无固件回归测试

从仓库根目录运行，需要 Python 3.10+、NumPy、Pillow 和 C11 编译器 `cc`。设置 `QEMU_IMG` 指向 `qemu-img`，并用 `ZV1_QEMU`、`A7C_QEMU` 指向已编译的两台 LAB1 模拟器，即可同时运行覆盖层和无盘板级测试。缺少对应程序时，这些用例会跳过。

```sh
for suite in tools tools/isp tools/sd tools/lab; do
    python3 -B -m unittest discover -s "$suite" -v || exit 1
done
```

另见[对焦和防抖逐帧回放](docs/ZV1_LAB_REPLAY.md)。文档中的预编译测试包、固件和测试截图均不随源码分发。

---

## 2. 仓库目录结构

```text
sony-zv1-a7c-qemu/
├── README.md
├── docs/
│   ├── UNPACKING_AND_DUMP_GUIDE.md   # 固件下载、fwtool 解包、真机只读转储与镜像提取方法
│   ├── TESTING_NEW_FEATURES.md       # 使用双机测试相机新功能 / 插件 / 菜单移植的完整实战指南
│   ├── ZV1_VM_GUIDE.md               # ZV-1 虚拟机架构、构建与运行说明
│   └── A7C_VM_GUIDE.md               # A7C 虚拟机架构、构建、E:62 修复与运行说明
├── tools/
│   ├── isp/                          # RAW12 / RGB16 场景生成与色差分析
│   ├── sd/                           # SDHC 测试卡、独立覆盖层和扇区校验
│   ├── lab/                          # LAB1 客体助手、无盘测试和 A7C 启动验证
│   ├── vm_touch.py、zv1_touch_trace.py # 触控回放与 ZV-1 G4 派发追踪
│   ├── make_vm_nand.py               # 从解包目录合成稀疏 vm_nand/（仅用于静态/缺省测试）
│   └── fwtool-a7iv_devices.yml       # fwtool 机型 ID 与解密参数参考表
├── zv1/
│   ├── board/                        # sony_zv1.c、DMP SMAPH GPU、VPH 显示、hwtimer、host-speed
│   └── scripts/                      # zv1_init.py、zv1_attach.py、zv1_clock2.c、check_menu.py 等
└── a7c/
    ├── board/
    │   ├── qemu-v10.1.0-sony-a7c.patch
    │   ├── qemu-overlay/             # 完整 overlay 源码（含最新 A7cDfe E:62 修复版 sony_a7c.c / cxd90014_vph.c）
    │   └── host-speed/               # 宿主机加速补丁与 rr_parallel_time 评估结论
    └── scripts/                      # a7c_extract.py、run.sh、a7c_menu_run.py、a7c_rsp.py、bench/ 等
```

---

## 3. 启动虚拟机需要自行补齐的文件

由于本仓库不包含任何官方固件或原机转储，在编译好 `qemu-system-arm` / `qemu-img` 之后，**你需要从自己合法拥有的相机或官方固件中补齐以下文件**才能启动虚拟机：

### 3.1 ZV-1（`sony-zv1`）必需文件

| 文件名 | 作用 | 获取来源 | 对应脚本参数 / 环境变量 |
|---|---|---|---|
| `vmlinux.bin` | 原厂 Linux 3.0.27 内核镜像 | 官方升级包 `nflasha3` 或真机转储 | `ZV1_BOOTDIR/vmlinux.bin`（`-kernel`） |
| `initrd.img` | 原厂初始内存盘 | 官方升级包 `nflasha3` 或真机转储 | `ZV1_BOOTDIR/initrd.img`（`-initrd`） |
| `emmc-4g-boot.img` | 带 8 MiB 前置零区的全片 eMMC 镜像 | 真机只读转储 `/dev/nflasha`（前置 8 MiB 全零生成） | `zv1_init.py` 工作目录下 `emmc-4g-boot.img`（作为 `qcow2` backing） |
| `kemco.txt`（或 `kemco-capid.txt`） | 内核启动命令行与内存布局参数 | 真机 `/setting/kemco.txt` | `-M sony-zv1,kemco=...` |
| `Backup.bin` | 机身校准与设置备份（加载至 `0x02E80000`） | 真机 `/setting/Backup.bin` | `-M sony-zv1,backup=...` |
| `av-cam.bin` | LIRO / RTOS 固件镜像（加载至 `0x035C6000`） | 真机 `/system/av-cam.bin` | `-M sony-zv1,avcam=...` |

> 可选参考：`zv1_init.py` 还会自动在临时目录挂载并使用由 `zv1/scripts/zv1_clock2.c` 交叉编译出的 `zclock` 按键/时钟助手。

### 3.2 A7C（`sony-a7c`）必需文件

先从本人 A7C 只读转储 `/dev/nflasha`（`a7c_nflasha_full.bin`），再运行 `python3 a7c/scripts/a7c_extract.py <转储目录>` 即可自动生成以下全部文件：

| 文件名 | 存放目录（默认） | 作用 | 对应脚本参数 / 环境变量 |
|---|---|---|---|
| `VMLINUX.BIN` | `fw/` | 原厂 Linux 3.0.27 内核镜像 | `A7C_FW_DIR/VMLINUX.BIN`（`-kernel`） |
| `INITRD.IMG` | `fw/` | 原厂初始内存盘 | `A7C_FW_DIR/INITRD.IMG`（`-initrd`） |
| `proc_cmdline` | `fw/` | 内核启动命令行（由 `kemco` 提取） | `A7C_FW_DIR/proc_cmdline`（`-append`） |
| `submicro_frames.bin` | `fw/` | 电源微控制器握手帧（可选 `submicro_frames_live.bin`） | `A7C_SUBMICRO_FILE` / `-M sony-a7c,submicro=...` |
| `a7c_emmc.img` | `img/` | 全片 eMMC 镜像（`sony_a7c.c` 会自动从中读取 `Backup.bin` 与 `av-cam.bin`） | `A7C_IMG_DIR/a7c_emmc.img`（作为 `qcow2` backing） |

> 说明：A7C 若要做 `.so` 符号解析、Hook 地址定位或 GDB 断点调试，建议直接从上述 `img/a7c_emmc.img` 的 `nflasha15` 分区（偏移 `0x2e000000`）用 `debugfs` 提取真实 `/usr/lib/*.so`，避免与官方升级包 `*_unpacked` 目录的版本产生偏移偏差。

---

## 4. 快速导航

1. **还没有固件输入？** 先读 [固件解包与只读转储指南](docs/UNPACKING_AND_DUMP_GUIDE.md)。
2. **准备编译并跑起虚拟机？**
   - ZV-1：[ZV-1 虚拟机指南](docs/ZV1_VM_GUIDE.md)
   - A7C：[A7C 虚拟机指南](docs/A7C_VM_GUIDE.md)
3. **想在虚拟机里开发、注入、调试相机新功能？** 直接读 [使用虚拟机测试相机新功能指南](docs/TESTING_NEW_FEATURES.md)。

---

## 5. 安全与使用原则

- **始终在独立 `qcow2` 覆盖层（或 `snapshot=on`）中测试**，绝不直接写入原始 eMMC 转储。
- **每次测试使用独立 run 编号 / 输出目录**（如 ZV-1 使用 `301`/`302`，A7C 使用 `out/test1`），避免 socket 和 overlay 冲突。
- **A7C 符号解析务必以真机 eMMC 中实际提取的 `/usr/lib/*.so` 为准**，不要直接套用官方升级包 `*_unpacked` 目录（版本可能不一致，偏移会错位）。

---

## 6. 致谢与许可说明

- 本仓库中的 QEMU 板级代码与补丁修改遵循上游 QEMU / 社区项目的 **GPL-2.0** 协议；辅助脚本见各文件说明。
- 关键上游项目与研究来源：
  - [QEMU](https://www.qemu.org/)（v10.1.0 / v11.1.2）
  - [ma1co/fwtool.py](https://github.com/ma1co/fwtool.py)（固件解包工具）
  - [ma1co/Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE)（服务模式只读通道）
  - `AlphaPrism-dev/emulators`（PR #15 `host_speed` 宿主机性能补丁思路与参考）
  - `zve10-qemu` 与 `qemu-a7c` 社区仿真器基础工作

---

## 7. 关联项目

- 如果你对 **ZV-1 实机冷启动拉起 ZV-1M2 (Gen5 ASTRA) 新菜单** 的探索过程感兴趣（实验性 PoC，停止维护），请见单独仓库：`ZAKE-Z/sony-zv1-astra-menu-poc`。
