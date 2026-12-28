# ZV-1 与 A7C 的 ISP 前级基准和 SDHC 模拟

## 选择接入点

需要还原创意外观、曲线、色相或 3D LUT 时，两台机和各个滤镜都从同一份 `linear.rgb16` 读取。研究黑电平或去马赛克时，改用 `sensor.raw12`。每一轮保留输入包 SHA-256、接入点、滤镜版本、色彩空间和输出，禁止对其中一组单独缩放、自动曝光或应用白平衡。

这是理想化的、静态的可重复前端。生成器在宿主执行，客体启动时从只读区取帧。输入以线性 sRGB、D65 为基色和白点，曝光与 RGB 增益均为 1，关闭随机噪声、自动白平衡和自动曝光。没有模拟索尼传感器光谱响应、镜头、滚动快门、真实场景测光或 BIONZ 硬件。原厂 ISP 尚未自动消费这块内存。厂商菜单的滤镜效果也尚未从这里读出。

## 生成、复验和比较

从仓库或解压包根目录执行，依赖 Python 3、NumPy 和 Pillow。生成命令要求目标目录不存在。解压包已提供 `chart/` 和 `cube/`，可直接从 verify 开始。

```bash
python3 -B tools/isp/isp.py generate chart
python3 -B tools/isp/isp.py generate cube --cube
python3 -B tools/isp/isp.py verify chart
python3 -B tools/isp/isp.py verify cube
python3 -B -m unittest discover -s tools/isp -v
```

- `chart` 包含 24 个合成色块、16 级灰阶和四条线性渐变。色块中含肤色、RGB、CMY 和中性色，未使用实物色卡的测量值。色块内缩 8 像素，左上为原点，ROI 右边界和下边界不计入。
- `cube` 覆盖 17×17×17 个线性 RGB 目标，红通道变化最快。80 列，首格左上角在 (0, 22)，每格 8×7。剔除插值所用的一圈边缘，测量内部 6×5 的均值。输出 CSV 的 input 列取实际量化后的线性基准。滤镜有大半径局部对比度、锐化或内容自适应时，相邻色块会互相影响，须另用大色块和自然场景交叉核对。
- `generate my_scene --source scene.png` 支持 640×480 的 8 位不透明、无 ICC 的 RGB sRGB PNG，或同尺寸线性 RGB16LE 的 `.rgb16`。请先在外部完成正确的色彩空间转换和方向校正。自选场景只提供整帧统计。
- 输入包的 RAW12 为 RGGB，黑电平 64、白电平 4095，解包后 16 位小端右对齐。扣黑并按 4031 归一化到 0–65535，整数双线性去马赛克，边界按 Bayer 相位镜像。RGB16 是交错 RGB 小端，无行填充和伽马。PNG 预览施加标准 sRGB 编码，PGM 是 8 位亮度近似。屏幕叠图、JPEG 和灰度预览都不能替代原始校色输入。

第一次先用无滤镜直通，再给红通道加一个确定的负偏差。下列输出目录使用新名称。

```bash
python3 -B tools/isp/filter_example.py chart test_identity
python3 -B tools/isp/isp.py compare chart chart/linear.rgb16 test_identity/actual.rgb16
python3 -B tools/isp/filter_example.py cube test_red --red-gain 0.9
python3 -B tools/isp/isp.py compare cube cube/linear.rgb16 test_red/actual.rgb16 > red.json
python3 -B tools/isp/isp.py sample cube cube/linear.rgb16 test_red/actual.rgb16 > red.csv
```

直通输出预期 `changed_pixels=0`、`deltaE76_max=0`。偏色例子的 CSV 有 4,913 行数据和一行表头，input、target、actual 三组数值均是 0–1 的线性 RGB，x、y 是色块左上角。JSON 的 RGB 偏差使用 16 位码值，正值表示 actual 高于 target。全帧 ΔE76 先逐像素从线性 sRGB 转换到 CIELAB D65 后计算，立方体另报每格均值的色差。

仿制滤镜时把 compare 或 sample 的第二个路径换成参考滤镜输出，第三个路径换成仿制输出。两者必须来自同一个已校验的场景和接入点，几何位置保持一致。程序无法从裸像素反推输入来源。优先用同样编码的两份 RGB16。与无滤镜结果比较只能描述色彩变化，不能据此评估仿制准确度。

## 只读客体接口

按机型构建指南重新编译板级代码。`camera_isp.h` 与 `sony_zv1.c` 或 `sony_a7c.c` 同置于 `hw/arm/`。两个头文件内容应完全一致。不设置环境变量时不映射。更换场景需要新编号和新覆盖层冷启动。

