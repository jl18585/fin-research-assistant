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
- 关键词检索多了 BM25 排序（`keyword-bm25`、`hybrid-bm25` 等配置）。

## V1 检索现状（只有开发集，只有关键词；向量结果在等 Actions）

开发机上没有向量模型，下面是关键词检索在开发集 17 道事实题上的段落级结果（解析器 v5，带公司 / 年份筛选）：

| 配置 | Recall@5 | Recall@10 | Recall@20 |
|---|---|---|---|
| `keyword`（ts_rank） | 2 / 17 | 5 / 17 | 8 / 17 |
| `keyword-bm25` | 4 / 17 | 6 / 17 | 10 / 17 |

V1-1 的门槛是保留集 Recall@10 ≥ 0.80。关键词一路离得很远。逐题看失败原因：

1. 措辞对不上：题目说 retain，原文是 retention；题目说 spin off，原文是 separating。要靠向量检索，结果未测量。
2. 题目没写年份时在该公司 7 份文件里一起搜，证据只在其中一份。
3. 题目问"FY2023 的预测"，证据在 FY2022 的年报里，年份筛选选错了文件（开发集 1 题）。
4. 同一事实在文件里出现多处，标注的证据只认一处，另一处命中不算。这是口径偏严，不是系统错误。

第一次 Actions 运行（`ed0f41b`，解析器 v4）和第二次（`9ed6e66`，解析器 v5 + BM25）的结果在 `ci-results` 分支 `v1/` 下。
**新会话先看这两次运行是否完成，再读里面的 `retrieval_*.json`。**

## V1 还没做的

1. 读向量 / 混合检索的结果，决定检索配置；上面第 2、3 类问题的处理。
2. 生成与答案评估在 V1 语料上还没有跑过（要花模型费用，每轮估计 $0.05 以内）。
3. 入库质量抽检（R1.9）：开发期抽了 30 块（见下），正式验收时换种子重抽。
4. XBRL 数据入库（文件已下载，未入库）。
5. V0 留下的：引用编号改结构化输出；证据不足时作答而不拒答；验证开关对比。
6. 提交 `2009117` 之后的改动（股价表现表不继承单位，解析器 v6）还没有在 Actions 上跑过。

开发期抽检（解析器 v5，种子 0.31，30 块，一人看）：文件级元数据 30 / 30 与文件名和封面一致；章节标签 30 / 30 与内容相符；
13 张表都从标题或表头开始、到合计行结束，没有被切断。1 块正文里夹着页眉（Pfizer），随后加了页眉页脚清理。
另外在核对不可回答题时发现一处单位错误（强生的十年股东回报表继承了"百万美元"），已修（解析器 v6）。
抽样是在加页眉页脚清理之前做的，判断依据是块的开头、结尾和所在文件，没有逐块对照原文件。

## 怎么跑

- 建语料：改 `runs/corpus/request.json` 推到 `dev`（工作流 `corpus-build`，约 2 分钟）。
- 完整运行：改 `runs/full/request.json` 推到 `dev`，或在 Actions 页面手动运行 `full-run`。请求里写语料、测试集、split、配置和标签。
  V1 语料第一次向量化要一个多小时，之后走缓存。结果提交到 `ci-results` 分支的 `<标签>/` 目录。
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
