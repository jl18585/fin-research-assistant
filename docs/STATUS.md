# 当前状态与接续方式

更新：2026-11-24。新会话从这里读起。

## 已有

- 仓库 `jl18585/fin-research-assistant`，开发分支 `dev`。
- **V0 已验收**（`reports/v0-acceptance.md`）。
- **V1 语料**：10 家公司 × （3 份 10-K + 4 份 10-Q）= 70 份 EDGAR HTML 原件，`corpus/v1.json`（v1.0）。
  原始文件的 gzip 副本和 XBRL 概念数据在仓库的 `corpus-raw` 分支。负责人 2026-11-23 决定语料用 HTML，不再用 PDF。
- 70 份文件在开发机上全部解析入库（HTML 解析器 v5）：16,006 块，失败 0。5,146 张表里 3,869 张带标题，
  数值表 4,858 张里 4,064 张带单位。
- **V1 测试集**（`eval/testset/v1.jsonl`，68 题）：事实题 38（FinanceBench，不需要计算），不可回答题 30（自写）。
  开发集 32 题，保留集 36 题。需要计算的 17 道 FinanceBench 题放在 `v2_calculation_pool.jsonl`，留给 V2。
  **保留集不要运行，也不要据它调参。** 说明见 `eval/testset/README.md`。
- 检索新增：BM25 排序；按报告定范围（`scope="report"`）；交叉编码器重排（已测，无提升）；句子窗口向量（在测）。
- XBRL 数值入库（`financial_facts`）并与解析出的表格对照。
- GitHub Actions 运行器时间：2026-11-24 十次 `full-run` 合计约 5 小时 50 分（向量化约 2 小时 20 分，已缓存；之后每次约 10–20 分钟）。
- 模型费用：V0 + V1 约 $1.38，V2 $1.47，V3 $2.19，V4（真实模型经服务）$0.24，累计约 $5.28（全项目估算约 $6）。

## V1：验收运行已完成（2026-11-24），8 项门槛达到 7 项

报告：`reports/v1-acceptance.md`。结果：`ci-results` 分支 `v1-holdout/20261124T154717Z_fbb31b3/`。评分：`eval/grades/v1-holdout_*.json`。

保留集 36 题（事实 21，不可回答 15），3 轮，一人评分：

| 指标 | 门槛 | 实际（各轮；中位数） | 结论 |
|---|---|---|---|
| V1-1 检索 Recall@10（答案要点口径） | ≥ 0.80 | 16、17、17 / 21；0.810 | 达到 |
| 同上，证据原文口径（并列） | — | 15、15、16 / 21；0.714 | — |
| V1-2 事实题正确率 | ≥ 0.65 | 14、15、15 / 21；0.714 | 达到 |
| V1-3 错误回答率 | ≤ 0.10 | 4、4、3 / 36；0.111 | **未达到** |
| V1-4 拒答召回率 / 精确率 | ≥ 0.90 / ≥ 0.70 | 15 / 15；0.833 | 达到 |
| V1-5 验证器误拦 | ≤ 0.03 | 0 / 55 | 达到 |
| V1-6 引用支持率 | ≥ 0.95 | 55 / 55（第 1 轮） | 达到 |
| V1-7 入库质量 | 抽检 | 30 / 30，10 张表完整 | 达到 |
| V1-8 可复现 | 通过 | 通过 | 达到 |

**保留集已经用过。之后不能再拿这 36 题调参或重新验收 V1。** 开发集的记录见 `reports/v1b-retrieval-and-first-generation.md`。

采用配置：检索 `hybrid-bm25-rrf10-report-x`，生成 `v1-hybridreportx-k30-haiku55`。
**运行请求里不要放重排配置**（五个重排配置曾让一次运行多花约 50 分钟）。

## 负责人 2026-11-24 的决定

1. V1 收尾：记录"V1-3 错误回答率未达到"，进入 V2。这一项在 V2 的新题上重验。
2. V2 的范围、测试集、门槛和预算（$1.5）按 `docs/version-plan.md` 的 V2 一节执行，已生效。
3. 更早的两项（V1-1 的口径、有争议题的处理）也记在 `docs/version-plan.md`。
4. V2 的模型费用上限从 $1.5 提到 $1.9（验收运行按现在的代码跑 3 轮）。

