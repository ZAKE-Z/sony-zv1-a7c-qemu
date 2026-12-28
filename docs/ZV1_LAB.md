# ZV-1 QEMU：隔离无线、对焦与防抖

LAB1 是 ZV-1 开发虚拟机的可选外设。用它测试菜单发出的请求、错误处理和渲染结果。无线部分只接受数字 ID，无宿主网络后端、真实热点、密码、蓝牙适配器或设备透传。光学部分每收到一次 `step` 就处理一帧。机身原厂服务和移植菜单尚未自动调用这个接口。

## 1. 准备独占实例

仅用于本项目的 QEMU，**不要在实体相机运行 `labctl`**。它通过客体 `/dev/mem` 访问开发板专用地址。使用 Linux x86-64 宿主、Python 3.10+、NumPy、Pillow 和一套能启动原厂菜单的 ZV-1 环境。每轮使用全新的短路径和编号，eMMC 仅作只读基底，复制备份到本轮目录。其他客户端占用串口或 QMP 时，勿启动第二个连接。

源码构建见 [ZV-1 指南](ZV1_VM_GUIDE.md)。在自己的 QEMU 11.1.2 源码副本中，将 `zv1/board/` 下的 `sony_zv1.c`、`camera_isp.h`、`zv1_lab.h`、`zv1_lab_mmio.h`、`zv1_radio.h`、`zv1_optics.h` 一起放到 `hw/arm/`。设 `ZV1_QEMU` 指向重编译的宿主程序。`CC` 使用 ARM Linux GCC；在仓库根执行 `sh tools/lab/build.sh labctl`。测试包已附 `bin/zv1-arm` 和 `bin/labctl`；预编译宿主程序依赖本项目的 Linux sysroot。

下例从测试包根目录运行，`ZV1_SYSROOT` 和 `QEMU_IMG` 使用既有构建环境，`ZV1_BOOTDIR` 含 `vmlinux.bin` 和 `initrd.img`。`ZV1_ASSETS` 指向自己的 ZV-1 启动资料目录，含原始系统盘、备份、启动参数、AV 固件与 `zv1_clock`。如使用源码构建，换成对应程序和自建的 chart 路径。

```bash
set -eu
export ZV1_QEMU="$PWD/bin/zv1-arm" ZV1_LAB=1
export ZV1_BASE="$ZV1_ASSETS/emmc-4g-boot.img"
export CAMERA_ISP_INPUT="$PWD/chart/input.bin" ZV1_SD_IMAGE=none
export LD_LIBRARY_PATH="$ZV1_SYSROOT/usr/lib/x86_64-linux-gnu"
N=7501  # 换成尚未使用的编号
DIR="$PWD/zv1-$N"
mkdir "$DIR"
cp zv1/scripts/zv1_init.py zv1/scripts/menu_pixels.py "$DIR/"
cp "$ZV1_ASSETS"/{Backup.bin,kemco-capid.txt,av-cam.bin,zv1_clock} "$DIR/"
ZV1_TMPDIR="$DIR" INIT_KEEP=1 python3 -B "$DIR/zv1_init.py" "$N" down up >"$DIR/boot.log" 2>&1
grep 'menu_ok True' "$DIR/boot.log"
lab() { python3 -B tools/vm_lab.py --dir "$DIR" --run "$N" "$@"; }
lab install bin/labctl
lab status
```

`ZV1_LAB=1` 时上述 `zv1_init.py` 会传 `-nic none`。自行启动 QEMU 时须显式传 `-nic none`，不要添加其他网络参数。`vm_lab.py` 在上传前检查 `info mtree` 有 `zv1.lab` 且 `info network` 为空。省略 `ZV1_LAB` 或设为 `0` 不映射设备。可省略 `CAMERA_ISP_INPUT`，此时用 `chart`、`flat` 或 `load` 注入；不要调用 `isp`。

