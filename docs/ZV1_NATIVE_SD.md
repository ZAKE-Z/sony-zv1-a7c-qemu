# ZV-1 G4 原生 SD：独立写时复制与只读验证

**已验证**：原厂进程能挂载 `/dev/mmca`、查找 `DCIM/100MSDCF`，来宾串口能读回两张测试 JPEG 所在的完整扇区。**尚未验证**：原厂播放、拍摄写卡、媒体菜单可选、取景触控初始化完成。测试没有按键，没有选择修复或格式化。

## 接入

从 QEMU 仓库或工具包根目录执行。使用编入本仓库 `zv1_create_sd()` 的 ZV-1 QEMU。基准为 LAB1 11.1.2，SHA-256 `e6b8ecfd32e2c5c13c717ffc8dfc7067c5ae2f82d90c44a8cade2e5e118058d0`，`qemu-img` 10.1.0。无需 GPIO 探针版。准备 Python 3、Pillow，将 `QEMU_IMG` 指向可用的 qemu-img。以下只在新目录合成测试文件，4 GiB 镜像为稀疏文件；已有原始卡可直接跳到 `zv1_native_card.py`。

```bash
set -eu
QEMU_IMG=${QEMU_IMG:-qemu-img}
D=$(mktemp -d "${TMPDIR:-/tmp}/zv1-card.XXXXXX")
python3 -B - "$D" <<'PY'
from pathlib import Path
from PIL import Image
import sys
for color in ("red", "blue"):
    with (Path(sys.argv[1]) / (color + ".jpg")).open("xb") as out:
        Image.new("RGB", (640, 480), color).save(out, "JPEG", quality=90)
PY
python3 -B tools/sd/make_sdcard.py "$D/photos.img" --image "$D/red.jpg" --image "$D/blue.jpg"
python3 -B tools/sd/zv1_native_card.py "$D/photos.img" "$D/sd" --qemu-img "$QEMU_IMG"
python3 -B tools/sd/zv1_card_check.py "$D/photos.img"
```

`$D/sd/card.json` 的 `env` 合入 QEMU 进程环境，`args` 追加到启动参数。Python 调用可直接用 `from tools.sd.zv1_native_card import prepare`，`card = prepare(base, fresh_directory, qemu_img)`。要求新目录、已存在的父目录，基卡为普通 raw 文件，单个首分区为 MBR/FAT32，容量 4/8/16/32 GiB。读取几何并复核 backing 元数据后才输出参数。

```text
CAMERA_SD_MODE=native
ZV1_SD_IMAGE=none
-drive if=sd,index=1,format=qcow2,file=<card.json 中的 overlay 绝对路径>
```

- 只传一个 `index=1`，禁用启动器自动挂卡。`index=0` 留给该 VM 新建的 eMMC qcow2，`Backup.bin` 单独复制，使用 `-nic none`。原卡只作 raw backing，客体可写独立覆盖层。不要向基卡提交写入。
- 原厂槽使用 `0xF0300000`、IRQ 218。不要运行开发槽助手或另行挂载文件系统。eMMC 的 IRQ 是 227，日志须分开判断。
- 7601 的已验证顺序：保持自动启动的 `im.elf`；在 `/ #` 后挂 `/mnt` ramfs，上传 `zv1_clock` 为 `/mnt/zclock`，校验后执行 `/mnt/zclock b`，确认退出码 0 和启动日志 `20000 @ 2E40000`，后台保持 `/mnt/zclock t`，检查 `CAP ready`。`zv1_clock2` 仅上传，未调用。此记录未逐项测试必要性。没有额外加载模块或发 MENU。
- 7601 来宾时间 14.54 秒已加载 `mmc_drv`，36.20 秒仍无分区，40.732 秒开始 `MediaMount`，41.197 秒结束 `FsysMount`，47.76 秒直接采样如下。以媒体应用初始化及分区出现为准。

```text
 250       10    4194304 mmca10
 250       11    4190208 mmca10p1
```

## 读回与启动事件

`DIR` 为本次 VM 的 Unix socket 目录，`N` 为本次编号。只有串口空闲时才运行第一个命令。已有串口持有者可用 `from tools.sd.zv1_card_check import verify`，调用 `verify(base, shell)`，`shell(cmd)` 返回来宾 stdout 文本。`BT` 为从物理地址 `0x03585000` 读取的 `0x40000` 字节 G4 boot trace。