## V2：验收运行已完成（2026-11-24），六项门槛全部达到

报告：`reports/v2-acceptance.md`（开发过程：`reports/v2a-calculation-development.md`）。
结果：`ci-results` 分支 `v2-holdout/20261124T183255Z_13f9c55/`。评分：`eval/grades/v2-holdout_*.json`。

保留集 56 题，筛出 v1-fb-00585 后分母 55（计算 25，事实 15，不可回答 15），3 轮，一人评分：

| 指标 | 门槛 | 实际（各轮；中位数） | 结论 |
|---|---|---|---|
| V2-1 数值题正确率 | ≥ 0.60 | 21、23、22 / 25；0.88（FinanceBench 2 / 4，自写 19、21、20 / 21） | 达到 |
| V2-2 错误回答率 | ≤ 0.10 | 3、2、3 / 55；0.055 | 达到 |
| V2-3 计算可追溯 | 100%，抽 20 个 | 20 个全部正确 | 达到 |
| V2-4 输入抽取正确率 | ≥ 0.95 | 22 / 22 | 达到 |
| V2-5 事实题正确率；拒答召回 / 精确 | ≥ 0.65；≥ 0.90 / ≥ 0.70 | 15 / 15；15 / 15 | 达到 |
| V2-6 验证器误拦 | ≤ 0.03 | 3 / 120；0.025 | 达到 |

**读这个结果要注意**：自写题偏容易，0.88 主要靠它们；FinanceBench 只有 4 道进分母，错的 2 道是速动比率定义不同、结论相同；
V1 那类题上的错误回答率没有重新验收（v0.4 在 V1 的 36 题上是 5 / 36）。**V2 保留集已经用过，之后不能再拿它调参或重新验收。**

采用配置：检索 `hybrid-bm25-rrf10-report-x-st`，生成 `v2-calc5st-k30-haiku55`（提示词 v0.5）。
代码：`app/orchestration/calc_stage.py`、`app/orchestration/fixed_pipeline.py`、`app/retrieval/statements.py`、`app/retrieval/filters.py`、
`app/validation/validator.py`。工具：`eval/v2_acceptance.py`、`eval/check_inputs.py`、`eval/trace_calculations.py`、`eval/show_for_grading.py`。

**没修的已知缺陷**（V3 开工前先修）：常数（年数）被当作带出处的输入，计算被验证器作废；回复里多余字段导致整题失败；
取整到一两位的金额容差过宽，验收里漏过 1 个模型自己估的数。

## V3：验收运行已完成（2026-11-24），五项门槛达到四项

报告：`reports/v3-acceptance.md`。结果：`ci-results` 分支 `v3-holdout/20261124T213415Z_7c9a0ef/`（验收）、`v3-regress-v2/20261124T220312Z_7bc6746/`（回归）。
评分：`eval/grades/v3-holdout_*`、`v3-regress-v2_*`。系统代码在验收和回归时冻结在 `8e936f0`。

保留集 21 题（多文档 18，不可回答 3），两种编排各 3 轮，一人评分：

| 指标 | 门槛 | 固定流程 | Agent | 结论 |
|---|---|---|---|---|
| V3-1 多文档题正确率 | ≥ 0.60（两者中较好的） | 16/18 = 0.889 | 17/18 = 0.944 | 达到 |
| V3-2 错误回答率 | ≤ 0.10 | 0/21 | 0/21 | 达到 |
| V3-3 编排对比有结论 | 完成并附数据 | 每题 $0.0036，8.3 秒 | 每题 $0.0049，6.9 秒 | 完成：固定流程作默认，Agent 可选 |
| V3-4 V2 的题不退步（不低于 V2 验收值 0.10 以上） | 计算 ≥ 0.78，事实 ≥ 0.90，拒答 ≥ 0.90 | 0.92 / 1.00 / 1.00 | 0.92 / **0.867** / 1.00 | 固定流程达到，**Agent 未达到** |
| V3-5 失败案例分析 | ≥ 15 例 | 59 例，11 个固定根因 | | 完成 |

