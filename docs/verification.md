# 交接与验证记录

本次验收使用 Linux x86_64。版本和默认参数见 [README](../README.md)。下列数字是安装与流程验证，不能用作模型成绩。

## 将仓库交给其他项目

若已有主仓库的 Git 地址，使用 `git clone` 克隆，然后在项目根目录按需运行安装脚本。若使用随附的 Git bundle，可执行以下命令。bundle 只携带主仓库和三个官方提交指针，首次安装仍需要访问上游仓库及下载源。

```bash
git clone MobileBench-Eval.bundle MobileBench-Eval
cd MobileBench-Eval
bash scripts/setup.sh mobilegym
bash scripts/check_env.sh mobilegym
python3 evaluate.py mobilegym --dry-run
```

不要直接拷贝已安装的 `.envs/`。其中解释器可能依赖原机器上的绝对路径。共享主机上的不同用户应有自己的配置、服务端口、运行目录和专用 AVD。按需复用只读下载缓存。官方应用、数据、镜像和工具各自的许可证仍然适用。

本地使用 Git bundle 创建独立克隆，以三个同版本官方 Git 缓存及本地下载缓存代替远端下载。重新创建启动器和 MobileGym 的虚拟环境、构建 nginx 与前端、解压数据并启动真实浏览器后，单题验收和续跑通过。该检查没有测试从公网重新下载所有依赖。

## 可复现实验

| 项目 | 验证方式 | 观测 |
|---|---|---|
| 上游完整性 | `git submodule status` 和三个工作树状态 | 三个 gitlink 与各自 HEAD 一致，无上游源码差异 |
| AndroidWorld | 官方 wheel、专用 Pixel 6 API 33、Google APIs x86_64 r17、KVM | 116 个任务。冷启动运行 OpenAppTaskEval 得 1 分，SportsTrackerLongestDistanceActivity 故意答错得 0 分。2 个官方检查点、0 个执行错误，已完成续跑通过 |
| MobileWorld | 官方镜像、KVM 和 `mw eval`，使用脚本化 HTTP 策略 | ChangeWallpaperTask 得到 1，AcceptMeetingTask 得到 0。2 题均有原生结果，重复执行识别已完成，临时容器被回收。未验证带外部凭据的 MCP 或模拟用户 |
| MobileGym 串行 | 官方 preview、Chromium、clock.ToggleAlarm，种子 42 | 直接声明完成得 0 分，打开时钟、滑动找到 07:00 的闹钟并点击关闭后再声明完成得 1 分，两轮均无执行错误 |
| MobileGym 并行 | 官方 nginx 网关，128 并发、16 进程、16 浏览器，16 个任务 | 实际启动 16 个分片，16 条原生结果，0 执行错误。本次仅有 16 题，未测试持续满载 |
| MobileGym 恢复 | 使用 4 题实验副本，保留其中 2 条原生记录，在副本上调用官方 resume | 只补跑 2 题，最终 4 条不同结果 |
| 外部项目接入 | 单模型和多 Agent 的两种服务，模拟推理端点与真实 MobileGym 浏览器 | 两种接入均完成单题及已完成续跑。未加载 GPU 权重，未跑三套完整榜单 |
| 同机复用 | 同一 Linux 账号，从单独工作目录调用原仓库，指定私有输出目录 | 三套均完成实际运行，停止策略后能只读复核。未测试其他 Linux 账号直接执行原检出目录 |

执行实际设备测试前应检查主机权限、镜像和端口。移动设备冷启动可能持续数分钟。MobileWorld 验收时使用本机已有镜像，Docker Image ID 为 `sha256:aa743a95daef5cd25c54fc37626c2521c03b9c9d8d1aac4cc287f3643a3e23f3`。这只标识本次本机镜像，跨主机使用时应核对镜像来源及摘要。

## 本机 AndroidWorld 初始化检查

已在本机 SDK 目录记录使用者接受的 Android SDK 许可。SDK、专用 AVD、应用缓存和许可证均不进入 Git。测试时模拟器为 37.3.10，使用软件图形渲染。控制端口实测绑定于回环地址。

这台设备的 PackageManager 在启动时清理了 `/data/user/0/android_world`。上游找不到应用快照时可能记录警告并跳过恢复。仓库在官方设置结束后保留设备内副本，写盘后才关机。下次冷启动时先检查并按需恢复，缺少应用目录会停止评测。实测 24 份应用快照均已恢复，原目录和备份文件哈希一致。设备上的应用快照与运行结果中的任务检查点分别保存。

首次配置其他 AVD 时请查看官方初始化日志。对本机提示手动检查的应用，已按官方设置关闭联系人通知、核对 OpenTracks 蓝牙与定位权限、确认默认短信应用并开启专用设备中的 VLC 文件访问权限。另已核对 OsmAnd 离线地图。

Chrome 显示的首次启动页面与初始化脚本中的按钮不同。官方 `BrowserDraw`、`BrowserMaze` 和 `BrowserMultiply` 在开始时都会调用 `clear_app_data`，首次启动页面仍可能出现。第二轮冷启动中，这三题和 `OpenAppTaskEval` 使用直接声明完成的策略，得到 4 条原生零分记录、0 个执行错误，已完成续跑通过。该轮验证了任务初始化和判分，未操作 Chrome 欢迎页或验证浏览器解题。两轮均未出现跳过快照恢复的警告，出现过无障碍树读取重试并自行恢复。

## 排查

- `--dry-run` 正常只说明版本、题单和参数可解析。请另跑 `scripts/check_env.sh` 和一题真机验收。
- 官方源码有本地修改时先备份并核查，避免在子模块内改评分。依赖和本机路径调整放在主仓库的安装脚本或本机配置。
- 端口占用时在 `configs/local.yaml` 更换端口。不要停止其他实验占用的设备、容器或服务。
- 中断后发现结果缺失、重复、原始文件变化时应保留原目录并检查 `console.log`。官方重试与续跑策略各异，切勿手工拼接总分。
