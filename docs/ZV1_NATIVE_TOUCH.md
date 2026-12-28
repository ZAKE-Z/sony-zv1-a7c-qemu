# ZV-1 G4 原厂触摸：注入、派发与画面复核

原厂 G4 的 `0x007b0026` 对应 `I-TpMain`。在独立 QEMU 实例上，`(26,249)` 经原厂校准变成 `(25,249)`。原厂设置页收到 WidgetSystem 的移动、按下和抬起，选中行没变。无卡取景页的同一按钮获得捕获、按下、释放，随后拍摄功能未生效：按下处理在 `isSetInitDone()` 为 0 时提前返回。**尚未观察到可重复的触摸导致的原厂可见页面变化。** 这个提前返回只解释实测取景分支，不能用来解释设置菜单或 G5 的行为。

## 复测

需要 Python 3、Pillow。第一条命令可直接在源码仓库根目录运行。后两条仅供持有配套测试包的用户离线检查；仓库不分发 `evidence/` 中的截图和调试记录。

```bash
python3 -B -m unittest discover -s tools -p 'test_zv1_touch_trace.py' -v
# 仅限含 evidence/ 的测试包
python3 -B tools/zv1_touch_trace.py --verify evidence/*/*-trace.json
python3 -B evidence/check_controls.py
```

第一条运行 11 项测试。第二条从每组 JSON 重新检查触点、事件、前状态、控件与拍摄分支，并读取同目录 3 张 PNG 比对 RGB、复算摘要；预期 12 组 `dispatch_ok=True`、`frames_identical=True`，其中 7 组 `button_capture_pair=True` 和 `observed_shoot_init_block=True`。第三条核对按键、连续截图、键盘光标、双槽、线程计数及故障记录。原始截图和 GDB 记录都是观测数据；摘要只用于发现文件不一致。

### 在已运行的独立原厂实例上输入

使用自己的空目录、未使用的编号、新 qcow2 和 `Backup.bin` 副本。按仓库 `zv1/scripts/zv1_init.py` 的约定在该目录准备启动脚本和所需私有文件，`ZV1_BASE` 指向只读使用的原始 eMMC。设置 `ZV1_GDB=1 ZV1_LAB=1 ZV1_SD_IMAGE=none INIT_KEEP=1` 后冷启动。`ZV1_LAB=1` 在本次启动器中添加 `-nic none`。等脚本完成，确认 `im.elf` 正常、原厂串口 shell 可用，并独占同一实例的 `serial.sock`、`qmp.sock`、`dbg.sock`（实际文件名前缀 `zv1-init-编号-`）。`DIR` 为该实例目录，`N` 为其编号。请勿让菜单工具、其他调试器或 G4/G5 双消费者与本工具同时运行。

```bash
# 普通输入，无断点。可从串口命令退出码检查是否发出报告。
python3 -B tools/vm_touch.py zv1 26,249 --dir "$DIR" --run "$N"

# 带诊断的点击和拖动；每次使用新的 --name，自动在最后一点抬起。
python3 -B tools/zv1_touch_trace.py --dir "$DIR" --run "$N" --name stock-tap 26,249
python3 -B tools/zv1_touch_trace.py --dir "$DIR" --run "$N" --name stock-drag 180,190 213,195 340,241
python3 -B tools/zv1_touch_trace.py --verify "$DIR/stock-tap-trace.json"
```

诊断限定单指，连续采样必须落到不同的原始坐标。普通输入保留原有双槽接口。追踪工具先核对唯一 `im.elf`、两份客体库的 SHA-256 和可执行映射，在当前基址设置临时 QEMU `Z1` 断点。每条报告每个位置最多记录首次命中，读取寄存器与客体内存，移除断点并分离。没有改写固件、寄存器、画面或 ASTRA 命令文件。注入从固件消息队列开始，未覆盖物理触控控制器、总线、中断及驱动采集。没有对 G5、A7C 或其他版本验证断点偏移。

