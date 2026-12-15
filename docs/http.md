# 策略服务 HTTP 契约

每轮评测指定一个 `--agent-url`。单模型和多 Agent 都使用同一套接口，内部如何调模型、管理记忆和分工由策略实现。请使用可信网络。示例服务只绑定本机，无鉴权，不应直接对外开放。评测端不接受含用户名、口令、查询串或片段的 URL。

## 一次任务

| 请求 | 策略服务行为 | 返回 |
|---|---|---|
| `GET /health` | 检查服务是否就绪 | HTTP 200 与 `{"ok":true}` |
| `POST /reset` | 按全新的 `session_id` 建立任务上下文 | HTTP 200 与 `{}` |
| `POST /act` | 根据本次截图和当前会话状态决策 | HTTP 200 与一个平铺的动作对象 |
| `POST /close` | 释放该会话，允许重复关闭 | HTTP 200 与 `{}` |

请求和返回为 JSON。一个会话内按顺序发送，多会话可并行、交错到达。服务应按会话独立存放模型历史，校验步号，提供空闲会话过期机制。若服务启用多个进程，需共享会话状态或按会话路由。每次请求可以使用新 TCP 连接。

```mermaid
sequenceDiagram
    participant R as 官方 runner
    participant A as HTTP Agent
    participant P as 策略服务
    participant D as 官方环境
    R->>D: 初始化任务
    R->>A: 设置任务目标
    A->>P: POST /reset
    loop 直到原生结束条件
        D-->>A: 截图及允许的反馈
        A->>P: POST /act
        P-->>A: 一个动作
        A->>R: 转为原生动作
        R->>D: 按官方规则执行
    end
    R->>D: 官方评分与清理
    A->>P: POST /close
```

AndroidWorld 在首次 `step` 时获取实际目标，Agent 直接调用环境执行动作。各官方 runner 在下一个任务开始、任务完成或关闭时回收会话。

### 建立会话

```json
{
  "session_id": "c28ff7db72044aee91e5bfa31a949d16",
  "benchmark": "mobileworld",
  "instruction": "Open the gallery.",
  "max_steps": 50,
  "tools": [],
  "allow_user_interaction": false
}
```

`benchmark` 可为 `androidworld`、`mobileworld` 或 `mobilegym`。仅当官方回调有明确步数上限时才有 `max_steps`，MobileGym 不传该字段。任务动态提供的 `tools` 和 `allow_user_interaction` 决定当次能力，不能仅根据整场开关推断。

### 决策

```json
{
  "session_id": "c28ff7db72044aee91e5bfa31a949d16",
  "step": 1,
  "screenshot": "data:image/png;base64,...",
  "feedback": {}
}
```

`step` 从 1 递增。截图是 PNG 或 JPEG 的 Base64 data URI。MobileWorld 可在下一次回调中返回 `feedback.tool_call` 或 `feedback.ask_user_response`。其余情况为 `{}`。评测不传任务 ID、隐藏页面路由、数据库、文件路径、可访问性树、评分逻辑、标准答案或历史轨迹。

### 动作

只返回一个对象，例如 `{"action":"CLICK","point":[500,250]}`。所有坐标按当前截图归一化到 0 至 1000，左上角为原点。示例中的数值都是数字，不是字符串。

| 动作 | 字段和行为 |
|---|---|
| `CLICK`、`LONG_PRESS`、`DOUBLE_TAP` | `point: [x,y]` |
| `SWIPE` | `point1` 为手指起点，`point2` 为终点。AndroidWorld 映射为反向页面 scroll，MobileWorld 映射为同向 swipe，MobileGym 传原始起止点 |
| `DRAG` | 使用起止点，仅 MobileWorld 和 MobileGym |
| `TYPE` | `value` 为非空文本。AndroidWorld 和 MobileGym 可附加 `point` 和 `clear`。MobileWorld 先用 CLICK 聚焦 |
| `AWAKE` | `value` 为应用名称或该基准使用的应用 ID |
| `BACK`、`HOME`、`ENTER`、`WAIT` | Android 采用原生时长，MobileGym 的 WAIT 可传 `value` 秒 |
| `RECENT`、`NOOP` | 仅 MobileGym |
| `ANSWER` | `value` 为文本答案。AndroidWorld 按 answer 后单独 status 的规则占用下一步完成，MobileWorld 由官方回调结束，MobileGym 保持原生语义，grounded 题须按题面操作答题界面 |
| `MCP` | 仅 MobileWorld。`action_name` 必须在当题工具中，`action_json` 是参数对象 |
| `ASK_USER` | 仅 MobileWorld 且当题允许，`value` 是问题文本 |
| `COMPLETE`、`ABORT` | 检查目标已完成或主动放弃。MobileGym 可传 `return` 或 `value`。任务得分始终由官方判定 |

### 释放会话

```json
{"session_id":"c28ff7db72044aee91e5bfa31a949d16"}
```

### 异常与超时

模型服务故障返回非 2xx，避免在响应中包含凭据。策略主动放弃应返回 `ABORT`。传输层不会自行重试一次动作。官方 runner 仍可能按自己的规则重新尝试整个任务。默认 `/act` 超时为 300 秒，使用 `MOBILEBENCH_AGENT_TIMEOUT` 调整。若策略内部有规划与执行两次调用，需覆盖整个回合。超时设置不改变官方任务步数。

最小服务见 [mock_agent.py](../examples/mock_agent.py)。[openai_agent.py](../examples/openai_agent.py) 演示如何用单个支持图像的聊天端点返回 JSON。生产策略可沿用接口，独立管理并发、限流和模型日志。
