# 会员空间平台 · 模型网关：上游超时与重试策略

本仓库对应工单 **S5-GW-017 / pid 2129**，交付 **RetryPolicy**：可重试错误分类、
指数退避加全抖动、路由级总时限贯穿所有尝试。

核心能力：

1. **错误分类**：把上游失败分成可重试与不可重试两档，逐条对应需求清单；
2. **指数退避 + 全抖动**：等待 = rand(0, min(4 秒, 500 毫秒 × 2ⁿ))，随机源可注入；
3. **总时限贯穿所有尝试**：路由的 `timeout_ms` 是整条调用链的截止时刻，不是每次尝试重新计时；
4. **可注入时钟**：当前时刻与等待都走 `Clock` 接口，单元测试不真实等待；
5. **调用日志**：每次尝试一条记录，`attempt_no` 从 1 递增，同一逻辑请求复用同一个 `request_id`。

不包含：模型推理与计费、备用厂商切换编排（仅提供判定信号）、厂商账号申请与备案。

## 一、它解决什么问题

模型网关在调用上游厂商时有三类高频事故：

1. **把不该重试的错误重试了**：400（参数错）、401/403（鉴权错）、内容过滤、上下文超长，
   重试多少次都是同样的结果，只是白白放大流量与时延；
2. **该重试的错误没有重试**：503、连接超时这类瞬时故障一次就失败，用户体验与成本双输；
3. **重试把总时限撑穿**：每次尝试都按完整超时算，链路总耗时可能是路由 `timeout_ms` 的好几倍，
   上游看到的是一堆本不该发出的重复请求。

这道工单给出的口径是：**分类 → 决定是否重试 → 按指数退避加全抖动等待 → 用同一个
`request_id` 记 `attempt_no` → 剩余不足 1 秒就收手并对外 504 `UPSTREAM_TIMEOUT`**。
仓库把这条链路做成可单测的纯逻辑，厂商 SDK 与网络调用全部在边界之外。

## 二、目录结构

```text
app/gateway/
  backoff.py        RetryPolicy：重试次数、指数退避 + 全抖动、Retry-After 上限
  classification.py 错误分类：可重试 / 不可重试判定与 Retry-After 解析
  clock.py          Clock 接口、SystemClock（真实）、ManualClock（测试用虚拟时钟）
  errors.py         上游错误类型与错误分类枚举
  executor.py       RetryExecutor：总时限贯穿所有尝试、退避重试、调用日志
  call_log.py       AttemptRecord / CallLog / JsonlCallLogWriter
  routes.py         功能路由参数（timeout_ms、max_retries 等）与配置文件读取
  settings.py       运行参数，只从环境变量读取
  api.py            FastAPI 接入层
  app.py            应用装配
  upstream.py       上游 HTTP 响应与异常的翻译
config/
  gateway_routes.yaml  功能路由的重试与超时参数（只含参数）
tests/                四条验收标准的直接用例 + 退避、分类、总时限补充用例
docs/checks/          真实测试输出与机读状态表
scripts/              生成测试证据的脚本
```

## 三、环境变量

配置与密钥只从环境变量读取，仓库里不出现任何地址、口令或密钥。

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `GW_ROUTES_CONFIG` | 否 | 路由配置文件路径，默认 `config/gateway_routes.yaml` |
| `GW_UPSTREAM_CONNECT_TIMEOUT_MS` | 否 | 连接上游的超时毫秒数，默认 `5000` |
| `GW_CALL_LOG_PATH` | 否 | 调用日志落盘路径；不设则只留在内存里 |
| `GW_API_TOKEN` | 否 | 接入层令牌；本仓库不实现鉴权中间件，变量仅预留 |

上游厂商的接口地址与密钥由调用方在自己的部署环境里注入，
本仓库的 `app/gateway/upstream.py` 只做「响应 / 异常 → 本模块错误类型」的翻译，不含任何地址。

## 四、安装与运行

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

跑测试（不需要任何外部服务，也不需要数据库）：

```bash
python -m pytest -v
```

预期输出末尾：

```text
53 passed in 1.42s
```

生成一次性的测试证据（测试输出 + 机读状态表）：

```bash
python scripts/collect_evidence.py
```