```bash
python3 -B tools/sd/zv1_card_check.py "$D/photos.img" --dir "$DIR" --run "$N"
python3 -B tools/sd/zv1_card_boot.py "$BT"
# QEMU 已退出后
"$QEMU_IMG" compare -f raw -F qcow2 "$D/photos.img" "$D/sd/card.qcow2"
QEMU_IMG="$QEMU_IMG" python3 -B -m unittest discover -s tools/sd -v
```

`sectors_match: true` 表示 MBR、VBR、根目录、DCIM、100MSDCF 和两个 JPEG 的扇区摘要逐项匹配。仅支持生成器的连续簇布局、单簇目录、前两张各不超过 1 MiB 的 JPEG。主机按文件长度计算 `jpeg_sha256`；客体只用 `busybox dd if=/dev/mmca ... | busybox sha256sum` 校验含末扇区填充的范围。7610 红蓝图各 5430 字节，LBA 16704、16768；7601 的较大图为 57904、57759 字节，LBA 16704、16832。不要硬编码第二张的位置。

关机比较预期 `Images are identical.`，只说明两者逻辑内容一致。另查 `sdcard_normal_command SD` 的 CMD24/25/32/33/38；不要把 eMMC 命令算作 SD。启动分析器只报告各事件曾否出现和顺序，不推断最终 UI 状态。

## 观测结果

- 7601 默认多线程、无按键，到来宾 220.75 秒仍无 `00F : SetContentTarget`。7602/7603 临时改变 GPIO bit25、再加 SDHCI `wp-inverted`，均未消除 `ViewAutoRepair`，`/sys/block/mmca10/ro` 仍为 0。这些信号不能用作原卡写保护保证。
- 7607 照片卡、7608 空卡、7610 新红蓝卡：通过本机 Unix GDB 临时 Z1 断点观察调用入口、返回地址及返回值。三次 `Fsys_Mount("/dev/mmca")` 和 `Fsys_FindFirst` 查 `A:\DCIM\100MSDCF` 均返回 0。`AVF_INFO`、`AVF_INFO\AVIN0001.INP`、`PRIVATE\AVCHD` 和 `PRIVATE\M4ROOT` 查询均返回 2。`EV CMP LOAD` 只表示调用完成。

| `libmpr.so` 的 `AviMMgr::LoadExec` 参数 | 返回值（三次一致） | `GetRepairContentStatus` |
|---|---|---|
| `0x1` STILL | `0` | `0xff` |
| `0x6` MP4 | `0` | `0xff` |
| `0x8` AVCHD | `0x31000012 ER_UNRECOGNIZED` | `0x2` |
| `0x100` XAVC | `0x31000006 ER_INTERNAL` | `0x6` |

`LoadExec` 入口 `+0x756134`，返回到 `+0x756940`，错误名取自本版 `libmpr.so` 表 `+0xb2c5cc`。7610 的 `MMgrDcfIfoAcsr::CreateAndLoad` 成功，`MMgrXavcIfoAcsr::LoadSub` 两次返回 `ER_INTERNAL`。7607、7608 在 XAVC 完成前就已进入 `Vn 010`。尚无有效原厂数据库的对照，不能断定缺哪个文件就会触发该视图。

G4 的 `Vn 010_viewUnified8.so` 对应 `ViewAutoRepairToInstance`（`viewUnified2.so` 注册表 `+0x547a1a`），`Vo 00000029` 不能单独解作视图 ID。实测 `ViewBase::requestModel` 先从 `viewUnified2.so+0x267f40` 请求 `0xe3`，再从 `viewUnified8.so+0x2a4b4` 请求 `0x5e`。`Tc 0E3` 未进入 F00，随后 `Tc 05E` 请求 `ModelRepair`，`Md 0DC` 完成、`Mt 0DC` 未见结束；`0DC` 为 `ModelRecPbNeutral`。进入视图不代表执行过修复。原厂屏幕没有显示可供确认的完整对话框。

7609 只改为 `-accel tcg,thread=single`，未连接 GDB：48.723 秒已完成 `SetContentTarget`，49.254 秒进入 `ViewAutoRepair`，49.576 秒 `modelCamera DEACTIVE`，至 118.12 秒最后一条仍是 `B Mt F00_010_libObj.so`。这组结果解释了为何仅等待目标事件会误判。7604–7606 的早期追踪曾遇到调试连接超时，未用其时间做判定；7607 起在长时间追踪前释放串口。

基准 G4 `libmpr.so` SHA-256：`9560859c777b2e238e3b86c5d84e5edb2be8c3e17222e84a9d5a7a90e2ec4be9`。所有偏移仅适用于本轮 G4，ASTRA 应重新核对库和事件映射。