```bash
export CAMERA_ISP_INPUT="$PWD/chart/input.bin"
# 可选，仅 A7C 的原厂亮度预览
export A7C_LIVEVIEW_SOURCE="pgm:$PWD/chart/preview.pgm"
```

CAMISP01 固定 2,461,696 字节。PA `0x52000000` 起始的 4,096 字节头部为八字节 ASCII 魔数 CAMISP01、十个小端 uint32（版本、宽、高、黑、白、RAW 偏移和长度、RGB 偏移和长度、总长度）、32 字节载荷 SHA-256，剩余填零。RAW 起点 `0x52001000`，行距 1,280 字节。RGB 起点 `0x52097000`，行距 3,840 字节。QEMU 会拒绝错误长度、布局、保留字段或载荷摘要。先执行 verify 可额外核对传感器数据与 RGB 的一致性及内置场景的身份。

## 实验 SD 卡

```bash
python3 -B tools/sd/make_sdcard.py card.img
export ZV1_SD_IMAGE="$PWD/card.img" A7C_SD_IMAGE="$PWD/card.img"
export CAMERA_SD_MODE=dev
```

A7C 的两种卡槽模式都需要 `A7C_CARD_SLOT=1`。使用 `a7c/scripts/run.sh` 且 `A7C_FULL=1` 时默认启用；直接执行 QEMU 或使用精简配置时需显式导出 `export A7C_CARD_SLOT=1`。

可用 `--image photo.jpg` 添加 DCF 照片。默认创建 4 GiB 的稀疏 FAT32 SDHC，目标存在会退出。只用模拟镜像，不传块设备。启动脚本将 SD 作为 index=1，默认 snapshot=on，关机丢弃本次写入。index=0 留给独立 eMMC 覆盖层。开发控制器为 PA `0x51000000` 的轮询 SDHCI，客体助手通过 CMD17/24、FUSE、loop7 和 vfat 提供 `/mnt/sd`。开发模式不让原厂应用和开发助手共享一张卡。

需要保留测试文件时，在未设置两个 SD_IMAGE 变量的情况下，将下面的独立卡参数加入自己的 QEMU 启动命令。run 路径须为新建的专用目录。冷启动回读时先正常卸载并退出上一个 QEMU，再用 `-F qcow2 -b 上轮绝对路径/card.qcow2` 创建下一层。

```bash
mkdir run
qemu-img create -f qcow2 -F raw -b "$PWD/card.img" "$PWD/run/card.qcow2"
# 追加给 QEMU 的参数
# -drive if=sd,index=1,format=qcow2,file=/absolute/run/card.qcow2
```

原厂路径另用 `CAMERA_SD_MODE=native`。ZV-1 用本地 mmc0、IRQ 218，已从客体读回合成双 JPEG 并核对原厂目录访问。空卡和照片卡都进入 `ViewAutoRepair`，单线程下即使先完成 `SetContentTarget`，随后也观察到相机停用。详见 [ZV-1 原生 SD 接入与验收](ZV1_NATIVE_SD.md)。A7C 的 PCIe 读卡器依赖开机状态的电源微控制器报告，现有输入未完成原厂插卡识别。原厂模式不要运行开发卡助手。

## 机内复验

用已有 ARM Linux 交叉编译器设置 CC，准备独占的虚拟机串口。只在具备上述 QEMU 内存映射的开发虚拟机使用助手。ZV-1 启动器支持 `ZV1_QEMU`，保持多线程 TCG。A7C 使用 `A7C_QEMU`、`A7C_FULL=1`、`-smp 4`、`-icount shift=2`。在完成 shell 启动、释放串口的虚拟机上执行以下命令，DIR 指向 Unix socket 所在目录，N 为自己的 ZV-1 编号。

```bash
sh tools/isp/build.sh frame
sh tools/sd/build.sh sdslot
python3 -B tools/vm_media.py zv1 --dir "$DIR" --run "$N" check-isp ./frame chart
python3 -B tools/vm_media.py zv1 --dir "$DIR" --run "$N" mount ./sdslot
python3 -B tools/vm_media.py zv1 --dir "$DIR" --run "$N" unmount
# A7C 改用 a7c --dir "$DIR"，去掉 --run 参数
```

预期打印两行匹配 manifest 的 SHA-256、SD_MOUNTED 和 SD_UNMOUNTED。check-isp 上传的客体程序也可直接作为滤镜的数据源，运行 `/mnt/frame raw` 或 `/mnt/frame rgb`，标准输出分别是 614,400 或 1,843,200 字节的二进制帧，使用管道或重定向接收。上层脚本独占串口时请使用其 shell 接口，避免第二个客户端争用。
