# 使用 ZV-1 / A7C 虚拟机开发与测试相机新功能实战指南

本文说明如何利用这两台 QEMU 虚拟机，**零风险**地给索尼相机开发、注入、调试和回归验收新功能（如插件 `.mod`、UI/菜单改造、`LD_PRELOAD` / `.so` Hook、原生二进制工具等）。

---

## 0. 安全红线

1. **严禁修改原始转储与基准镜像**：所有测试必须运行在独立的 `qcow2` 覆盖层或 `snapshot=on` 模式下。
2. **使用独立 run 编号 / 输出目录**：避免与你常驻的预览虚拟机抢占 socket 或覆盖磁盘层（例如 ZV-1 用 `301`/`302`，A7C 用 `out/feat_test1`）。
3. **版本核对防踩坑**：
   - **A7C**：实机 eMMC 转储里的 `/usr/lib/*.so` 版本可能与官方升级包 `*_unpacked` 不同（符号偏移完全不同！）。**分析符号、定位 Hook 地址、下 GDB 断点时，必须直接从自己的 `img/a7c_emmc.img`（偏移 `0x2e000000` 为 `nflasha15` ext2 分区）中用 `debugfs` 提取真实 `.so`**！
   ```bash
   dd if=img/a7c_emmc.img of=nflasha15.img bs=1M skip=$((0x2e000000/1048576)) count=300
   debugfs -R "dump /lib/libObj.so /tmp/libObj.so" nflasha15.img
   ```
   - **ZV-1**：可使用与真机转储同版本的 FW 2.01 库做反汇编/符号查询参考。

---

## 1. 启动隔离测试副本、按键与截屏

### 1.1 ZV-1 隔离测试

```bash
cd /path/to/zv1-boot
# 单次冷启动到菜单 + 按键序列 + 自动截屏（snapshot=on 不落盘）
ZV1_DRIVE_OPTS=snapshot=on python3 -B zv1_init.py 301 right down ok

# 保持 VM 运行供脚本交互 + GDB 调试
INIT_KEEP=1 ZV1_GDB=1 ZV1_DRIVE_OPTS=snapshot=on \
  setsid python3 -B zv1_init.py 301 > init-run-301.log 2>&1 < /dev/null &
```

生成的关键 socket：
- 串口 root shell：`zv1-init-301-serial.sock`
- Monitor（抓屏用 `screendump /tmp/out.ppm vph 0`）：`zv1-init-301-mon.sock`
- QMP：`zv1-init-301-qmp.sock`
- GDB stub（需 `ZV1_GDB=1`）：`zv1-init-301-dbg.sock`

机内按键注入（串口执行）：
- `/mnt/zclock m`（MENU）、`a`（↑）、`c`（←）、`d`（↓）、`e`（→）、`f`（OK）
- `/mnt/z2 x<4位十六进制> [按住毫秒]`：发送任意 UIPC 按键码（例如 FN `0x7095`、变焦 W/T `0x1f3`/`0x1f5`、播放 `0x1f7`、删除 `0x1f8`、C1 `0x66`）。

### 1.2 A7C 隔离测试

```bash
cd /path/to/qemu-a7c
# 使用独立输出目录，A7C_FULL=1 启用完整外设与 -icount shift=2
A7C_FULL=1 A7C_FRESH=1 A7C_DRIVE_OPTS=snapshot=on \
  A7C_OUT=out/feat_test1 \
  A7C_SERIAL="unix:$PWD/out/feat_test1/console.sock,server=on,wait=off" \
  ./run.sh -qmp "unix:$PWD/out/feat_test1/qmp.sock,server=on,wait=off"

# 自动跑菜单与截屏
python3 scripts/a7c_menu_run.py out/feat_test1 menu
```

A7C 关键注意点：
- **不要改动 `-icount shift=2` 和 `-smp 4`**（去掉 `icount` 会破坏 RTOS 定时，`-smp 2` 会黑屏无法启动）。
- QMP `input-send-event` 常用 qcode：`m`（MENU）、`f`（FN）、`p`（播放）、`r`（录像）、`a`（AEL）、`c`（C1）、`delete`（删除）、`up`/`down`/`left`/`right`、`ret`（OK）、`bracket_left`/`bracket_right`（拨轮）、`1`..`9`,`0`（模式转盘）、`minus`/`equal`（曝光补偿）、`h`/`spc`（半按/全按快门）。

---

## 2. 四种把新功能送进虚拟机测试的通道

客户机内部挂载结构（ZV-1 与 A7C 基本一致）：
- `/`（`nflasha7`）：`ext2 ro`（可在隔离 overlay 中 `mount -o remount,rw /`）
- `/usr`（`nflasha15`）：`ext2 ro`（可在隔离 overlay 中 `mount -o remount,rw /usr`）
- `/tmp`、`/etc`、`/system`、`/setting`：`vfat rw`
- `/tmp_bt`：`tmpfs rw`（默认 1 MiB，可 `mount -o remount,size=16M /tmp_bt` 扩容，重启清空）

| 通道 | 适用场景 | 做法 |
|---|---|---|
| **A. 热重载 `.mod` 插件** | 开发 SMOD v2 / `.mod` 插件 | 启动到 `SetContentTarget` 后将插件推送到 `/tmp_bt/mlv2/`，免重启热加载测试（如 `qemu-a7c/tools/moddev.py` 工作流） |
| **B. 共享内存窗（A7C）** | 几 MB 以上的 `.so`、字体、资源包 | 启动 A7C 时传入 `A7C_HOSTWIN=/path/to/payload.bin`（映射到客户机 PA `0x50000000`），客户机内从 `/dev/mem` 直接拷出 |
| **C. 串口 Base64 / Raw 推送** | 中小测试程序（几十 KB ~ 几百 KB） | 通过串口 `base64 -d` 或 raw 分块写入 `/tmp_bt/` 或 `/mnt/`（两机通用） |
| **D. 替换隔离 overlay 中的 `/usr`** | 验证持久化、冷启动 Hook、`/etc/ld.so.preload` | 在隔离 `qcow2` 中 `mount -o remount,rw /usr`，写入测试文件并 `sync` 后冷启动验收；回滚只需删除覆盖层 |

