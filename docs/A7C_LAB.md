# A7C LAB1：隔离无线、对焦、防抖与取景

`A7C_LAB=1` 在 A7C QEMU 上启用与 ZV-1 兼容的 LAB1 客体接口。`A7C_LIVEVIEW_SOURCE=lab` 另将最新一帧送入 A7C 取景管线。默认关闭这两个选项。无线模型只认识固定的虚拟热点、遥控器和配对设备 ID，不接入真实网络、蓝牙适配器或账号。

## 从测试包复验

使用 Linux x86-64、Python 3.10+、NumPy、Pillow。预编译 QEMU 10.1.0 依赖 glib、pixman、libfdt 等宿主库，使用原有运行环境；可通过 `ldd bin/a7c-arm` 核对。固件与机身转储由用户本地提供。**ARM 助手只供本项目虚拟机使用**，它会通过客体 `/dev/mem` 读取实验外设。

从解压目录运行。`A7C_HOME` 指向个人已有的 A7C 环境，内含 `fw/` 和 `img/`。`fw/` 需要 `VMLINUX.BIN`、`INITRD.IMG`、`proc_cmdline`，本轮还使用了 `submicro_frames.bin`。`img/` 需要 `a7c_emmc.img`。如果使用本项目的离线 sysroot，可先 `export LD_LIBRARY_PATH="$SYS/usr/lib/x86_64-linux-gnu"`。

```bash
set -eu
export A7C_QEMU="$PWD/bin/a7c-arm" A7C_QEMU_IMG="$PWD/bin/qemu-img"
export A7C_FW_DIR="$A7C_HOME/fw" A7C_IMG_DIR="$A7C_HOME/img"
chmod +x bin/a7c-arm bin/qemu-img
sha256sum -c SHA256SUMS
python3 -B tools/isp/isp.py verify chart
python3 -B tools/lab/run_a7c.py --run 7521
```

每轮用未占用的数字编号。示例会新建 `a7c-lab-7521/`，使用四核、`-icount shift=2`、`A7C_FULL=1`、`-nic none`、独立 eMMC qcow2 和 Unix 套接字，不挂 SD。测试脚本会退出本轮进程，成功输出 `A7C LAB1 PASS: guest, VPH, replay, qcow2`。查看 `guest-checks.json`、`panel/panel.json`、`replay/frames.csv`、`replay/verified.json` 和 `qcow2.json`。运行目录保留本机日志与覆盖层，请勿公开。

从源码构建时按 [A7C 构建步骤](A7C_VM_GUIDE.md) 放置双机共享头文件。将两个 QEMU 变量换成本地编译结果，设置 `CC` 为 ARM Linux GCC。仅当相关路径不存在时运行 `sh tools/lab/build.sh labctl`、`python3 -B tools/isp/isp.py generate chart`，在 `run_a7c.py` 命令末尾加 `--helper ./labctl`。

没有机身文件也可以运行无磁盘板级测试及离线 C/NumPy 回放。`ZV1_QEMU` 有设置时还会测试 ZV-1。

```bash
python3 -B tools/lab/test_mmio.py -v
python3 -B tools/lab_replay.py chart check-host --stab all
cmp check-host/frames.csv results/replay/frames.csv
```

## 保留一台交互测试机

使用上面的环境变量，在短路径中新建**独占**目录。不得指向其他会话的实例。不要追加网卡、网络后端或设备透传参数。

```bash
N=7522
DIR="$PWD/a7c-lab-$N"
mkdir -m 700 "$DIR"
export A7C_OUT="$DIR" TMPDIR="$DIR" A7C_LAB=1 A7C_LIVEVIEW_SOURCE=lab
export CAMERA_ISP_INPUT="$PWD/chart/input.bin" A7C_SD_IMAGE=none
export A7C_FULL=1 A7C_DISPLAY=none A7C_SCREEN=vph A7C_SERIAL=chardev:con
export A7C_APPEND=loglevel=4 A7C_SMP=4 A7C_ICOUNT=2
bash a7c/scripts/run.sh \
  -chardev "socket,id=con,path=$DIR/console.sock,server=on,wait=off,logfile=$DIR/console.log" \
  -qmp "unix:$DIR/qmp.sock,server=on,wait=off" -daemonize -pidfile "$DIR/pid"
```

等串口日志出现 `/ # `，再上传助手。所有操作串行执行。`lab` 取景源在首次 `step` 之前为黑色，保留原厂图标。每次 `step` 更新一帧；`load`、`isp` 和设置焦位本身不刷新画面。

