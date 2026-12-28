# ZV-1 / A7C LAB1：用同一场景复跑对焦和防抖

`tools/lab_replay.py` 用同一份输入、目标焦位和逐帧位移，分别跑关闭、标准、增强三档防抖。默认用宿主机 C 编译器直接运行 QEMU 的 `zv1_optics.h`；指定 `--dir` 和 `--run` 后，通过独占的本地串口和 QMP 使用客体 `labctl`。两条路径都用独立的 NumPy 实现核对 16 个状态值和每一帧的全部像素。

客体默认机型为 ZV-1。A7C 使用 `--model a7c --dir "$DIR" --run "$N"`，目录名须以 `-$N` 结尾。参见 [A7C 独立启动与屏幕校验](A7C_LAB.md)。

这套试验只验证 LAB1 的软件模型。相机原厂应用不会自动把 Fn 选项、蓝牙配对或对焦动作转发给它。目标焦位是输入数据，模型不从图像估算距离，也不检测人眼或动物眼。位移是整数像素，没有陀螺仪时间标定。色彩测量继续使用 [CAMISP01 线性 RGB16](ISP_AND_SD.md)，不要使用缩小后的灰度帧。

## 1. 无需相机固件的离线复跑

从源码或回放包根目录运行。需要 Python 3.10+、NumPy、Pillow、C11 编译器 `cc`。脚本只在新建的输出目录中编译临时程序。每次重新指定一个未使用的输出目录。

```sh
python3 -B tools/isp/isp.py generate chart
python3 -B tools/lab_replay.py chart check-chart
python3 -B -m unittest discover -s tools/lab -p test_replay.py -v
```

默认用 AF-C、焦点 `(105,38)`、初始镜头位置 0，每档都从相同状态执行 8 帧。预期 `frames=24`、`pixels=460800`、`mismatches=0`。合成色卡的 `input.y8` SHA-256 为 `33eada6b0a276e6a4afa755b2822743bbcce23ad9ba35830d47ad52b2bfc70c6`。

输入为已校验的 CAMISP01 目录时，对线性 RGB16 的每个 4×4 块计算
`(sum(54*R + 183*G + 19*B) + 2048*257) // (4096*257)`。也可直接提供单帧 160×120、按行排列、无头无填充的 19,200 字节 Y8 文件。每一帧都重新采样同一输入，不会把上帧的模糊或位移累加进下一帧。

自定义 CSV 为 UTF-8，首行固定 `dx,dy,target`，每行一帧。`dx`、`dy` 均为 −32 至 32，正数向右、向下；`target` 和 `--lens` 的范围均为 0 至 1000。`--point X Y` 使用缩小后画面的像素坐标，原点在左上角。`--af` 可选 `s`、`c`、`mf`；`--stab` 可选 `off`、`standard`、`active`、`all`。

```sh
printf 'dx,dy,target\n0,0,0\n6,-5,0\n-10,9,0\n' > motion.csv
python3 -B tools/lab_replay.py check-chart/input.y8 check-motion \
  --sequence motion.csv --af mf --lens 0 --point 80 60
```

这里固定焦位以单独观察位移。输入 `(6,-5)` 时，关闭、标准、增强分别得到 `(6,-5)`、`(3,-3)`、`(0,0)`。增强每轴最多补偿 8 像素，因此 `(-10,9)` 仍有 `(-2,1)` 的残余。

## 2. 在自己新建的隔离 ZV-1 上运行

按 [LAB1 启动指南](ZV1_LAB.md) 准备板级程序和本人的机身文件。`ZV1_QEMU` 指向 LAB1 版，`ZV1_BASE`、`ZV1_BOOTDIR`、`QEMU_IMG` 指向自己的基础镜像、内核目录和工具。新建专用 `$DIR`，里面放 `zv1_init.py`、`menu_pixels.py`、时钟助手和 `Backup.bin`、`av-cam.bin`、`kemco-capid.txt` 的副本；`$N` 为新编号。禁止指向运行中的预览或其他任务的目录。

```sh
export ZV1_LAB=1 ZV1_SD_IMAGE=none CAMERA_ISP_INPUT="$PWD/chart/input.bin"
ZV1_TMPDIR="$DIR" INIT_KEEP=1 python3 -B "$DIR/zv1_init.py" "$N" down up
```

新版启动器在 `ZV1_LAB=1` 时自动加入 `-nic none`；自行拼装参数也须加上。确认 `menu_ok True`，等启动器释放串口。用 ARM Linux 交叉编译器构建 `labctl`，或直接使用配套 ARM 助手。以下命令从源码根目录执行，`$HELPER` 为该助手的路径。

```sh
python3 -B tools/vm_lab.py --dir "$DIR" --run "$N" install "$HELPER"
python3 -B tools/lab_replay.py chart check-guest --dir "$DIR" --run "$N"
cmp check-chart/frames.csv check-guest/frames.csv
```

`cmp` 成功时无输出。使用 CAMISP01 目录时，助手执行 `isp` 从客体 ROM 取帧，宿主机独立计算并核对输入。使用 Y8 文件时，工具将其上传到客体内存文件系统，再完整读回。每档执行 `optics reset`，会替换试验焦位和帧缓冲，最后停在末帧；不会执行无线复位。工具核对命令计数和无线状态，禁止其他客户端同时操作串口。用完后关闭自己的 QEMU。

## 3. 状态和错误的判读

- `frames.csv` 每帧含模式、16 个 LAB1 状态值和像素 SHA-256。`focus` 为 0 待机、1 搜索、2 锁定、3 低反差、4 手动。`error` 是目标与镜头的绝对距离。AF-S 锁定后，即使目标移动也可以同时出现 `focus=2` 和 `error>0`。
- `contrast` 为投影回输入场景的 17×17 对焦窗平均邻差，`sharpness` 为输出同位置的平均邻差。`blur` 为方框滤波半径，`rx,ry` 是补偿后的位移。参考实现按积分图计算，板级实现按滑动列和计算。
- `input.y8` 和每个 `<档位>-NNNN.y8` 可直接进行二进制比较。只有所有帧和状态全部通过才写 `verified.json`。不匹配时退出非零，已写的帧留在当次目录便于定位；不要把部分 CSV 当作通过报告。
- 无线及控制命令联合测试使用 `python3 -B tools/lab/check_guest.py --dir "$DIR" --run "$N" --isp chart --out guest-checks.json "$HELPER"`。此脚本会复位两个 LAB1 模型，须在独占的测试实例执行。`status` 的 `rc` 保留最近一次设备命令结果；查看查询自身是否成功应使用进程退出码。
