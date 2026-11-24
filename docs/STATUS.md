# 当前状态与接续方式

更新：2026-11-23 深夜（美东）。新会话从这里读起。

## 已有

- 仓库 `jl18585/fin-research-assistant`，开发分支 `dev`。
- **V0 已验收**（`reports/v0-acceptance.md`）。
- **V1 语料已建好**：10 家公司 × （3 份 10-K + 4 份 10-Q）= 70 份 EDGAR HTML 原件，`corpus/v1.json`（v1.0）。
  原始文件的 gzip 副本和 XBRL 概念数据在仓库的 `corpus-raw` 分支。负责人 2026-11-23 决定语料用 HTML，不再用 PDF。
- 70 份文件在开发机上全部解析入库：17,034 块，失败 0，82 秒。
- V1 测试集的 FinanceBench 部分：`eval/testset/v1.jsonl`，55 题，按公司分层对半分成开发集 28 题和保留集 27 题（种子 20261123）。
  **保留集不要运行，也不要据它调参。**

## V1 还没做的

1. 向量与混合检索在 V1 语料上的结果（第一次 `full-run` 正在或已经在 Actions 上运行，见 `ci-results` 分支 `v1/`）。
2. 测试集的自写部分：不可回答题不少于 25 道，事实题补足到 35 道；55 道 FinanceBench 题逐题标注是否需要计算。
3. 生成与答案评估在 V1 语料上还没有跑过。
4. 入库质量抽检（R1.9：30 块）；XBRL 数据入库（文件已下载，未入库）。
5. 关键词检索在 70 份文件上很差（开发集段落级 Recall@10 = 6 / 28），`ts_rank` 没有逆文档频率；要么换排序，要么靠向量。
6. V0 留下的：引用编号改结构化输出；证据不足时作答而不拒答。

## 怎么跑

- 建语料：改 `runs/corpus/request.json` 推到 `dev`（工作流 `corpus-build`，约 2 分钟）。
- 完整运行：改 `runs/full/request.json` 推到 `dev`，或在 Actions 页面手动运行 `full-run`。请求里写语料、测试集、split、配置和标签。
  V1 语料第一次向量化约 1.5 小时，之后走缓存。结果提交到 `ci-results` 分支的 `<标签>/` 目录。
- 开发机（只有关键词检索）：
  `git clone --depth 1 --branch corpus-raw <仓库> <目录>`，然后
  `CORPUS=corpus/v1.json TESTSET=eval/testset/v1.jsonl SPLIT=dev EDGAR_CACHE=<目录> EMBEDDER=none PIPELINES="" bash scripts/run_all.sh <数据目录>`。
  V0 语料：`EMBEDDER=none PIPELINES="" FB_CLONE=<FinanceBench 克隆> bash scripts/run_all.sh <数据目录>`。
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