```bash
lab() { python3 -B tools/vm_lab.py --model a7c --dir "$DIR" --run "$N" "$@"; }
lab install bin/labctl
lab wifi on
lab wifi scan
lab wifi connect 2
lab bt on
lab bt pair 1
lab bt connect 1
lab bt press
lab isp
lab af c
lab point 105 38
lab target 200
lab lens 0
lab stab standard
lab step 0 0
lab step 6 -5
lab status
lab dump "$DIR/frame.y8"
python3 -B tools/lab/check_a7c_panel.py --dir "$DIR" --run "$N" --wake --out "$DIR/panel"
python3 -B tools/lab_replay.py chart "$DIR/replay" --model a7c --dir "$DIR" --run "$N" --stab all
```

屏幕检查要求 P 模式拍摄界面，先退出 MENU/Fn。`--wake` 仅在面板两层均关闭时模拟 H 半按并释放。脚本会重置 LAB1 光学状态；屏幕上看到的焦框由原厂程序绘制，其位置不会跟随 `lab point`。测试结束后仅退出本轮实例：

```bash
PYTHONPATH=tools python3 -B - "$DIR" "$N" <<'PY'
import sys
from vm_lab import lab_camera, Lab
with lab_camera(sys.argv[1], "a7c", sys.argv[2]) as cam:
    Lab(cam)
    cam.execute("quit")
PY
```

## 如何解读结果

- PA `0x53000000` 为 `a7c.lab`，输入与输出各为 160×120 Y8。读写命令、模式、寄存器与错误码见 [LAB1 客体命令](ZV1_LAB.md#2-客体命令)。控制端检查 QMP 的设备映射与空网络列表。无线连接、遥控计数和镜头位置是实验状态，原厂菜单服务尚未自动调用这些模型。
- `step` 成功或全复位时发布帧并使 AIF 采样缓存失效。AIF ch3 写入亮度平面，VPH ch51 合成 640×480 原厂画面。固件切换到精简显示时，允许 ch3 在 `0xfe060000` 和 `0xfe16a400` 写 1024×684、行间隔 128 字节的 Y8。其他片上地址或尺寸继续拒绝。
- `check_a7c_panel.py` 依据实际平面高度（570 或 684）分别计算 AIF 和 VPH 两次最近邻取样，与 QMP 的 RGB 抓屏比较。预先排除顶部 80 行及中央 `[265,375)×[170,275)` 对焦框区域，每帧核对 244,450 个像素。其他模式、不同语言或更多叠图可能需要单独测试。
- [三档回放](ZV1_LAB_REPLAY.md) 按 8 帧 × 3 档核对全部 460,800 个 Y8 像素和逐帧状态。输入为 CAMISP01 固定色卡。取景仅显示亮度；滤镜校色继续用[原始线性 RGB16](ISP_AND_SD.md)，不能从灰度抓屏测色。
- SD 开发卡另用 `CAMERA_SD_MODE=dev` 和 `A7C_SD_IMAGE` 指定独立镜像，详见 [SDHC 说明](ISP_AND_SD.md)。本轮 7421 成功校验 JPEG，写入 Y8 并重新挂载读回。原厂读卡路径仍未验证通过，现有资料没有开机状态的 `submicro_frames_live.bin`。

## 本轮实测

7421 同时启用开发 SD、CAMISP01 和 LAB1。固件切换到片上缓冲、息屏后半按唤醒，两种状态都通过五帧取景检查。打开“设置 1”后，方向键让高亮行从 1 到 2 再到 1。未加载触控插件时，向输入队列投递 `(235,32)`、`(220,200)`，两次抓屏均与原菜单相同。返回拍摄界面后画面与进菜单前一致。

7424 使用自动脚本从新覆盖层冷启动，1024×570 平面五帧共 1,222,250 个未遮挡像素通过。两轮各 71 条命令含 12 次预期拒绝或报错，8 次完整帧回读通过；三档各 8 帧的状态 CSV 和 Y8 内容与 ZV-1 7400、宿主 C 模型完全相同。启动串口仍记录 `CRCDC timeout`，两轮均进入取景界面。测试机已关闭，覆盖层检查通过，基底校验保持一致。

自动脚本使用本版 QEMU 的首次 `[AIF-LV] ch+0x380` 写入日志及客体提示符判断可连接时间。若使用自行修改的构建，请保留这条日志。启动期间提前连接串口却不读取，可能让 QMP 一同阻塞。
