# 当前状态与接续方式

更新：2026-11-23 晚（美东）。新会话从这里读起。

## 已有

- 仓库 `jl18585/fin-research-assistant`：`main` = 阶段 0；`dev` = 开发分支，V0a 在 `4870c5b`。
- 3 份真实 10-K（AMD、American Express、Boeing，FY2022）可以一条命令从空库解析入库并评估关键词检索：`scripts/run_v0_offline.sh`。
- 报告：`reports/v0a-offline-ingest-and-keyword-retrieval.md`。V0 尚未验收，逐项状态在报告第 2 节。
- CI：mypy + 195 个测试，Python 3.11 / 3.13；PostgreSQL 16 + pgvector 0.8.7 服务，集成测试在 psycopg 和 psql 两种后端各跑一遍。
- Drive 文件夹 `fin-research-assistant`（id `1cux1MzH1n2desiXe7LDtWa5p_GV81nCR`）：`reports/`、`results/`、`backups/`。

## 尚无

向量检索、混合检索、模型生成、答案验证在真实数据上的任何运行；10-Q HTML 路径；EDGAR 下载。

## 环境事实

- 云端工作区：Python 3.13、pdfplumber、PostgreSQL 16（无 pgvector、无服务器头文件、无 Python 驱动）。
  2026-11-23 晚复测：pypi.org、www.sec.gov、huggingface.co、raw.githubusercontent.com 仍被出口代理拒绝（403）。
  公开 GitHub 仓库可以用 git 只读克隆，FinanceBench 的 PDF 就是这样取到的。
- GitHub Actions 有外网，是目前唯一能装包、能跑 pgvector 的环境。下一步把完整流程放到那里运行。
- Colab：没有连接器，只能经桌面端浏览器面板操作；本次没有使用。
- SEC 请求的联系邮箱通过 `SEC_USER_AGENT` 提供，不写进仓库。在 Actions 里需要负责人添加为 secret。

## 接续步骤

1. `git clone` 仓库，切到 `dev`；`bash scripts/dev_db.sh reset`；
   `FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q` 应为 195 通过。
2. 取 FinanceBench：`git clone --filter=blob:none --no-checkout https://github.com/patronus-ai/financebench`，
   再 `bash scripts/run_v0_offline.sh <数据目录> --financebench <克隆路径>`，应复现报告第 5 节的数字。
3. 按报告第 7 节"下一步"继续：修表格切断与隔行底色表的瑕疵并重新抽样；在 Actions 里跑向量化与混合检索；接入固定流程与验证器。

## 待负责人决定

- 生成与 Agent 使用的模型和费用上限。
- 在仓库 Settings → Secrets and variables → Actions 添加 `SEC_USER_AGENT` 和所选模型的 API key。
