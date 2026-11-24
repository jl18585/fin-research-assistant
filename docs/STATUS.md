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
- 模型费用：V0 + V1 约 $1.38，V2 到目前 $0.77（全项目预算约 $6，V2 预算 $1.5）。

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

## V2：开发中（2026-11-24）

**做法**：模型不做算术。需要计算时第一次回复给出输入（原文写法、单位、所在块）和算式，程序用 `compute` 计算后把结果发回，
模型第二次回复写答案（看到结果后可以再要求计算一次）；验证器对附在答案上的计算重算，并核对每个输入确实写在所引的块里。
检索在原配置上加两条：把所定范围内文件的三张主表（按表格标题识别，70 份文件都识别得到）放在排序结果之前；
题目里写出的日期如果正好是某份文件的期末日，就定到那份文件。

- 代码：`app/orchestration/calc_stage.py`、`app/orchestration/fixed_pipeline.py`（提示词 v0.5）、`app/retrieval/statements.py`、
  `app/retrieval/filters.py`、`app/validation/validator.py`。
- 采用配置：检索 `hybrid-bm25-rrf10-report-x-st`，生成 `v2-calc5st-k30-haiku55`（提示词 v0.5）。
- 测试集：`eval/testset/v2.jsonl`，88 题（开发 32，保留 56）。**保留集不要运行，也不要读其中 FinanceBench 题的标准答案。**
- 评分文件：`eval/grades/v2-dev_*.json`。输入核对：`eval/check_inputs.py`。

开发集上的结果、遇到的问题和修法见 `reports/v2a-calculation-development.md`。要点：

- 计算题（开发集，不含筛出的 v1-fb-00283）：基线 2 / 11（当时还含那一题）→ 最近三次 31 / 31、13 / 15、7 / 7。自写题几乎每次全对，偏容易；
  FinanceBench 的 11 道两次运行之间有 2 题上下的波动。计算输入与参考输入一致 35 / 35。
- V1 的题（原保留集 36 题，现在是开发材料）：提示词 v0.4 下事实题 16 / 21，错误回答 5 / 36，不可回答题拒答 14 / 15；
  v0.5 改了四处，只在其中 16 题上复查过（8 道不可回答题全部拒答，8 道事实题对 6 道）。
- 保留题泄露一次：v1-fb-00215 的标准答案被打印出来，已移到开发集（`eval/testset/v2_moved_to_dev.json`）。
- V2 模型费用累计 $0.77（预算 $1.5）。

## 等负责人决定（2026-11-24）

**V2 验收运行的费用。** 作答步骤改成给完整上下文之后（否则"算一个数并说明原因"的题会丢掉原因），每道计算题约 $0.007，原来约 $0.004。
保留集 56 题 × 3 轮预计 $0.80–1.00，V2 合计约 $1.6–1.8，超过已批准的 $1.5。选项：

- A（建议）：把 V2 的模型费用上限提到 $1.9，按现在的代码验收。
- B：维持 $1.5，作答步骤退回"只给计划引用过的块"（约 $0.65，合计约 $1.42）；已知缺陷是这类题可能丢掉原因。
- C：维持 $1.5，用现在的代码但只跑 2 轮（约 $0.60）；与"3 轮取中位数"的验收做法不一致。

决定之前不运行保留集，也不读保留集里 FinanceBench 题的标准答案。

**决定之后要做的**：冻结代码 → 按 `v2_screening.json` 的两条规则筛保留集里的 5 道 FinanceBench 计算题 → 验收运行 → 评分
（`eval/v2_acceptance.py`、`eval/check_inputs.py`、`eval/trace_calculations.py`）→ 验收报告。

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

1. V2 的其余工作项：单位与期间、报表优先的检索、XBRL 核对、新测试题和新保留集（`compute` 接入和提示词已开始，见上）。
2. 引用编号改结构化输出（放进 V2，接入 `compute` 时一并改输出格式）。
3. V1 验收中暴露、还没修的：对题目的理解与标准答案不同（v1-fb-01009、01028、01902）；回答不完整（01226）；
   "不得自行计算"让模型在只需比较两个已引出的数时拒答（01351）；判断类问题拒答（00720、00723）。
4. "Item 15(a)(3)"被当成章节标题（PepsiCo）；日期和计数表两处修复还没有在真实模型输出上复测。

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