ASTRA 的 `Zv1Session` 自管串口，启动新实例前显式设置模块 `zv1_run.QEMU_BIN`、环境变量 `ZV1_LAB=1` 和构造参数 `extra_args=["-nic", "none"]`。待 `/mnt` 为 ramfs 后，通过已有会话的 `s.upload(helper_path, "/mnt/labctl")` 和 `s.run("/mnt/labctl status")` 读写。`s.run` 的布尔值表示等到了命令结束标记；还要检查 `rc`、状态和实际输出。无需向现有实例附加 `vm_lab.py`。

## 2. 客体命令

下面是客体 shell 命令。宿主使用上一节的 `lab` 函数时，把 `/mnt/labctl` 换成 `lab`。命令只接受固定动词、模式和十进制整数。每次发命令后返回一行 `LAB1` 和 `key=value` 状态；`status` 只读。扫描成功还会列出名称与 ID。

```sh
/mnt/labctl reset
/mnt/labctl wifi on
/mnt/labctl wifi scan
/mnt/labctl wifi connect 1
/mnt/labctl wifi connect 3  # 预期退出 4，ap=1 保持不变
/mnt/labctl wifi disconnect
/mnt/labctl wifi off
/mnt/labctl bt on
/mnt/labctl bt scan
/mnt/labctl bt pair 1
/mnt/labctl bt connect 1
/mnt/labctl bt press
/mnt/labctl status
/mnt/labctl bt disconnect
/mnt/labctl bt unpair 1
/mnt/labctl bt off
```

| ID | Wi-Fi | 蓝牙 |
|---|---|---|
| 1 | Lab-A | Lab-Remote，可按模拟快门 |
| 2 | Lab-B | Lab-Phone，可配对，不能按快门 |
| 3 | Lab-Guest，拒绝连接 | Lab-Pad，拒绝配对与连接 |

`wifi`、`bt` 为电源；`aps`、`peers` 为扫描位图；`paired` 为配对位图。ID 从 1 开始，位图对应 `1 << (ID-1)`，三个可见对象合计 7。`ap`、`peer` 为已连接 ID，0 表示断开。蓝牙须先配对；重新开关蓝牙保留配对。`presses` 为当前遥控连接的模拟按键计数，不触发原厂快门。`airplane on` 断开并阻止打开两种无线设备，`airplane off` 后需手动打开。`radio reset` 清除无线状态和配对，保留飞行模式及光学状态。

```sh
/mnt/labctl chart
/mnt/labctl af s
/mnt/labctl point 80 60
/mnt/labctl target 240
/mnt/labctl lens 0
/mnt/labctl trigger
/mnt/labctl step 0 0
/mnt/labctl step 0 0
/mnt/labctl step 0 0
/mnt/labctl stab active
/mnt/labctl step 6 -5
/mnt/labctl dump >/mnt/out.y8
```

- `chart` 生成带边缘的灰度图；`flat` 生成全 128 的低对比度图。`load </mnt/in.y8` 接受恰好 19,200 字节的 160×120 单通道 8 位灰度，无文件头、无填充；长度不符时原输入保持不变。`input` 和 `dump` 分别向标准输出写入输入帧和最近一次渲染帧。宿主对应 `lab load in.y8`、`lab input copy.y8`、`lab dump out.y8`，下载路径必须不存在。
- `isp` 读取已映射的 CAMISP01 原始线性 RGB16，按每 4×4 块的 `sum(54R+183G+19B)` 加 `2048×257` 后整除 `4096×257` 得到 Y8。原 RGB16 保持只读。校色仍使用 [ISP 完整彩色输入](ISP_AND_SD.md)。
- `af s` 单次、`af c` 连续、`af mf` 手动，`af` 回读 0/1/2。`point X Y` 是 160×120 内的焦点坐标。`target` 与 `lens` 范围 0–1000，为合成场景的目标与镜头位置，无物理单位。`focus` 为 0 待机、1 搜索、2 锁定、3 低对比度、4 手动。AF-S 保持锁定或失败结果，换目标后用 `trigger` 重启；AF-C 逐帧更新。`error` 是目标与镜头的绝对距离。
- 17×17 窗口的邻像素平均绝对差决定是否移动镜头。`contrast` 小于 4 时失败，4–7 时每帧最多移动 50，达到 8 时最多移动 100。运动方向由已知目标给出；单景深，离焦时进行半径 `ceil(error/125)` 的均值模糊。`sharpness` 是渲染帧同一窗口的测量结果。没有主体或动物眼识别。
- `step DX DY` 注入一帧相对静止画面的位移，每轴为 −32 至 32 像素，正方向向右、向下。`stab off/standard/active` 对应 `stab` 0/1/2。标准补偿每轴一半（向零取整，最多 4 像素），增强最多补偿 8 像素；边缘复制，无陀螺仪、光学执行器、滚动快门或裁剪变焦。`dx,dy` 是输入，`rx,ry` 是残余位移。输入 `(6,-5)` 的残余依次为 `(6,-5)`、`(3,-3)`、`(0,0)`。
- `optics reset` 仅清光学状态，帧缓冲保持不变。`reset` 清两个模型与两块缓冲。实验状态只在当前进程内有效，未实现跨冷启动持久化或快照迁移。

