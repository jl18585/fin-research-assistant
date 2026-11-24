# 当前状态与接续方式

更新：2026-11-23 深夜（美东）。新会话从这里读起。

## 已有

- 仓库 `jl18585/fin-research-assistant`，开发分支 `dev`。
- **V0 已验收**（`reports/v0-acceptance.md`），其中"结果保存到 Drive"一条以 `ci-results` 分支的方式满足，待负责人认可。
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
- 测试：`FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q`，248 个，本机跳过 1 个。

## 环境事实

- 云端工作区：外网只通 GitHub；没有 pgvector、没有 Python 数据库驱动、装不了包；读不到 Actions secrets，下载不了 artifact。
- GitHub Actions：有外网；`ANTHROPIC_API_KEY`、`SEC_USER_AGENT` 可用。
- 模型：Claude Haiku 5.5，已花费 $0.067，预算约 $6，见 `docs/model-choice.md`。

## 接续步骤（V1 事实问答）

1. 检索评估改为段落级（用证据原文判命中）。
2. 依据 V0 基线把 V1 的数值门槛写进 `docs/version-plan.md`，在跑保留测试集之前。
3. 语料扩到 8–10 家公司；测试集划出保留集。
4. 引用改结构化输出；处理"该拒答未拒答"；修两个解析缺陷。

## 待负责人决定

- V0-1 的结果保存位置：认可 `ci-results` 分支（建议），还是提供 Google 服务账号让工作流直接写 Drive。
