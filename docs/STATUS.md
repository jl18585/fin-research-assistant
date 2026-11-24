# 当前状态与接续方式

更新：2026-11-23 深夜（美东）。新会话从这里读起。

## 已有

- 仓库 `jl18585/fin-research-assistant`，开发分支 `dev`。
- **V0 已验收**（`reports/v0-acceptance.md`）。
- 一条命令（`scripts/run_v0.sh`，工作流 `v0-run`）从空库跑完：下载 → 解析 → 入库 → 向量化 → 检索评估 → Haiku 5.5 生成 → 验证 → 答案入库。
- 3 轮 × 20 题的真实结果与逐题人工评分：`ci-results` 分支 `v0/`，`eval/grades/`。
- 基线（20 题开发集，不代表整体准确率）：可回答题正确 9–11 / 15，其中事实题 3–4 / 8、表格取数 6–7 / 7；不可回答题拒答 5 / 5。

## V0 留下的问题（V1 要处理）

1. 检索是事实题的瓶颈；Recall 按页计算会高估，要改成段落级。
2. 模型写引用编号的方式不固定，已两次放宽解析；应改用结构化输出。
3. 证据不足时模型有时作答而不拒答。
4. PDF 的项目符号列表被当成表格；不需要单位的数值表被加上单位。
5. 模型不能设温度，同一配置两次运行结果不同；比较配置要重复运行或加大测试集。

## 怎么跑

- 完整运行：在 Actions 页面手动运行 `v0-run`，或改 `runs/v0/request.json` 推到 `dev`。约 6–12 分钟，每个生成配置约 $0.022。
  结果自动提交到 `ci-results` 分支。运行开头有一行 `model access ok / FAILED`。
- 评分：`python eval/apply_grades.py --answers <answers_*.json> --grades eval/grades/<文件>.json`。
- 重放验证（不调用模型）：`python eval/replay_validation.py --answers <answers_*.json>`。
- 开发机：`bash scripts/dev_db.sh reset`，
  `EMBEDDER=none PIPELINES="" FB_CLONE=<FinanceBench 克隆> bash scripts/run_v0.sh <数据目录>`（只有关键词检索）。
- 测试：`FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q`，257 个，本机跳过 1 个。

## 环境事实

- 云端工作区：外网只通 GitHub；没有 pgvector、没有 Python 数据库驱动、装不了包；读不到 Actions secrets，下载不了 artifact。
- GitHub Actions：有外网；`ANTHROPIC_API_KEY`、`SEC_USER_AGENT` 可用。
- 模型：Claude Haiku 5.5，已花费 $0.156，预算约 $6，见 `docs/model-choice.md`。

## V1 进展（`reports/v1a-groundwork.md`）

- 已做：段落级检索评估；解析器第 6 版；提示词 v0.2；重复运行；向量缓存；V1 计划与门槛（`docs/version-plan.md`）；
  `corpus/v1.json` 草稿（31 份 FinanceBench PDF）。
- 关键发现：31 份 PDF 里有 9 份（Pfizer、Verizon 2021/2022、Adobe）表格基本识别不出来，原因是 PDF 生成工具不同。
- V0 测试集上最好的配置：混合检索 RRF 常数 10，段落级 Recall@10 = 12 / 15；可回答题正确 11–12 / 15。

## 接续步骤

1. EDGAR 元数据解析：CIK、财年、报告期（companyfacts 接口），10-Q 下载；这一步两种路线都需要。
2. XBRL 财务数据入库（R1.8）。
3. V1 测试集：FinanceBench 里落在语料内、不需要计算的题 + 自写题；分层对半分出保留集。
4. 核对表格抽样种子 31；确认向量缓存在第二次运行时被复用。
5. 语料路线定下来之后：全量入库、向量化、检索对比、验证开关对比。

## 待负责人决定

- V1 语料用 EDGAR 的 HTML 原件（建议），还是继续用 PDF 并更换表格识别方法。见 `reports/v1a-groundwork.md` 第 7 节。
- （已决定，2026-11-23）运行结果自动保存到 `ci-results` 分支，阶段性结果在 Drive 留副本。
