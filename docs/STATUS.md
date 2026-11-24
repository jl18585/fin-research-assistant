# 当前状态与接续方式

更新：2026-11-23 深夜（美东）。新会话从这里读起。

## 已有

- 仓库 `jl18585/fin-research-assistant`，开发分支 `dev`。最近一次完整实测的代码是 `6117b43`。
- V0 的检索以前部分在 GitHub Actions 上一条命令跑通：4 份真实文件（3 份 10-K PDF + 1 份 EDGAR 10-Q HTML）
  → 1294 块 → pgvector → 关键词 / 向量 / 混合检索评估。
- 固定流程（检索 → Haiku 5.5 → 验证器）与端到端评估脚本已写好、有测试。
- 报告：`reports/v0a-offline-ingest-and-keyword-retrieval.md`、`reports/v0b-html-vector-hybrid-pipeline.md`。
  V0 未验收，逐项状态在 V0b 报告第 2 节。
- 运行结果在 `ci-results` 分支的 `v0/` 目录，副本在 Drive `fin-research-assistant/results/`。

## 受阻

**生成环节没有任何真实结果。** 仓库 secret `ANTHROPIC_API_KEY` 不是有效密钥：长度 31，不以 `sk-ant-` 开头，
接口返回 401。需要负责人更换。

## 怎么跑

- 完整运行：改 `runs/v0/request.json` 并推到 `dev`，或在 Actions 页面手动运行 `v0-run`（手动运行默认带生成）。
  一次约 12 分钟，其中向量化 8 分钟。结果自动提交到 `ci-results` 分支。
- 开发机：`bash scripts/dev_db.sh reset`，然后
  `EMBEDDER=none PIPELINES="" FB_CLONE=<FinanceBench 克隆> bash scripts/run_v0.sh <数据目录>`（只有关键词检索）。
- 测试：`FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q`，230 个，本机跳过 1 个。

## 环境事实

- 云端工作区：外网只通 GitHub（git 可只读克隆公开仓库）；没有 pgvector、没有 Python 数据库驱动、装不了包。
  读不到 Actions 的 secrets 列表，下载不了 artifact，所以结果走 `ci-results` 分支。
- GitHub Actions：有外网；`SEC_USER_AGENT` 可用（EDGAR 下载成功）。
- 模型：Claude Haiku 5.5，决定与预算见 `docs/model-choice.md`。到目前为止花费 $0。

## 接续步骤

1. 确认密钥已更换 → 把 `runs/v0/request.json` 的 `pipelines` 设为 `["fixed-hybrid-haiku55"]` 并推送。
2. 从 `ci-results` 取 `answers_v0_fixed-hybrid-haiku55.json`，20 题逐题人工核对，写评分文件，出 V0 验收结论。
3. 同一次运行会测 `hybrid-rrf10`、`hybrid-c20`，据此决定混合检索的合并方式。
4. V0 验收后按 `docs/version-plan.md` 进入 V1。

## 待负责人处理

- 更换 `ANTHROPIC_API_KEY`。
