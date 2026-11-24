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
- 模型费用：V0 + V1 约 $1.38，V2 $1.47，累计约 $2.85（全项目估算约 $6）。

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

## V3：开发中（2026-11-24 起）

负责人确认了 `docs/version-plan.md` 里 V3 的范围、门槛和预算（$2.5），暂不找第二个人出题或复核。目前没有等负责人决定的事项。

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

1. V3 开工前：修 V2 验收暴露的三处缺陷（见上）；提示缓存；在 V1 的 68 题上完整跑一次现在的配置。
2. V3 的全部工作项（等范围确认）：多文件范围的检索、Agent、编排对比、检索对比表、失败案例分析、README 三张表。
3. 引用编号改结构化输出：一直没做；V2 的 361 道题次里没有出现引用缺失或引用编号找不到块，优先级低。
4. V1 那类题上还剩的问题：v1-fb-01028（需要的地区表没进上下文）；回答不完整偶尔出现（v1-fb-00669）。
   v1-fb-01009、01902、01351、00720、00723 在 v0.5 的 16 题复查里已答对，没有在全部 68 题上确认。
5. "Item 15(a)(3)"被当成章节标题（PepsiCo）；日期和计数表两处修复还没有专门复测。
6. 解析缺陷：表格里货币符号和百分号有时粘到相邻单元格（强生研发费用表里出现"$493%"），发现于 2026-11-24，未修。

开发期抽检（解析器 v5，种子 0.31，30 块，一人看）：文件级元数据 30 / 30 与文件名和封面一致；章节标签 30 / 30 与内容相符；
13 张表都从标题或表头开始、到合计行结束，没有被切断。1 块正文里夹着页眉（Pfizer），随后加了页眉页脚清理。
另外在核对不可回答题时发现一处单位错误（强生的十年股东回报表继承了"百万美元"），已修（解析器 v6）。
抽样是在加页眉页脚清理之前做的，判断依据是块的开头、结尾和所在文件，没有逐块对照原文件。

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