- 题目偏容易（自写，输入是主表上的数），两种编排都接近上限；V3 保留集**已经用掉**。
- 验收后修了三处（`2d8ed1e`，不计入验收数字）：年度紧跟公司名时只算这家公司的（范围规则和覆盖检查）；用日期点名的第四季度仍带上年报；Agent 重复检索时往排名后面取。
  复查（开发用途，各 1 轮）：V3 的 42 题两种编排都是 36/36 + 6/6；Agent 在 V2 的题上事实题 14/15、计算 52/56。
- 没修的：引用写到相邻块时验证器删掉结论、剩下的回答答非所问或变成拒答（v2-f02，两次）；两问式题目开头的 Yes/No 对着第二问（v1-fb-00216、v1-fb-00807，固定流程，1 轮）。
- 模型费用：V3 $2.19（预算 $2.5），全项目累计约 $5.04。

## V4a 服务与可靠性：已交付（2026-11-25），八项门槛全部达到

报告：`reports/v4a-service-and-reliability.md`。结果：`ci-results` 分支 `v4-load/20261124T235707Z_5c98b79/`（优化前后压测）、
`v4-load/20261124T232408Z_6a60e48/`（第一次压测）、`v4-faults/20261125T002001Z_c373d3a/`（故障注入）。本版没有模型费用。

- 接口 `app/api/main.py`（FastAPI，六个接口，API key，X-Request-ID），工作进程 `app/worker.py`，`docker compose up -d --build --wait` 起 db + api + worker。
- 服务核心 `app/service/`：`jobs.py`（队列在 `ingest_jobs` 表里：`FOR UPDATE SKIP LOCKED` 领取、退避重试、超时回收、排队锁）、`uploads.py`（校验与三层去重）、
  `tasks.py`、`questions.py`（缓存、失败不出半成品、落库）、`runtime.py`（环境变量）、`log.py`。分段计时 `app/trace.py`。桩模型 `app/llm/stub.py`。
- 压测与故障注入：`loadtest/`；工作流 `service-run`（改 `runs/service/request.json` 触发）。
- BM25 词频入库时写表（迁移 0006 `chunk_terms`），`FRA_BM25=unnest` 可切回旧实现；全部 198 道测试题上新旧分数相同。
- 压测（桩模型固定 0.8 秒，2 核运行器）：50 个并发吞吐 8.98 → 35.24 题/秒，p95 9.19 → 1.74 秒，错误率 0。故障注入 4 / 4 符合预期。
- **没做的**：OpenTelemetry 的 SDK 和导出器；连接池；Agent 编排经服务用真实模型跑。
- 开发机没有 FastAPI：接口测试和整套服务只在 GitHub Actions 上运行；服务核心的测试本地也能跑。
- 没有用 Procrastinate、Locust、Alembic、testcontainers，替代做法和理由在报告第 3 节。

**V4b 第 1 项已办结（2026-11-25）**：V3 配置（向量 + Haiku 5.5）经服务跑过，`v4-real/20261125T003906Z_69a2335/`，报告第 8 节。
冒烟 20 / 20 正确；并发 1 和 5 各 120 秒共 123 个请求无错，p95 12.5 / 9.6 秒；花费 $0.243。驱动脚本 `loadtest/real_model.py`，请求 `"kind": "real"`。

注意：`runs/service/request.json` 现在是 `"kind": "real"`；再改这个文件并推到 `dev` 会再触发一次付费运行（请求上限 140，约 $0.25–1）。
要跑免费的压测或故障注入，把 `kind` 改成 `load` 或 `faults`。

**等负责人决定（V4b）**：2. 线上部署（云主机或平台账号）——负责人 2026-11-24 说再考虑；3. 5–10 人两周试用，依赖第 2 项。

## 题目扩充（2026-11-25，负责人要求：外部找 500 道以上，再对已有题做扩增）

状态：题目和文档已备好并不用模型核对过；**还没有用模型跑**，没有新的正确率数字。说明在 `eval/testset/README.md`。