脚本会在 `docs/checks/` 下生成 `pytest-output.txt`、`ac-states.log` 与 `demo-scenarios.log`。

启动服务（接入层需要调用方注入上游实现）：

```bash
python -m uvicorn gateway.app:app --port 8000
```

## 五、错误分类表

这张表是需求明确要求的交付物（README 内），与 `app/gateway/classification.py` 的常量逐条对应。

| 分类项 | 触发条件 | 可重试 | 处理方式 | 对外错误码 |
| --- | --- | --- | --- | --- |
| 连接超时 | 建连阶段超时（`ConnectTimeoutError`） | 是 | 退避后重试 | `UPSTREAM_CONNECT_TIMEOUT` |
| 非流式读超时 | 读取响应体超时（`ReadTimeoutError`） | 是 | 退避后重试 | `UPSTREAM_READ_TIMEOUT` |
| HTTP 429 | 限流，响应带 `Retry-After` | 是 | 按 `Retry-After` 等待；**最多等 10 秒**，超过则转备用厂商 | `UPSTREAM_RETRY_AFTER_EXCEEDED` |
| HTTP 500 | 上游内部错误 | 是 | 退避后重试 | `UPSTREAM_ERROR` |
| HTTP 502 | 上游网关错误 | 是 | 退避后重试 | `UPSTREAM_ERROR` |
| HTTP 503 | 上游暂不可用 | 是 | 退避后重试 | `UPSTREAM_ERROR` |
| HTTP 504 | 上游网关超时 | 是 | 退避后重试 | `UPSTREAM_ERROR` |
| HTTP 400 | 请求本身有问题 | 否 | 立即失败，不重试 | `UPSTREAM_ERROR` |
| HTTP 401 | 鉴权失败 | 否 | 立即失败，不重试 | `UPSTREAM_ERROR` |
| HTTP 403 | 无权访问 | 否 | 立即失败，不重试 | `UPSTREAM_ERROR` |
| `CONTENT_FILTERED` | 命中上游内容安全过滤 | 否 | 立即失败，不重试 | `CONTENT_FILTERED` |
| 上下文超长 | 上下文超出上游允许长度 | 否 | 立即失败，不重试 | `CONTEXT_LENGTH_EXCEEDED` |
| 路由总时限耗尽 | 剩余时限不足 1 秒 | 否 | 不再发起重试，直接返回 504 | `UPSTREAM_TIMEOUT` |

补充口径：

- **未识别的错误按不可重试处理**。盲目重试未知错误会放大故障，日志里会写明归类理由。
- 厂商把内容过滤与上下文超长放在响应体的业务码里（而不是状态码）时，
  `CONTENT_FILTERED` 与 `CONTEXT_LENGTH_EXCEEDED` 同样落在不可重试一档；
  识别用的业务码清单见 `app/gateway/classification.py` 的 `CONTENT_FILTERED_CODES`、
  `CONTEXT_LENGTH_CODES`。
- `Retry-After` 支持秒数与 HTTP-date 两种形式，解析失败时回落到默认退避计算。

## 六、重试参数

参数从功能路由读取（`config/gateway_routes.yaml`），路由未覆盖的项回落到需求默认值：

| 参数 | 默认值 | 含义 |
| --- | --- | --- |
| `max_retries` | `2` | 重试次数，不含首次尝试；总尝试数 = `max_retries + 1` = 3 |
| `base_interval` | `500` 毫秒 | 退避基础间隔 |
| `max_interval` | `4` 秒 | 单次间隔上限 |
| `max_retry_after` | `10` 秒 | 429 的 `Retry-After` 等待上限，超过转备用厂商 |
| `min_remaining_budget` | `1` 秒 | 剩余时限低于此值不再重试 |
| 路由 `timeout_ms` | 各路由自定 | 整条调用链的总时限 |

退避公式（全抖动）：

```text
第 n 次重试（n 从 0 开始）的等待上限 = min(4 秒, 500 毫秒 × 2ⁿ)
实际等待 = rand(0, 上限)          # 全抖动
```

上限序列为 0.5 秒、1 秒、2 秒、4 秒、4 秒……，实际等待在 `[0, 上限]` 区间内均匀取值。
随机源通过 `RetryPolicy.random_source` 注入，测试里可以固定成常数从而断言精确等待值。

