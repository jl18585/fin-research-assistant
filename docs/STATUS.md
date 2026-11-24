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
- GitHub Actions 运行器时间：2026-11-24 前三次 `full-run` 合计约 2 小时 50 分（87 + 23 + 62 分钟，向量化是大头，已缓存）；第四次（句子窗口）在跑。

## V1 检索现状（只在开发集上；17 道事实题）

第 3 次运行（`8de1a11`，`ci-results` 分支 `v1/20261124T071105Z_8de1a11/`）。两种口径：
"证据原文"= 块里含 FinanceBench 标注的证据文字；"答案要点"= 块来自标注文件且含答案的关键字串（`eval/testset/v1_answer_keys.json`，只有开发集有）。

| 配置 | 证据原文 @5 / @10 / @20 / @50 | 答案要点 @5 / @10 / @20 / @50 | 每题耗时中位数 |
|---|---|---|---|
| `keyword-bm25`（旧筛选） | 4 / 6 / 10 / 11 | 6 / 8 / 10 / 11 | 0.12 s |
| `keyword-bm25-report` | 6 / 9 / 11 / 12 | 8 / 11 / 11 / 12 | 0.09 s |
| `vector`（旧筛选） | 1 / 4 / 5 / 6 | 3 / 6 / 7 / 8 | 0.02 s |
| `vector-report` | 3 / 6 / 7 / 10 | 5 / 8 / 9 / 12 | 0.02 s |
| `hybrid-bm25-rrf10-report` | 6 / 8 / 9 / 13 | 8 / 10 / 11 / 13 | 0.12 s |
| 同上 + 重排 `bge-reranker-base` | 5 / 9 / 11 / 13 | 6 / 9 / 11 / 13 | 47 s |
| 同上 + 重排 `jina-reranker-v1-turbo` | 5 / 8 / 10 / 13 | 7 / 9 / 10 / 13 | 12 s |
| 同上 + 重排 MiniLM-L6 / L12 | 4 / 7 / 9 / 13，3 / 6 / 10 / 13 | 5 / 8 / 10 / 13，5 / 7 / 10 / 13 | 8 s，16 s |

分母都是 17。V1-1 的门槛是保留集"证据原文"Recall@10 ≥ 0.80；开发集上最好是 9 / 17 = 0.53（按答案要点 11 / 17 = 0.65）。**差距很大。**

已经确认的结论：

1. "按报告定范围"（`scope="report"`）有用：问某个财年就只搜那一年的年报，问到季度才搜季报，年报还没出的年份搜当年季报加上一年年报。
   BM25 的 Recall@10 从 6 升到 9。原先一个财年同时命中年报和三季报，每张报表都有一个近似副本在抢位置。
2. 交叉编码器重排没有带来提升，而且在两核机器上每题 8–47 秒，不再继续（需求 R2.5 的结论）。
3. 排到 50 位也只有 13 / 17：有 4 道题的答案在单份文件的前 50 个结果之外。它们都是一句话埋在 400 词的块里
   （如"Card Member retention remained high"），整块的向量和 BM25 都排不上来。
4. 两种口径不一致的例子：PepsiCo 重组费用（v1-fb-01328）答案所在的表排第 1，但 FinanceBench 标的证据是相邻的文字段，"证据原文"口径记为未命中。

正在测的办法：**句子窗口向量**（迁移 0004；每个文字块按 3 句一窗、隔 2 句取窗，约 5.6 万个窗口，块的得分取"整块向量"和"最好窗口"中较高者）。
第 4 次运行（`30149e5`）在算。**新会话先看它和第 5 次运行（`af6aa4b`，开发集上第一次生成）是否完成。**

关键词一路的旧数字（`ts_rank` 5 / 17，BM25 6 / 17）见 `reports/` 之后的版本报告；失败原因分类同上。

## XBRL（R1.8）

- 迁移 0003 `financial_facts`；`scripts/load_xbrl.py` 把 SEC company-concept 文件里由语料内文件报告的数值入库，并关联到文件。
  V1 语料：70 份文件 1,542 条（9 个概念）。
- `scripts/check_xbrl_against_tables.py`：每条数值在所属文件解析出的表格里找得到吗？开发机上 1,535 / 1,542 找到；
  另外 7 条是美国运通以"十亿"为单位印出的总资产，检查脚本没有生成这种写法。这个检查只说明数字在表里，不说明行标签对得上。

## V1 还没做的

1. 读第 4、5 次运行的结果：句子窗口是否把 Recall@10 拉上去；开发集生成结果要逐题人工评分。
2. 如果检索仍到不了 0.80：把差距、原因和可选做法（改用模型改写查询、更大的上下文、换口径）一次报给负责人，由负责人决定门槛或口径是否调整。
3. 保留集的"答案要点"还没写（只有在负责人同意用这个口径验收时才写，且只根据标注的证据和答案写，不看系统输出）。
4. 入库质量抽检（R1.9）正式验收时换种子重抽。
5. V0 留下的：引用编号改结构化输出；证据不足时作答而不拒答；验证开关对比。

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