- 外部题 `ext_finqa.jsonl`：FinQA（专业人员出题，MIT），1,824 道通过筛选；保留 500（只跑一次）、开发 150、备用 1,174。每题指定所在的一页报告，测的是"读一页表格和文字并计算"，不测"在多份报告里找对文件"。428 页已入库（本地）；650 道开发加保留题中 648 道的计算用数能在解析后的页面里找到；评估脚本用桩模型在 150 道开发题上完整跑通。
- 外部题 `ext_financebench.jsonl`：FinanceBench 公开样本里没用过的 95 道，72 道针对 10-K / 10-Q（29 家不在现有语料里的公司），1 道因准备时显示过参考依据标为 exposed。57 份 PDF 尚未入库，未验证。非商业使用。
- 扩增 `aug_v1.jsonl`：1,123 行。改写 960（标准答案不变，测措辞敏感度，不是独立样本）；同题型换公司换年份的新题 137（答案由 XBRL 重算并核对过印在报表里）；不可回答 26。
- 扩增不用模型就查出的问题：把公司写成代码时，22 / 161 个改写选不到原来的文件，全部是波音（代码 BA 的匹配原先被关掉）。已打开，原 198 题选中的文件不变。拼写错误的改写有 11 / 146 个选不到（quarter 或月份拼错），未改，记为已知限制。
- 新增代码：`SearchConfig.docs`（题目指定文件）、`scripts/build_external_finqa.py`、`scripts/build_external_financebench.py`、`scripts/augment_testset.py`、`scripts/fetch_corpus.py` 的 finqa 来源、FinQA 的评分函数。
- CI 上不用模型的检查（`ext-finqa-check/20261125T032331Z_5484d26`）：428 页重建后与清单的 sha256 一致，入库、向量化完成，150 道开发题指定页面后证据页都在上下文里。
- 试跑（`ext-finqa-pilot/20261125T033346Z_221bd51`，只用开发题）：默认固定流程跑 FinQA 开发题的前 30 道，自动评分判对 17、答了判错 7、拒答 6；花费 $0.032，每题 $0.0011。30 道、按公司字母序取，只能当作成本测量和初步观察。13 道没判对的里，2 道是"期间覆盖检查"在指定页面时不该生效（已修，`reports/testset-expansion.md` 第 4 节），3 道是参考答案的算法可争议，其余是读错题意或在参考答案要求作答时拒答。
- **负责人 2026-11-25 选方案 A（全项目上限 $8.2）。开发部分已跑完，三套保留集等门槛确认后各跑一次**（草案在 `docs/version-plan.md`；执行记录在 `reports/testset-expansion.md` 第 8 节）。
  - FinQA 开发集 150 题两轮：判对 105 → 117（0.70 → 0.78），答错 28 → 21，拒答 17 → 12。中间修了 6 处校验和计算环节的通用缺陷。
  - 扩增开发部分 380 行：改写 283 / 300 对；母题原先答对的 280 行里 277 行仍对。新题 59 / 67，8 个错全是参考答案的问题（已按规则剔除或改题面，保留部分 83 → 73 题）；不可回答 13 / 13 拒答。
  - 净利率题改措辞后的复查：24 / 24 判对（`aug-recheck/20261125T203206Z_fbc6a87`）。
  - FinanceBench 入库已验证（`ext-financebench-check/20261125T215457Z_8607ff2`）：69 份 PDF 全部入库（21,622 块），重复入库无新增，页码对齐通过，向量化完成（2 小时 16 分，已入缓存），检索在 exposed 一题上跑通。保留题没有碰过。
  - 花费：题目扩充 $1.58，全项目累计约 $6.86。

## 验收之后做的（`reports/v1c-after-acceptance.md`）

- 验证开关对比（R5.5）：15 轮 234 个模型答案，验证器改动 11 个，其中 9 个是误拦误删（已修），2 个是引文非逐字（拦得对），
  没有拦下过编造；在这批题上验证没有降低错误回答率。