429 的 `Retry-After` 与退避取**较大者**：例如 `Retry-After: 3` 秒而随机退避算出 0.2 秒，
则等待 3 秒。`Retry-After` 恰好 10 秒不算超限；超过 10 秒不再原地重试，
抛 `ProviderFallbackRequired`（`fallback_required=True`），由编排层转备用厂商。

## 七、总时限语义

路由 `timeout_ms` 的含义是**整条调用链的截止时刻**，在第一次尝试之前就固定下来：

```text
deadline = 发起时刻 + timeout_ms
第 n 次尝试时看到的剩余 = deadline − 当前时刻
```

判定顺序（`_decide`）：

1. 错误不可重试 → 立即抛出，不消耗剩余时限；
2. 429 且 `Retry-After` 超过 10 秒 → 转备用厂商；
3. **剩余不足 1 秒 → 不再发起重试，直接 504 `UPSTREAM_TIMEOUT`**；
4. 重试次数用尽 → 抛出最后一次的上游错误；
5. 否则按退避公式等待后重试。

还有一条保护：若这一轮等待结束后剩余时间将不足 1 秒，就**不睡这一觉**，直接 504，
避免把总时限睡穿。

## 八、可注入时钟

`app/gateway/clock.py` 定义 `Clock` 协议，两个方法：

```python
class Clock(Protocol):
    def now(self) -> float: ...
    async def sleep(self, seconds: float) -> None: ...
```

- `SystemClock`：生产用。`now()` 取系统时钟，`sleep()` 走 `asyncio.sleep`，**不阻塞事件循环**。
- `ManualClock`：测试用。`sleep()` 立刻返回，只把虚拟时间往前推，并把每次等待秒数记进
  `clock.sleeps`，因此可以断言「等了多久」与「剩余时限够不够」，**测试全程不真实等待**。

分类器里的 `Retry-After` 换算也接受参考时刻，HTTP-date 形式因此同样可测。

## 九、调用日志

每次尝试写一条 `AttemptRecord`：

| 字段 | 含义 |
| --- | --- |
| `request_id` | 逻辑请求标识，**同一次调用的所有尝试复用同一个值** |
| `attempt_no` | 尝试序号，从 1 递增 |
| `route` | 功能路由名 |
| `outcome` | `success` 或 `error` |
| `started_at` / `elapsed` | 尝试开始时刻与耗时（秒） |
| `status_code` | 上游 HTTP 状态码 |
| `error_kind` / `error_code` | 错误分类标识与对外错误码 |
| `retryable` | 该错误是否可重试 |
| `reason` | 分类理由（中文） |
| `wait_before` | 本次尝试之前等待的秒数 |
| `remaining_budget` | 本次尝试结束时剩余的总时限秒数 |

`CallLog` 是内存实现，供测试断言；`JsonlCallLogWriter` 按 JSON Lines 追加落盘，
路径由调用方从环境变量传入。生产环境把记录写进 `gw_call_logs` 表即可，
表结构遵循平台统一约定（`id` / `org_id` / `site_id` / `created_at` / `created_by` /
`updated_at` / `deleted_at` 软删除），由本单之外的数据层工单承接。

## 十、接入点

本单只做重试策略，与其他工单的接口用桩或 mock 先行，对接点如下：

| 对接点 | 期望形态 | 本仓库现状 |
| --- | --- | --- |
| 上游调用 | `async def call(ctx: AttemptContext) -> Any`，失败时抛异常 | 由调用方注入，接入层读 `app.state.upstream_call` |
| 上游响应翻译 | 把厂商 HTTP 状态码与业务码翻成本模块错误类型 | `app/gateway/upstream.py` 提供 `translate_status` / `translate_exception` |
| 路由参数 | 功能路由表，含 `timeout_ms` 与重试参数 | `config/gateway_routes.yaml` + `app/gateway/routes.py` |
| 调用日志落库 | 把 `AttemptRecord` 写入数据库表 | 本单提供 `CallLog` 与 `JsonlCallLogWriter`，落库由数据层工单承接 |
| 备用厂商切换 | 收到转备用厂商信号后切换厂商 | 本单只抛 `ProviderFallbackRequired`（`fallback_required=True`），切换逻辑在编排工单 |

