# MobileBench-Eval

一个 Linux 主机上的 AndroidWorld、MobileWorld 和 MobileGym 官方评测入口。项目方运行自己的 HTTP 策略服务。每个任务只向策略传递指令、截图和该任务允许的交互信息。策略服务不知道评分器、模拟器内部状态、参考答案或其他任务的会话。

已经在同一台机器上安装过的使用者可直接阅读[同机复用指南](docs/local-use.md)，从自己的项目启动评测。

## 目录与边界

```text
MobileBench-Eval/
├── evaluate.py                   统一命令行，预览、执行、续跑
├── configs/                      三份评测默认值和本机配置样例
├── upstream/                     固定提交的三个 Git 子模块
│   ├── android_world/
│   ├── MobileWorld/
│   └── mobilegym/
├── mobilebench/
│   ├── plan.py                   检查上游提交、选题、构建运行参数
│   ├── client.py                 每个任务独立 HTTP 会话
│   ├── actions.py                归一化动作校验与坐标转换
│   ├── androidworld.py           官方 suite、Agent、AVD 和检查点
│   ├── mobileworld.py            官方 mw env run、mw eval 和文件式 Agent
│   ├── mobilegym.py              注册 Agent，调用 bench_env.run.main
│   ├── runtime.py                解释器隔离、前端启停与子进程回收
│   └── results.py                核对官方结果和任务覆盖率
├── scripts/                      安装、环境检查和容器端口绑定
├── examples/                     最小策略与单模型示例
├── tests/                        回归和可选真机验收
└── .envs/  cache/  data/  runs/   本地产物，均不入 Git
```

```mermaid
flowchart TB
  subgraph P["项目方进程"]
    M["单模型 / 多 Agent / MACU"] <--> H["HTTP 策略服务<br/>模型、提示词、历史、规划、推理日志"]
    S["可选的项目启动脚本"] --> H
  end
  subgraph B["MobileBench-Eval"]
    E["evaluate.py"] --> V["锁定上游版本、核对题单、记录 run.json"]
    V --> AW["AndroidWorld · 独立 Python 3.11<br/>专用 AVD → create_suite → suite_utils.run"]
    V --> MW["MobileWorld · 独立 Python 3.12<br/>mw env run → 校验设备题单 → mw eval"]
    V --> MG["MobileGym · 独立 Python 3.12<br/>preview 或 nginx → bench_env.run.main"]
    AW <--> A["EnvironmentInteractingAgent"]
    MW <--> C["文件加载 MCPAgent"]
    MG <--> G["注册 http_agent<br/>官方串行、并行、分片"]
    A & C & G <--> HTTP["AgentClient<br/>reset、act、close"]
    AW --> RA["原生检查点与 process_episodes"]
    MW --> RM["原生轨迹、逐题分数和 ALL 报告"]
    MG --> RG["原生 meta、results、summary"]
    RA & RM & RG --> R["核对任务和试次<br/>保存 summary.json"]
  end
  S -->|CLI| E
  HTTP <-->|HTTP JSON| H
```

### 固定版本与默认条件

