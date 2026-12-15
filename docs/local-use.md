# 同一台机器上复用已安装的评测

同门可以在自己的项目里保留模型、框架和提示词。每次实验需要一个项目方 HTTP 策略进程和一个评测进程。模型与评测可以使用不同的 Python 环境。

| 当前条件 | 谁运行策略 | 谁运行评测 |
|---|---|---|
| 已在安装评测的 Linux 账号下工作 | 项目自己的模型环境 | 在项目目录调用现有评测仓库 |
| 各用自己的 Linux 账号，共用主机网络 | 同门用自己的账号启动策略 | 仓库维护者从原账号启动评测，指定同门的端口 |
| 各账号需要独立调度、独立保管结果 | 各自启动 | 分别克隆并配置私有目录和专用 AVD，见[安装说明](../README.md) |

## 从任意项目运行

以下示例使用实验室当前路径。换机器时只需替换 `MOBILEBENCH_ROOT`。在同一网络命名空间使用回环地址。容器网络隔离时，先确认评测进程能够访问策略。不要把无鉴权的示例服务暴露到公网。

**第一步**　在策略端的终端启动服务。首次自检可用以下命令。

```bash
python3 /nvme1/yzl/MobileBench-Eval/examples/mock_agent.py --port 18391
```

该示例总是声明任务已完成，不使用 GPU。正式评测时换成[自己的策略服务](http.md)。`--agent-url` 应指向支持 `/health`、`/reset`、`/act`、`/close` 的策略，只有 `/v1/chat/completions` 的模型服务可用 [openai_agent.py](../examples/openai_agent.py) 转接。不同实验各用一个空闲端口。

**第二步**　在执行评测的账号下，进入自己的项目或其他可写目录，执行以下 Bash 命令。

```bash
export MOBILEBENCH_ROOT=/nvme1/yzl/MobileBench-Eval
B="$MOBILEBENCH_ROOT"
run_eval=("$B/.envs/launcher/bin/python" -B "$B/evaluate.py")
policy=(--agent-url http://127.0.0.1:18391 --agent-name lab-policy --agent-revision smoke)
umask 077
curl -fsS http://127.0.0.1:18391/health
"${run_eval[@]}" mobilegym --dry-run
"${run_eval[@]}" mobilegym "${policy[@]}" --parallel 1 --task clock.ToggleAlarm \
    --output "$PWD/results/check"
cat "$PWD/results/check/summary.json"
```

不需要切换当前项目的 Python 或重新安装。使用自检策略时，这题应得到 0 分、0 个执行错误。每次新实验选一个新目录。换正式策略后，给 `--agent-name` 和 `--agent-revision` 填写实际策略名及可复现的版本。

**第三步**　按需使用同一套变量选择其他基准，或复核原结果。本机已为 AndroidWorld 准备好专用 AVD 和官方 APK 缓存，无需重复运行 `--setup`。

```bash
"${run_eval[@]}" androidworld "${policy[@]}" --task OpenAppTaskEval \
    --output "$PWD/results/aw-check"
"${run_eval[@]}" mobileworld "${policy[@]}" --task ChangeWallpaperTask \
    --output "$PWD/results/mw-check"
cat "$PWD/results/mw-check/native/ChangeWallpaperTask/result.txt"
"${run_eval[@]}" mobilegym "${policy[@]}" --parallel 1 --task clock.ToggleAlarm \
    --resume "$PWD/results/check"
```

在各自的 `summary.json` 里核对 `complete=true`、`episodes=expected_episodes` 和 `error=0`。MobileWorld 只在全量时汇总成功率，单题时 `success_rate` 为 `null`，分数和原因见上面的 `result.txt`。AndroidWorld 逐题分数见 `observed.json`。已完成的实验可在关闭策略后用原参数加 `--resume` 复核。

去掉 `--task` 后评测全部选定任务。先预览，再按主机和模型容量选择 MobileGym 的并发。注意其默认是 128。要测试本机依赖，可运行 `bash "$B/scripts/check_env.sh" all`，或将 `all` 换成单个基准名。

## 使用约定

- 同一份检出目录内，同一个基准一次只允许一轮。MobileGym 单轮内可以并行。AndroidWorld 共用可写的模拟器，避免多人同时启动它或手工操作它。
- 每位使用者单独选择策略端口、输出目录和版本号。MobileGym 默认使用 14180 和 14181，AndroidWorld 默认使用 5554、5555 和 8554。模拟器 gRPC 控制端口限制在回环地址，允许 AndroidEnv 在本机读取状态与截图、发送按键和触摸动作。同一主机的其他进程也能调用这些方法。MobileWorld 由官方工具分配端口并启动特权容器。
- 评测账号须能使用设备。AndroidWorld 需要 KVM，MobileWorld 需要 KVM 和受信任的 Docker 环境。共用主机网络时，回环地址上的服务对本机其他进程也可能可见。仅接入可信策略。
- 不同账号直接执行原目录常会遇到 Git 属主检查、缓存和加锁权限。指定 `--output` 只改变结果目录。不要共享密码、放开整个仓库的写权限或关闭 Git 属主检查。需要独立运行时可复用同一 Docker 守护进程已有的可信镜像，虚拟环境、可写缓存与 AVD 各自管理。
- 维护者代跑时在自己控制的目录写入结果，经双方确认后再交接轨迹。轨迹里可能有截图、指令和回复。同一账号内的进程之间没有文件访问隔离。
- 使用 MACU 时设置同一个 `MOBILEBENCH_ROOT`，从 MACU 项目执行 `bash scripts/evaluate.sh configs/evaluation/macu_cuda.yaml --benchmark mobilegym --dry-run`。该入口自行启动策略，无需额外启动上述自检策略。