工具保存 `名称-trace.json` 和 `名称-{before,pressed,after}.png`（另有 QMP 输出的 PPM）。`pressed` 采在第一条报告之后、移动或抬起之前，`after` 在抬起追踪结束约 1 秒后。断点会延长按住时间，工具适合核对派发；原始手势时序请用普通输入做对照。记录窗口在串口返回后约 0.5 秒结束，总追踪窗口最多约 12 秒/报告；未命中只表示此窗口内没采到。

| 字段 | 含义 |
| --- | --- |
| `dispatch_ok` | 每条输入的字节、队列、回调、事件复制以及 WidgetSystem 鼠标报告一致。在线命令成功退出以此为准。`samples[].missing` 指出缺失或不符的位置。 |
| `button_capture_pair` | 同一对象的 `setMouseCapture(0,1/0)` 和 `setPushState(1/0)` 配对。只跟踪这两种函数。 |
| `observed_shoot_init_block` | 首次按下同时观察到分支 7、面板检测通过、初始化为 0、失败分支、判定值 0 及返回。 |
| `frames_identical` | 在线比较原始 RGB 的 SHA-256 前 16 位十六进制，离线再逐字节比较三帧。不同也需排除闪烁、过场和定时刷新。 |

## G4 校准和 24 字节事件

普通输入与追踪共用 `vm_touch.report_words`，执行 `/usr/bin/sndcmd.elf 0x007b0026 d:0x01000000 d:XY d:down d:aux`。每个 `d:` 一个 32 位字。坐标为左上原点的 640×480 LCD 像素。`XY = round(x*255/639)<<16 | round(y*255/479)`；按住或移动发 1，抬起发 0。工具构造 `aux = ((monotonic_ms & 0x7fff)<<16) | (32*down<<8) | slot`。高位时间和中间值 32 是发送端的取值，实测回调保留整个字；没有证明固件把中间值当作实际压力。

`libObj.so+0x8bb11a` 的 `r4` 指向 InfraTp 对象。方向 `+30/+31=1/1`，`+32=1`，`+35=0`；`+58/+5c` 尺寸 640/480，`+60/+64` 偏移与 `+68/+6c` 原点全为零，`+78/+7c` 范围 255/255，`+80/+84` 系数 642/481。`+0x8bb1e2..+0x8bb23e` 可见按轴减原点、乘系数、算术右移 8 位、加偏移，再按方向处理与限幅。方向字节为 0 时先做 `size - v`，最后限制至 `[0,size-1]`。默认 `(26,249) → (10,133) → (25,249)`；双轴反向计算为 `(615,231)`。7504、7505、7506 的实测方向都是正向。

下面是 7506 未按 MENU 的冷启动首次按下、抬起，来自 `boot-touch-trace.json` 的 `hits.callback_tp`，按六个小端 32 位字打印：

```text
11013001 001900f9 00000001 7fffffff 58472000 00000000
11013001 001900f9 00000000 00000001 5de20000 00000000
```

| 字节偏移 | 观察到的语义 |
| --- | --- |
| `+00` | `0x11013001`，该路径的触点标识 |
| `+04` | 校准后 X 高 16 位、Y 低 16 位 |
| `+08` | 按下 `1`，移动 `0x80000001`，抬起 `0` |
| `+0c` | 前一报告状态，首次可为 `0x7fffffff`，实测跨槽共用 |
| `+10` | 原报告 `aux`，低 4 位为槽号；验证了槽 0 和 1 |
| `+14` | 连续相同坐标及状态的重复计数；槽 1 同坐标再次按下为 1，移动归零 |

7504 的 `dual.json` 记录六次注入。`libObj.so+0x8c4874/+0x8c48b0` 比较坐标和状态并计算计数，`+0x8c4ed2/+0x8c4ee2` 调用并写回。第二槽有回调，未观察到第二套鼠标按下。`0x007a804c` 的内部 24 字节包前四字仍是 `06000001 XY 状态 aux`，不能套用此表。外层创建的事件号为 `0x11013008`。

## 如何定位

所有偏移均相对于本次客体对应库的装载基址。`libObj.so` SHA-256 为 `49fd771830f5efc27d79ebef965eeadf68dad6fcae4b22710ed7b4af1350068d`，`viewUnified2.so` 为 `6df626f5ea17970ddd48aeca52eeb924d119b22b8ed491ee643c907b033a840e`。