> **BusyBox 极简命令踩坑**：
> 客户机默认环境**没有**独立的 `head`、`awk`、`tr`、`basename`、`sha256sum`！请统一写成 `busybox sed -n '1,60p'`、`busybox grep`、`busybox basename`、`busybox base64 -d`、`busybox dd`、`busybox pidof`、`busybox sync`、`busybox sha256sum`。

---

## 3. 活体调试、日志与崩溃定位

### 3.1 查看进程、库加载基址与线程状态

```sh
p=$(busybox pidof im.elf)
busybox grep 'r-xp' /proc/$p/maps | busybox grep -E 'libObj|viewUnified|libMWF|appFw'
for t in /proc/$p/task/*; do echo "$(busybox basename $t) $(cat $t/comm) $(cat $t/wchan)"; done
```

### 3.2 轻量级 Python RSP / GDB 断点

在 `-icount` 模式下，直接使用仓库提供的 [a7c/scripts/a7c_rsp.py](../a7c/scripts/a7c_rsp.py) 比 `gdb-multiarch` 更稳定：
- 硬件断点：`Z1,<addr_hex>,2`（Thumb）或 `Z1,<addr_hex>,4`（ARM）；删除用 `z1,...`。
- 对 `im.elf` 中的共享库下断点前，先从 `/proc/$p/maps` 读取该 `.so` 的实际运行基址 `base`，实际地址为 `base + file_offset`（注意清除 Thumb 最低位 `1`）。
- 如果读取用户态内存报 `E14`（当前 CPU 处于内核/其他进程页表），先在 `im.elf` 高频函数（如 `libMWF.so` 的事件循环）下一次临时断点切入 `im.elf` 上下文后再读。

### 3.3 图形与显示调试

如果代码未崩溃但屏幕黑屏/无输出：
- **ZV-1**：加 `ZV1_DEBUG=1` 开启 `dmp_smaph_job` 与 `cxd90014-vph.debug=on`。
- **A7C**：加 `A7C_VPH_DEBUG=1` 打印 OSD/YUV 通道编程与 arm 计数。
- 内核异常：两机 `kemco.txt` 默认带 `exception.reboot=1`，触发 `SIGSEGV`/`SIGABRT` 时串口会直接打印寄存器与崩溃 PC。

---

## 4. 新功能验收标准建议

建议为每个新功能编写一个隔离验收脚本（自动分配独立 run ID / 目录、结束后清理 socket 与临时覆盖层）：
1. **启动不崩溃**：无 `SIGSEGV` / `SIGABRT` / `E:62` 错误，`im.elf` 存活。
2. **功能与画面验证**：通过 `screendump` 抓取前后帧对比像素哈希，确认按键/菜单状态变化真实发生。
3. **干净退出与回退验证**：确认 `SIGTERM` 可正常退出，且禁用标记或冷启动回退路径可回到原厂界面。
4. **基准完整性校验**：测试结束对原厂转储目录跑 `sha256sum --check`，确认零改动。
5. **再考虑真机测试**：虚拟机验证通过后，再在真机上优先通过 `/log/` 沙盒或可随时拔卡回退的方式验证，**避免直接修改 `WBI1` 或底层引导分区**。

---

<a id="touch"></a>
## 5. 回放单指与双指触控

从仓库根目录运行，`--dir` 指向运行中虚拟机的 socket 目录。ZV-1 使用 `zv1-init-<run>-serial.sock`，A7C 使用 `console.sock` 或 `serial.sock`。客户机串口须停在 shell，且提供 `/usr/bin/sndcmd.elf`。请先断开占用串口的其他客户端。可选的 `--frame` 需要空闲的 QMP 连接和宿主机 Pillow，输出 PPM 和 PNG 到本地运行目录。

```sh
python3 tools/vm_touch.py zv1 235,32 --dir "$ZV1_RUN_DIR" --run 301 --frame tab
python3 tools/vm_touch.py a7c 505,452 --dir "$A7C_RUN_DIR" --frame guide
python3 tools/vm_touch.py zv1 200,220,400,220 170,220,430,220 140,220,460,220 --dir "$ZV1_RUN_DIR" --run 301
```

每个样本为 `x,y` 或 `x1,y1,x2,y2`，坐标范围为 0–639、0–479。同一轨迹保持指头数量一致。工具向固件队列发送事件，结束时按逆序抬起触点。返回成功只表示命令执行成功，需检查前后画面。两机搭配本地触控插件验证了功能说明和返回；插件和原厂 UI 资源不随仓库分发。

ZV-1 的 `ZV1_BASE` 可指定自备的原始 eMMC 系统镜像（建议绝对路径）；切换镜像时使用新 run 编号。该位置是系统盘，不能放照片卡。两机尚未完整模拟触屏控制器和相册存储卡。可用自有照片单独测试缩放与平移算法，结果仅反映离线计算：

```sh
python3 tools/vm_photo.py input.jpg output.png 200,220,400,220:140,220,460,220 300,220:350,240
python3 -m unittest discover -s tools -p 'test_vm*.py'
```
