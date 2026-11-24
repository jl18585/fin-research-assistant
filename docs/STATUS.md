# 当前状态与接续方式

更新：2026-11-23 深夜（美东）。新会话从这里读起。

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
- GitHub Actions 运行器时间：2026-11-24 七次 `full-run` 合计约 5 小时（向量化约 2 小时 20 分，已缓存；之后每次约 10–20 分钟）。
- 模型费用累计约 $0.86（全项目预算约 $6）。

## V1 现状（只有开发集；保留集没有运行过）

详细记录：`reports/v1b-retrieval-and-first-generation.md`。

**采用的配置**：检索 `hybrid-bm25-rrf10-report-x`（BM25 + 向量，RRF 常数 10；按报告定范围；模型另写 3 条查询一起检索），
生成流水线 `v1-hybridreportx-k30-haiku55`（Haiku 5.5，提示词 v0.2，30 块上下文）。

开发集 17 道事实题 + 15 道不可回答题，采用配置 4 轮（`ci-results` 分支 `v1/20261124T101426Z_f7bddac`、`v1/20261124T102623Z_d050d4a`）：

| 指标 | 门槛（保留集） | 开发集实际 |
|---|---|---|
| V1-1 检索 Recall@10，证据原文 | ≥ 0.80 | 12 / 17 和 14 / 17（两次运行） |
| 同上，答案要点口径 | 未设 | 15 / 17 和 14 / 17 |
| V1-2 事实题正确率 | ≥ 0.65 | 13 / 17，4 轮相同 |
| V1-3 错误回答率 | ≤ 0.10 | 2、3、3、4 / 32 |
| V1-4 拒答召回率 / 精确率 | ≥ 0.90 / ≥ 0.70 | 15 / 15；0.88–1.00 |
| V1-5 验证器误拦 | ≤ 0.03 | 整条答案 0 / 122；2 轮各误删 1 条结论（已修，未复测） |
| V1-6 引用支持率 | ≥ 0.95 | 38 / 38 条结论（1 轮） |

试过但不采用：交叉编码器重排（无提升，每题 8–47 秒）；句子窗口向量（前 10 位无变化）；10 块上下文（少对 1–2 题）。
**运行请求里不要再放重排配置**，五个重排配置让一次运行多花了约 50 分钟。

## 等负责人决定（保留集运行之前必须定）

1. V1-1 用"证据原文"还是"答案要点"口径验收（建议后者，门槛不变；保留集的要点运行前只根据标准答案和标注证据写）。
2. 标准答案有争议或题目缺条件的题怎么算（开发集有 3 道：v1-fb-01328、v1-fb-02419、v1-fb-02416；
   建议运行前按写明的规则筛保留集、列出待确认、单独报告）。

**在这两点定下来之前不要运行保留集，也不要去读保留集的检索或生成结果。**

## XBRL（R1.8）

- 迁移 0003 `financial_facts`；`scripts/load_xbrl.py` 把 SEC company-concept 文件里由语料内文件报告的数值入库，并关联到文件。
  V1 语料：70 份文件 1,542 条（9 个概念）。
- `scripts/check_xbrl_against_tables.py`：每条数值在所属文件解析出的表格里找得到吗？开发机上 1,535 / 1,542 找到；
  另外 7 条是美国运通以"十亿"为单位印出的总资产，检查脚本没有生成这种写法。这个检查只说明数字在表里，不说明行标签对得上。

## V1 还没做的

1. 保留集运行（等上面两项决定）；验收时换种子重做 30 块入库抽检（R1.9）。
2. 机型编号修复（验证器把"787"当数字）之后没有重新跑生成。
3. 引用编号改结构化输出；计数表误继承"百万美元"单位说明（Best Buy 门店数量表一例）。
4. 验证开关对比（R5.5）；"判断类"问题的拒答倾向（v1-fb-00956）。
5. 计算题题库（`v2_calculation_pool.jsonl`）在采用配置下的检索情况，供 V2 规划。
6. `docker compose up` 可行性验证。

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

## 待负责人决定

- 无。

已决定（2026-11-23）：运行结果自动保存到 `ci-results` 分支，阶段性结果在 Drive 留副本；V1 语料用 EDGAR 的 HTML 原件。