| 基准 | 官方入口与版本 | 默认范围 | 分数来源 |
|---|---|---|---|
| [AndroidWorld](https://github.com/google-research/android_world/tree/55ddaf5edc6f6c25673aed343907d5b9dca66f84) | `suite_utils.run` · `55ddaf5` | android_world，种子 30，每模板 1 组，共 116 题 | 原生 `process_episodes` 的模板平均成功率，保留部分奖励 |
| [MobileWorld](https://github.com/Tongyi-MAI/MobileWorld/tree/037938836d96cde6923da7052f1b529e2e5eb451) | `mw eval` · `0379388` | GUI 117 题，两个扩展开关都启用时 201 题，50 轮，步间等待 3 秒，1 台设备 | 子集保留逐题得分，只有 ALL 读取官方总报告 |
| [MobileGym](https://github.com/Purewhiter/mobilegym/tree/5fbd3f34be0e9780ae4b1e9d5089963ddbd05d38) | `bench_env.run.main` · `5fbd3f3` | test 256 题，种子 42，sim、grounded、auto，默认 128 并发、16 进程、16 浏览器 | 原生 `results.jsonl` 和 `summary.json`，步数按官方难度设置 |

评测保留各自的初始化、动作执行、任务步数、结束条件、重试、判分和原生续跑规则。适配器只负责实现官方允许的自定义 Agent 与运行环境。固定种子、并发、模型和任务子集都是实验条件，报告分数时要一并说明。重新选择上游版本时更新子模块指针、重新安装并复核题单和接口。评测前会拒绝偏离 Git 子模块记录的版本及工作树变更。

## 按需安装

需要 Linux x86_64、Git、Bash、uv 和 Python 3。通过 Git 克隆主仓库，保留 `.git` 和 `.gitmodules`。安装命令按需初始化子模块，只有使用三套基准时才需要安装全部依赖。每套解释器相互隔离。

```bash
cd MobileBench-Eval
bash scripts/setup.sh mobilegym
bash scripts/check_env.sh mobilegym
# 另外两套按需要执行
bash scripts/setup.sh mobileworld
bash scripts/setup.sh androidworld
bash scripts/check_env.sh all
git submodule status
```

- **MobileGym** 需要 Node.js 22、npm、curl、tar、OpenSSL 和 Chromium 系统依赖。脚本校验官方数据压缩包，解压到 `data/mobilegym-data/`，在子模块中建立相对链接，安装 Playwright 和构建前端。系统 nginx 缺少 HTTP/2、SSL 或版本低于 1.25.1 时，会在 `cache/nginx/` 编译，需 C 编译器、make、PCRE2、zlib 和 OpenSSL 开发库。小规模使用官方 preview，并发超过 8 使用官方 nginx 网关和单独的 PID 文件，部署配置只监听本机。默认端口 14180，高并发还使用 14181。
- **MobileWorld** 需要 KVM、可用 Docker 守护进程及足够的 Docker 存储空间。安装时若指定镜像不存在就拉取。官方容器使用特权模式和嵌套 Docker，请仅在获授权、可信的隔离主机使用可信镜像。每次运行用唯一名称启动一个容器，挂载固定的官方 `src`。部署脚本只将 Docker 端口绑定为回环地址，退出时按容器 ID 清理。可将 `mobileworld_image` 设为已验证的镜像摘要。默认标签为官方 latest，运行时另存实际镜像 ID，续跑核对 ID。MCP 和用户模拟需要分别配置密钥，参见下文。
- **AndroidWorld** 需要 KVM、JDK 17、curl、unzip、adb 和专用的 Pixel 6 API 33 Google APIs x86_64 AVD。安装脚本下载命令行工具，运行 Google 的 SDK 安装向导，由使用者阅读和决定是否接受许可。新建 AVD 后调用一次官方初始化，失败可重跑安装脚本。已有 AVD 默认视为已初始化，只有自备的全新专用 AVD 才需另跑 `python3 evaluate.py androidworld --setup`。评测会改变设备数据，禁止使用个人设备。默认使用控制台 5554、adb 5555、gRPC 8554。

任一安装会准备启动器，也可单独执行 `bash scripts/setup.sh launcher`。如果机器上有多个 uv 版本，用 `UV_BIN` 指定路径。各基准的安装和检查互不依赖。复制 `configs/local.example.yaml` 为 `configs/local.yaml` 后按需覆盖本机设备、端口和路径。相对路径按本仓库根目录解析。不要复制他人的虚拟环境、密钥、缓存和运行结果。

AndroidWorld 的应用缓存和临时文件位于 `<avd_home>/tmp/`。AndroidEnv 1.2.3 在每次启动时另行请求[官方无障碍服务 APK](https://storage.googleapis.com/android_env-tasks/2024.05.13-accessibility_forwarder.apk)。网络不稳定时，可将该原始文件保存至 `<avd_home>/2024.05.13-accessibility_forwarder.apk`，默认目录为 `cache/androidworld/`。独立评测进程只对该地址的 GET 请求使用经 SHA-256 校验的原文件，仍由 AndroidEnv 安装。缺少该文件时使用原下载流程，校验失败则停止。该文件不包含在 Git 仓库中。

API 33 冷启动后可能丢失 AndroidWorld 的 `/data/data/android_world/snapshots`。首次初始化会在专用模拟器的 `/data/local/mobilebench/snapshots` 保存官方应用快照的副本。后续启动仅在原目录消失时恢复该副本，核对全部应用目录后才进入官方评测。若自备 AVD 缺少初始快照，请先确认它是可重置的专用设备，再运行 `python3 evaluate.py androidworld --setup`。若出现 `Failed to automatically setup app`，按官方提示检查应用的首次启动界面，详见[验证记录](docs/verification.md)。

## 先跑一题

终端一启动本机自检策略。该策略始终返回 `COMPLETE`，用来验证连通性和判分，结果不能作为模型成绩。

```bash
python3 examples/mock_agent.py --port 18000
```

终端二运行检查。命令中的 `--dry-run` 只输出计划，不加载模型或启动模拟器。实际运行前会请求 `GET /health`。

```bash
python3 evaluate.py mobilegym --dry-run
python3 evaluate.py mobilegym --agent-url http://127.0.0.1:18000 \
  --agent-name smoke --task clock.ToggleAlarm --parallel 1 --output runs/example
python3 evaluate.py mobilegym --agent-url http://127.0.0.1:18000 \
  --agent-name smoke --task clock.ToggleAlarm --parallel 1 --resume runs/example
```

## 接入自己的策略

项目方单独启动策略服务，详见 [HTTP 契约与动作表](docs/http.md)。单模型可直接使用 `examples/openai_agent.py`，设置 `MODEL` 和 `OPENAI_BASE_URL`（包括 `/v1`），按需从环境读取 `OPENAI_API_KEY`。多 Agent 在服务内部按会话维护状态，评测端不需要依赖模型框架。请确认有权将任务截图发送给配置的策略与模型端点。

```bash
python3 examples/openai_agent.py --port 18000
# 在另一个终端执行所需基准
opts=(--agent-url http://127.0.0.1:18000 --agent-name my-policy --agent-revision v1)
python3 evaluate.py androidworld "${opts[@]}" --task OpenAppTaskEval
python3 evaluate.py mobileworld "${opts[@]}" --task ChangeWallpaperTask
python3 evaluate.py mobilegym "${opts[@]}" --split test --parallel 4 --processes 1 --browsers 1
```

省略 `--task` 会评测完整选定范围。多个子任务用多次 `--task`。MobileGym 支持官方 `--split` 名称、用 `+` 合并的名称、任务列表文件以及 `--sample-n`、`--sample-seed` 和 `--repeat-n`。多实例数量由官方任务工厂确定，非参数化任务可能只有一个实例。并发设置需与模型服务和主机可用资源匹配。

MobileWorld 默认关闭工具和模拟用户。复制 `configs/mobileworld.env.example` 到 `configs/mobileworld.env`，仅填写需要的字段，限制文件读取权限。也可用同名环境变量。按需加入 `--enable_mcp` 和 `--enable_user_interaction`。工具使用 DASHSCOPE_API_KEY、MODELSCOPE_API_KEY，用户模拟使用 USER_AGENT_API_KEY、USER_AGENT_BASE_URL、USER_AGENT_MODEL。凭据不写入运行计划。切换赛道会改变可选题单，请用 `--dry-run` 再次确认。

## 验收与续跑

默认输出到 `runs/<benchmark>/<run_id>/`。也可用 `--output DIR` 指定新目录。每个基准在同一检出目录同时只运行一轮，单轮内由官方 runner 并行。前台 Ctrl+C 触发所属进程清理。独立启动的 HTTP 策略由项目方负责关闭。

| 文件 | 用途 |
|---|---|
| `run.json` | 上游版本、策略名与版本、任务、预计试次、有效参数和本机路径 |
| `console.log` | 当前执行及后续恢复的日志 |
| `native/` | 原生记录，核验和恢复时请保留原目录 |
| `observed.json` | AndroidWorld 官方聚合结果和检查点摘要 |
| `mobileworld-image.txt` | MobileWorld 实际 Docker 镜像 ID |
| `summary.json` | `episodes`、`expected_episodes`、`complete`、`error` 和官方 `success_rate` |

先核对 `complete=true`、`episodes=expected_episodes`、`error=0` 和官方原始结果，再使用成绩。MobileWorld 子集官方没有整体成功率，因此为 `null`。MobileGym 有错误时官方统计会排除这些样本，目录记录完整也不代表可以报告全量分数。应保留这轮证据并排查错误后重新评测。

中断后保留原参数并将 `--output DIR` 换成 `--resume DIR`。完成的运行只读校验，不需要启动策略。部分完成的运行按官方逻辑恢复。请提供唯一的 `--agent-revision` 标识权重、提示词和策略代码。无版本时恢复未完成任务需使用相同策略地址。不要混用不同版本的结果，也不要加载不可信的 AndroidWorld 检查点。

```bash
.envs/launcher/bin/python -m pytest -q tests
# 每次只指定一套。需要真实设备、脚本化策略，不需要 GPU 权重
MOBILEBENCH_DEVICE=mobilegym .envs/launcher/bin/python -m pytest -q tests/test_devices.py
MOBILEBENCH_DEVICE=mobileworld .envs/launcher/bin/python -m pytest -q tests/test_devices.py
MOBILEBENCH_DEVICE=androidworld .envs/launcher/bin/python -m pytest -q tests/test_devices.py
```

设备验收根据这里固定的镜像、任务指令与种子选择预设动作。若上游 UI 变化，需要核对截图和原始结果。项目复用时从本仓库的 Git 地址克隆，或参考 [交接与验证记录](docs/verification.md)。