## 3. 回读与自动验证

物理基址 `0x53000000`，小端 32 位对齐访问。`+0` 魔数 `0x3142414c`；写 `+4` 参数后写 `+8` 命令同步提交，读 `+12` 结果、`+16` 序号。`+0x100`、`+0x200` 各保留 32 个只读 word，索引和 op 见 [无线](../zv1/board/zv1_radio.h) 和 [光学](../zv1/board/zv1_optics.h) 头文件。`+0x1000` 输入可读写，`+0x6000` 输出只读。一次只允许一个控制端。

`rc` 为最后一条提交命令的结果：0 成功、1 参数或命令无效、2 设备关闭、3 无此 ID、4 被拒绝、5 当前状态不允许。`seq` 每次提交都递增，包括失败。读取状态、装载或导出帧不提交新命令，因此可能仍显示上次错误，查看本次进程退出码（宿主 `exit`）。助手自身参数、映射或 I/O 错误退出 64。

```bash
# 此项会清空 LAB1 状态，只用于本轮新建的实例。输出文件和回放目录必须不存在。
python3 -B tools/lab/check_guest.py --dir "$DIR" --run "$N" --isp chart \
    --out "$DIR/guest-checks.json" bin/labctl
python3 -B tools/lab_replay.py chart "$DIR/replay" --dir "$DIR" --run "$N" --stab all
# 不连接虚拟机，使用宿主 C 模型和独立 NumPy 参考计算
python3 -B tools/lab_replay.py chart "$DIR/host" --stab all
cmp "$DIR/host/frames.csv" "$DIR/replay/frames.csv"
# 测完仅关闭本次自己创建的虚拟机
PYTHONPATH=tools python3 -B - "$DIR" "$N" <<'PY'
import sys
from vm_lab import Camera, Lab
with Camera(sys.argv[1], "zv1", sys.argv[2]) as cam:
    Lab(cam)
    cam.execute("quit")
PY
```

没有加载 CAMISP01 时，去掉 `check_guest.py` 的 `--isp chart`，回放改用 19,200 字节的 Y8 文件。自定义运动序列通过 `--sequence 文件.csv` 传入，首行为 `dx,dy,target`。详见[序列回放说明](ZV1_LAB_REPLAY.md)。仅做板级测试时用 `python3 -B tools/lab/test_mmio.py -v`，需要设置 `ZV1_QEMU`，测试机不装磁盘或固件。

**本次 7400 记录**：`-nic none`，QMP `info network` 为空。原厂菜单高亮 1→2→1。71 条命令检查含 12 项预期失败，8 次帧回读符合预期；另用 19,199 和 19,201 字节输入验证错误保护。对三档防抖各回放 8 帧，24 帧共 460,800 像素与独立参考一致。回放期间虚拟 AP 和遥控连接保持。未加载触控插件时，向原厂菜单投递 `(235,32)`、`(220,200)` 后画面哈希未变，方向键有效。该轮未挂 SD 卡。测试机已退出，eMMC 与备份源文件校验一致。