- `docker compose up --build`：数据库 + 应用镜像 + 迁移 + 冒烟检查，CI 里 42 秒通过（任务 `compose`）。
- V2 基线（计算题开发集 11 题，V1 配置原样）：证据进前 10 的 6 / 11，30 块上下文里含证据 9 / 11；作答 4（对 2），拒答 7，理由都是"不被允许计算"。
- 两处修复：日期里的日（"December 31"）不再当数字检查；计数表不再继承"百万美元"（解析器 v7，带单位的数值表 4,064 → 4,029 / 4,858）。

## XBRL（R1.8）

- 迁移 0003 `financial_facts`；`scripts/load_xbrl.py` 把 SEC company-concept 文件里由语料内文件报告的数值入库，并关联到文件。
  V1 语料：70 份文件 1,542 条（9 个概念）。
- `scripts/check_xbrl_against_tables.py`：每条数值在所属文件解析出的表格里找得到吗？开发机上 1,535 / 1,542 找到；
  另外 7 条是美国运通以"十亿"为单位印出的总资产，检查脚本没有生成这种写法。这个检查只说明数字在表里，不说明行标签对得上。

## 还没做的

1. V4b 第 2、3 项（等决定，见上）。
2. 不等决定可以做的：连接池与线程池（50 个并发时请求在线程池外排队约 0.4 秒）；验证器对"引用写到相邻块"的处理（v2-f02）；对照需求清单的最终逐项核验。
3. V3 遗留：两问式题目的结论句；速动比率口径；v1-fb-00476 误拒；v1-fb-01028 检索未命中；解析器 "$493%"；引用编号的结构化输出。
4. 没有采纳、因此仍然存在的限制：语料 10 家公司 70 份文件；题目多为自写；出题评分一人；V1 那类文字题没有重新验收。

## 怎么跑

- 建语料：改 `runs/corpus/request.json` 推到 `dev`（工作流 `corpus-build`，约 2 分钟）。
- 完整运行：改 `runs/full/request.json` 推到 `dev`，或在 Actions 页面手动运行 `full-run`。请求里写语料、测试集、split、配置和标签。
  V1 语料第一次向量化要一个多小时，之后走缓存。结果提交到 `ci-results` 分支的 `<标签>/` 目录。
  请求里可写 `retrieval_configs`（要比较的检索配置）、`windows`（是否算句子窗口）、`pipelines`（生成配置，会花模型费用）。
  不要再把重排配置放进请求：五个重排配置让一次运行多花了约 50 分钟。
  同一时间只跑一个，后推的排队。
- 开发机（只有关键词检索）：
  `git clone --depth 1 --branch corpus-raw <仓库> <目录>`，然后
  `CORPUS=corpus/v1.json TESTSET=eval/testset/v1.jsonl SPLIT=dev EDGAR_CACHE=<目录> EMBEDDER=none PIPELINES="" bash scripts/run_all.sh <数据目录>`。
  V0 语料：`EMBEDDER=none PIPELINES="" FB_CLONE=<FinanceBench 克隆> bash scripts/run_all.sh <数据目录>`。
- 重建测试集：`python scripts/build_testset_v1.py --financebench-jsonl <FinanceBench 题目文件> --corpus corpus/v1.json --out eval/testset/v1.jsonl`。
- 评分：`python eval/apply_grades.py --answers <answers_*.json> --grades eval/grades/<文件>.json`。
- 测试：`FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q`，本机跳过 1 个。
  开发机的 PostgreSQL 会被会话清理停掉，先跑 `bash scripts/dev_db.sh`。

## 环境事实

- 云端工作区：外网只通 GitHub；没有 pgvector、没有 Python 数据库驱动、装不了包；读不到 Actions secrets，下载不了 artifact。
- GitHub Actions：有外网；`ANTHROPIC_API_KEY`、`SEC_USER_AGENT` 可用。
- 模型：Claude Haiku 5.5，已花费 $0.156，预算约 $6，见 `docs/model-choice.md`。

## 已定事项

已决定（2026-11-23）：运行结果自动保存到 `ci-results` 分支，阶段性结果在 Drive 留副本；V1 语料用 EDGAR 的 HTML 原件。