接入层对外行为：

- 上游成功 → `200`，响应体带 `request_id` 与 `attempts`（本次调用的 `attempt_no` 序列）；
- 不可重试错误 → 按上游状态码透出（如 400、401、403），不重试；
- 可重试错误但次数用尽 → 抛出最后一次的上游错误；
- 剩余时限不足 1 秒 → `504`，错误码 `UPSTREAM_TIMEOUT`；
- 429 的 `Retry-After` 超过 10 秒 → `429`，响应体带 `fallback_required: true`。

## 十一、逐条验收

四条验收标准各有一个直接断言的单元测试，文件：`tests/test_acceptance_criteria.py`。

| 验收标准 | 用例 | 断言要点 |
| --- | --- | --- |
| 1. 依次返回 503、503、200 时调用成功，`attempt_no` 为 1、2、3 | `test_ac1_503_503_200_succeeds_with_attempt_no_1_2_3` | 结果为成功体；上游被调 3 次；`call_log.attempt_nos() == [1, 2, 3]`；三次 `request_id` 相同 |
| 2. 返回 400 时只调用 1 次 | `test_ac2_400_is_called_only_once` | 上游被调 1 次；`attempt_nos() == [1]`；无任何等待 |
| 3. 429 携带 `Retry-After: 3` 时等待不少于 3 秒 | `test_ac3_429_retry_after_3_waits_at_least_3_seconds` | `clock.sleeps == [3.0]` 且 `>= 3.0`；上游被调 2 次 |
| 4. 剩余不足 1 秒时不再重试并返回 504 `UPSTREAM_TIMEOUT` | `test_ac4_less_than_one_second_left_returns_504_without_new_call` | 抛 `UpstreamTimeoutError`；`http_status == 504`、`code == 'UPSTREAM_TIMEOUT'`；上游仍只被调 1 次 |

复现命令与真实输出见 `docs/checks/pytest-output.txt`；
机读状态表（验收标准 / 状态项 / 期望值 / 实测值 / 证据文件）见 `docs/checks/ac-states.log`。
四场景演示的真实输出（可注入时钟，无真实等待）见 `docs/checks/demo-scenarios.log`，可单独运行 `python scripts/demo_scenarios.py`。

配套的补充用例：

- `tests/test_backoff_policy.py`：默认参数、指数退避上限序列、全抖动取值区间、单次间隔上限 4 秒、
  `Retry-After` 超限判定、非法参数拒绝；
- `tests/test_error_classification.py`：错误分类表逐条断言、`Retry-After` 两种格式解析；
- `tests/test_retry_executor.py`：总时限贯穿所有尝试、退避用注入时钟、指数退避序列、
  重试次数用尽、`Retry-After` 超限转备用厂商、调用日志字段；
- `tests/test_deadline_semantics.py`：等待会把时限睡穿时不睡、截止时刻不因重试重置、
  剩余恰好 1 秒时仍允许重试；
- `tests/test_routes_and_api.py`：路由配置读取、路由未覆盖项回落默认值、接入层 404 与错误码。

## 十二、已知边界

- **流式响应不在本单范围**。需求写明「非流式读超时」可重试；流式响应的首字节超时与中途断流
  需要另一套语义（已产出的部分如何续传），由流式工单承接。本仓库的路由表里
  `streaming_chat` 标了 `streaming: true` 作为识别标记，重试语义与其它路由一致。
- **备用厂商切换只给信号不给实现**。`ProviderFallbackRequired` 表示「该转备用厂商了」，
  真正的切换顺序与厂商优先级属于编排工单。
- **调用日志落库不在本单范围**。本单给出记录结构与内存实现，数据库写入由数据层工单承接。
- **单次上游调用本身的超时**由调用方在发起请求时设置（`GW_UPSTREAM_CONNECT_TIMEOUT_MS` 给默认值）；
  本单的 `timeout_ms` 约束的是整条调用链，语义与单次调用超时不同，两者都要配。
- **错误分类表与代码常量需同步维护**：改了 `classification.py` 的常量清单，请一并改本文第五节。
