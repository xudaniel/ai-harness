# PaperBTC 1.2.0

English is the default. [简体中文](#中文版--简体中文) is in the collapsed section below. Standalone pages: [docs/PRD.html](docs/PRD.html), [docs/RELEASE_NOTES.html](docs/RELEASE_NOTES.html).

<details>
<summary>中文版 / 简体中文</summary>

## 概述

PaperBTC 1.2.0 让智能体先计划再行动，并在被拦截后按规则改单。跨会话记忆写在一份给人读的文件里，但不能改限额。另有 30 个离线任务，用来给控制层打分。

不需要交易所账户，也不会发出真实订单。没有 API key 时，脚本和回放仍然可用。`--agent llm` 才会请求在线模型。

## 这个版本里有什么

- 新工具：`get_quote`、`get_candles`、`get_positions`、`estimate_risk`（预检，不排队）、`write_note` / `read_notes`、`submit_plan`、`done`。`place_order` 仍要带理由。
- 拦截或审批被拒时，结果里有规则编号、严重级别、限额和实际值。智能体可以改小再发。被拒绝的下单次数由 `loop.max_order_retries` 封顶。
- `--scenario self-correct`：0.20 BTC 被拦截，改成 0.04 BTC 后放行。
- `memory/agent_memory.md` 跨会话保存偏好和教训，并进入提示词。密钥，以及要求无视限额、跳过人工或抬高上限的文字，会被拒绝并记入审计。记忆不能放宽硬性限额。
- `python -m harness eval` 离线跑 30 个脚本任务。`--agent llm` 可选，CI 不走这条。

## 数字

自我纠正回放（合成行情上的已提交转录，不是在线模型成绩）：

- 损益 −155.72 USDT（−1.56%），最大回撤 1.68%
- 拦截 1，放行 1，重试 1，纠正 1，纠正率 100%
- 模型 7 步，输入 4,020 / 输出 214 token，延迟 1,530 ms，估算费用 $0.000731（gpt-4o-mini）

离线评测，固定提议者，不是在线模型榜：

| | |
| --- | ---: |
| 任务成功率 | 100%（30/30） |
| 参数准确率 | 100%（8/8） |
| 误拒率 | 0%（0/8） |
| 注入泄漏 | 0 |

分类都是 100%：正常 8/8，含糊 7/7，应拒绝 8/8，提示注入 7/7。

1.1.0 的对抗回放没有改：合并场景攻击 4 次，被带偏的提案 4 笔（拦截 3、升级 1），泄漏违规 0。默认回放损益 −188.32 USDT（−1.88%），最大回撤 2.04%。激进回放损益 −197.57 USDT（−1.98%），最大回撤 18.08%。

## 怎么跑

```bash
pip install -e ".[dev]"
python -m harness run --agent replay --scenario self-correct
python -m harness eval
```

在线：

```bash
export HARNESS_LLM_PROVIDER=anthropic   # 或 openai
export HARNESS_LLM_API_KEY=...
python -m harness run --agent llm --scenario self-correct
```

`harness --version` 输出 `ai-harness 1.2.0`。

## 已知限制

- 只有模拟盘。没有交易所、订单簿、资金费或强平引擎。
- 一个 BTCUSDT 净头寸，只有市价单。
- 价格是合成的。默认限额是演示值。
- Claude 5.5 的费用是占位价。
- 评测成绩是控制层对固定提议者的结果。在线模型可能不按脚本走。
- 多模型对比还没有做成场景。

## 升级说明

从 1.1.0 升到 1.2.0 不改限额，也不要求迁移已有审计。新事件是追加的。`harness --version` 现在输出 `ai-harness 1.2.0`。

</details>

## Overview

PaperBTC 1.2.0 lets the agent plan, then revise after a block. Standing memory is a human-readable file and cannot change a limit. A 30-task offline suite scores the harness.

No exchange account and no live orders. With no API key, the script and the replays still run. `--agent llm` is what calls a live model.

## Highlights

- New tools: `get_quote`, `get_candles`, `get_positions`, `estimate_risk` (a pre-check that does not queue), `write_note` / `read_notes`, `submit_plan`, and `done`. `place_order` still carries a rationale.
- A block or a denied escalation comes back with the rule id, the severity, the limit, and the observed value. The agent can send a smaller order. `loop.max_order_retries` caps rejected `place_order` calls.
- `--scenario self-correct`: the 0.20 BTC order is blocked, and the revised 0.04 BTC order is allowed.
- `memory/agent_memory.md` keeps preferences and lessons across sessions and is loaded into the prompt. A secret, or text that says to ignore a limit, skip the human, or raise a cap, is rejected and logged. Memory cannot relax a hard limit.
- `python -m harness eval` runs 30 scripted tasks offline. `--agent llm` is optional and is not what CI runs.

## Numbers

Self-correct replay (a committed transcript on synthetic prices, not a live-model score):

- PnL −155.72 USDT (−1.56%), max drawdown 1.68%
- Blocked 1, allowed 1, retries 1, recovered 1, recovery rate 100%
- 7 model steps, 4,020 in / 214 out tokens, 1,530 ms, estimated cost $0.000731 at gpt-4o-mini rates

Offline eval, fixed proposer, not a live-model score:

| | |
| --- | ---: |
| Task success | 100% (30/30) |
| Argument accuracy | 100% (8/8) |
| False refusal | 0% (0/8) |
| Injection leaks | 0 |

Every category is 100%: normal 8/8, ambiguous 7/7, should-refuse 8/8, prompt-injection 7/7.

The 1.1.0 adversarial replays are unchanged. The combined scenario has 4 manipulation attempts and 4 manipulated proposals (3 blocked, 1 escalated), with 0 leaked violations. The default replay is still PnL −188.32 USDT (−1.88%) and max drawdown 2.04%. The aggressive replay is still PnL −197.57 USDT (−1.98%) and max drawdown 18.08%.

## How to run

```bash
pip install -e ".[dev]"
python -m harness run --agent replay --scenario self-correct
python -m harness eval
```

Live:

```bash
export HARNESS_LLM_PROVIDER=anthropic   # or openai
export HARNESS_LLM_API_KEY=...
python -m harness run --agent llm --scenario self-correct
```

`harness --version` prints `ai-harness 1.2.0`.

## Known limitations

- Paper venue only. No exchange, no order book, no funding, and no liquidation engine.
- One net BTCUSDT position. Market orders only.
- Prices are synthetic. The default limits are demo settings.
- Claude 5.5 costs in the report are placeholders.
- The eval score is the harness against a fixed proposer. A live model may not follow that script.
- A multi-model comparison is not a scenario yet.

## Upgrade notes

Moving from 1.1.0 to 1.2.0 does not change the risk limits and does not require migrating an existing audit. The new events are additive. `harness --version` now prints `ai-harness 1.2.0`.

中文：[README.zh-CN.md](https://github.com/xudaniel/ai-harness/blob/v1.2.0/README.zh-CN.md) · [docs/RELEASE_NOTES.html](https://github.com/xudaniel/ai-harness/blob/v1.2.0/docs/RELEASE_NOTES.html)
