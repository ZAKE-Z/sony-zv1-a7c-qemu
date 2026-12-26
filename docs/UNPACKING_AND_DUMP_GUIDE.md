# 官方固件获取、解包与只读真机转储指南

> 本文**只讲解方法**，不提供任何索尼官方固件或转储下载链接。请仅在你合法拥有的设备上进行操作。

---

## 阶段 A：获取官方固件升级包

从索尼官方支持页面下载对应机型的固件升级包（例如 ZV-1 2.01、A7C 2.03 等）。

> **重要踩坑经验**：
> - **新版 Windows `.exe` 升级器是 Packman 加密安装器**，`fwtool.py` 无法直接解包。
> - **解决方案：改下 macOS 版 `.dmg`**！用 `7zz` 解开 `.dmg`，在 `SystemSoftwareUpdater.app/Contents/Resources/FirmwareData_*.dat` 中即可拿到明文/FDAT 固件包。
> - 只有较老的升级包（如早期 ZV-1 2.01 `.exe`）可以直接交给 `fwtool.py` 解包。

---

## 阶段 B：使用 `fwtool.py` / `fwtool-a7iv` 解包固件

使用 `ma1co/fwtool.py`（配合本仓库 [tools/fwtool-a7iv_devices.yml](../tools/fwtool-a7iv_devices.yml) 中的机型 ID 与解密参数）：

| 机型 | Model ID | Crypter |
|---|---|---|
| DSC-ZV-1 | `0x91020014` | `CXD90045_k0` |
| ILCE-7C (A7C) | `0x91030019` | `CXD90045_k0` |
| ZV-E10 | `0x01030010` | `CXD90045_k0` |
| ILCE-7M3 | `0x71030014` | `CXD90045_k0` |

执行解包：

```bash
python3 fwtool.py unpack -c CXD90045_k0 -f FirmwareData_XXX.dat -o out_dir
```

主要产物说明：
- `config.yaml` / `firmware.fdat` / `firmware.tar` / `*_unpacked`
- `0400_updater` / `0700_part_image` 中包含升级包自带的分区镜像（通常是 `nflasha1/3/5/7/15`）。
- **`nflasha3`（FAT）内自带原生 Linux 内核 `vmlinux.bin`（`3.0.27_nl-rt106+`）**。

### 为什么仅靠官方升级包不够直接开机？
1. 升级包**不包含** `nflasha2/4/6/10-13/16-18/23` 等分区以及每台机身独立的校准数据（`Backup.bin` 等）。
2. 虽然可以用本仓库 [tools/make_vm_nand.py](../tools/make_vm_nand.py) 合成稀疏的零填充 `vm_nand/` 用于静态分析或初步测试，但**相机应用启动时会强校验 per-unit 数据**，要完整跑到原厂菜单 / 拍摄界面，需要从本人机身做一次**只读**全片转储。
3. **另一个大坑**：解包器生成的 `*_unpacked` 目录通常会**丢失符号链接**，不能直接打包回镜像使用，只能作为反汇编/符号查询参考。

---

## 阶段 C：从合法自有机身只读提取全片 eMMC 转储

> **安全红线**：全程**只读**（只使用 `dd if=/dev/nflasha`，**严禁**对 `/dev/nflasha*` 执行任何写操作）。

共同前置条件：
1. 相机菜单中将 **USB 连接** 设为 **海量存储（Mass Storage）**。
2. Windows 主机使用 [Zadig](https://zadig.akeo.ie/) 为相机的 Mass Storage 设备及服务模式（`054C:0336`）绑定 `libusb-win32` 驱动。
3. 使用 `Sony-PMCA-RE`（`pmca-console.py serviceshell`）进入服务模式获取 root shell。
4. 先记录分区信息与关键文本参数：
   ```sh
   cat /proc/partitions
   cat /setting/kemco.txt
   ```

### 1. ZV-1 转储路线（SD 卡裸写 + Windows SCSI READ(10)）

ZV-1 服务模式内核不识别 exFAT 分区，可将 SD 卡第一分区作为裸设备临时缓冲：

```sh
# 相机服务模式 shell（只读 nflasha，仅写入 SD 卡 mmca10p1）
# ⚠️ 操作前确认 /dev/mmca10p1 为空卡或已备份，裸写会覆盖 SD 卡数据！
cat /proc/partitions            # 确认 nflasha=252:0（约 1,933,312 KB），mmca10p1=250:11
mknod /tmp/mmsd b 250 11
dd if=/dev/nflasha of=/tmp/mmsd bs=4M && sync
```

然后在 Windows 侧通过 SCSI `READ(10)` 从 SD 卡起始 LBA `32768` 连续读取 `3,866,624` 扇区（128 KB/命令），校验：
- 镜像总大小：`1,979,711,488` 字节（1,888 MiB）
- 分区首字节应为 ASCII `"82461.00"`
- 顺带读取 `/setting/kemco.txt`、`/setting/Backup.bin`、`/system/av-cam.bin` 以及 `vmlinux.bin` / `initrd.img`

制作给 `sony-zv1` 使用的启动镜像：
```bash
# 在真机 dump 前置 8 MiB 全零（对应 eMMC boot0/boot1 区域）
dd if=/dev/zero of=emmc-4g-boot.img bs=1M count=8
dd if=zv1_nflasha_full.bin of=emmc-4g-boot.img bs=1M seek=8 conv=notrunc
```

### 2. A7C 转储路线（Senser FileControl 分块直读）

A7C 在服务模式下直接访问 `/dev/mmca10p1` 会触发 `mmc_hwip_system_off` / I/O 错误，且页缓存会造成 `dd` “假成功”，因此**不要**用 SD 裸写路线，改用 `tmpfs` 分块 + Senser `pFunc=0xff01` FileControl 直读：

```sh
# 相机服务模式 shell：扩大 /tmp_bt (tmpfs)，按 1 MiB 分块读取并逐块校验 SHA-256
mount -o remount,size=64M /tmp_bt
mkdir -p /tmp_bt/a7cd
for i in $(seq 0 15); do
    dd if=/dev/nflasha of=/tmp_bt/a7cd/c$i.bin bs=1048576 skip=$((base+i)) count=1
done
busybox sha256sum /tmp_bt/a7cd/c*.bin
```

在 PC 端按块通过 FileControl READ 拉取并逐块核对 SHA-256（支持断点续传），全部 `1864` 块拼合后校验：
- 总大小：`1,954,545,664` 字节（`1864 × 1 MiB`）
- 首字节应为 ASCII `"82461.00"`

提取 `qemu-a7c` 所需的输入文件：
```bash
python3 a7c/scripts/a7c_extract.py <转储目录>
# 生成：fw/VMLINUX.BIN、fw/INITRD.IMG、fw/proc_cmdline、fw/submicro_frames.bin、img/a7c_emmc.img
```

---

## 阶段 D：双端哈希核验与基准保护

- 从机身或解包得到的基准文件归档后，立即自行生成 `SHA256SUMS.txt` 并设为只读。
- **每次启动虚拟机测试时一律使用 `qcow2` 覆盖层（或 `snapshot=on`）**，并在重大操作前/后用 `sha256sum --check` 确认原厂转储未被意外改动。