1. `libObj.so` 的 `+8bb060` 引用 `InfraTp::MainThread`，`+8bb09c` 等待 `007b0026`；`+8b9f1c` 引用 `InfraTp::RecvThread`，`+8b9f5a` 等待 `007b002b`。7504 的空闲/按下/移动/抬起/空闲采样中，`I-TpMain` 主动切换 27→28→29→30→30，`I-TpRecv` 保持 7，`I-InputRecv` 从 67 到 70。这个对应关系只用于该版本 G4。
2. `+8bb0fe` 接收，`+8bb11a` 进入映射流程，`+8bb612` 发送 `007a0020` 的 16 字节包。`+8c5316` 接收，`+8c5614` 转发 `007a804c`。`+3fae00` 是 `InputService::callback_tp`，`+3faeba/+3faedc` 对应创建事件和复制 24 字节。未观察到 `callback_tp_raw`。
3. `+62af40/+62afd0/+62b038` 对应 `WidgetSystem::postMouseMove/Press/Release`，释放后清位置到 `(32767,32767)`。`+63f430` 是空的 `WidgetBase::onMouseEvent`，`+63f6ec` 和 `+421a96` 分别观察捕获和按钮状态。
4. 取景 `viewUnified2.so+287396` 读到触摸功能模式 0，`+2873a4` 分支号 7，`+287446` 面板检测 1。`+2876d2` 进入判定，`+26cc86` 处 `isSetInitDone()` 返回 0，跳到 `+26ccca`，在 `+2876d8` 得到 0 并转到 `+2877d0` 返回。没有命中 `doTouchFlexSpotOn`。这个分支在进一步检查数字变焦等条件前已经退出。尚未确定负责将此初始化标记置真的上游通知，也没有证明单独改变该值就能对焦。

## 独立实例记录

运行使用隔离的 LAB1 QEMU（SHA-256 `e6b8ecfd32e2c5c13c717ffc8dfc7067c5ae2f82d90c44a8cade2e5e118058d0`），每次新建目录、qcow2、备份副本，关闭虚拟网卡。7500 启动出现内核 Oops，排除。7501 确认原厂触摸开关为开。7502、7503、7505 使用含两张合成 JPEG 的原厂 SD 快照；原厂播放照片的操作仍未验证。

- **7504、7506 设置菜单**：触摸 `(26,249)` 三帧均为 `2872e77fd0780612`。方向键向下改变 54,256 个像素，向上恢复。7504 文件名键盘的差异限于光标 `(104,34)–(106,80)`，右下边界不含。
- **7504、7506 无卡取景**：7504 经 MENU 进入，7506 在启动器等待到 `SetContentTarget` 后跳过自动 MENU，以触摸作为第一次输入。7506 记录了 `modelCamera ActionSetInit`、`modelStillRec InitLOOP` 和 `SetContentTarget` 的结束事件，仍在初始化判定处返回。7504 连续 160 帧与 7506 自动关显示屏设为 2 秒时的 68 帧均为 `09416c77d68e0c7f`。7506 已用按键恢复“不关”。
- **7506 亮度页**：点击加号和滑动均未改变 −2。点击时命中基类空处理，按右键亮度从 −2 到 −1，改变 2,413 个像素；左键恢复。
- **7505 带卡**：能看到 `mmca10`、`mmca10p1`、`FsysMount /dev/mmca` 和 `EV CMP LOAD STILL`；启动器缩短等待后，另在客体运行约 208 秒时读取记录，仍无 `SetContentTarget`。此时触摸到 WidgetSystem，屏幕全黑。不能从枚举、挂载或 LOAD 日志推断照片能播放。
- **7506 异常清理**：模拟第 3 个断点安装失败，串口未发输入；模拟抬起阶段安装失败，普通通道补发抬起，实际报告为 `[1,0]`。两次 QMP 均恢复 `running`，随后 `post-fault` 追踪通过。

12 组正式追踪共 29 条输入报告；双槽、按键、故障和连续帧为独立对照，不计入此统计。工具包不含固件、备份、虚拟磁盘或 QEMU 可执行文件。
