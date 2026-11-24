# 当前状态与接续方式

更新：2026-11-23（美东）。新会话从这里读起。

## 已有

- 仓库 `jl18585/fin-research-assistant`：`main` = 阶段 0 代码与报告；`dev` = 开发分支（需求清单、版本计划）。
- CI（mypy + pytest，Python 3.11 / 3.13）在 GitHub Actions 通过，163 个测试。
- Drive 文件夹 `fin-research-assistant`（id `1cux1MzH1n2desiXe7LDtWa5p_GV81nCR`）：`reports/`、`backups/`。
- 需求清单 `docs/requirements.md`，版本计划 `docs/version-plan.md`，阶段 0 报告 `reports/stage-0-environment-and-core.md`。

## 尚无

真实财报上的任何运行或指标。下一步是 V0（见版本计划）。

## 环境事实

- 云端工作区：Python 3.13、pydantic、numpy、pytest、pdfplumber、bs4、PostgreSQL 16（无 pgvector）。外网在 2026-11-23 的会话里不通；负责人已表示开通，需在新会话里重新检测。
- Colab：没有连接器，只能通过 Claude 桌面端的浏览器面板操作；2026-11-23 检测时面板内未登录 Google。
- SEC 请求的联系邮箱由负责人指定为其 NYU 邮箱，运行时通过环境变量 `SEC_USER_AGENT` 提供，不写进仓库或命令行。

## 接续步骤

1. `git clone` 仓库，切到 `dev`，跑 `python -m pytest -q` 确认 163 个测试通过。
2. 检测外网：pypi.org、github.com、raw.githubusercontent.com、www.sec.gov、huggingface.co、apt.postgresql.org。
3. 外网可用：安装依赖，下载 FinanceBench 的 3 份 PDF，开始 V0 的解析与入库。
4. 外网不可用：改走 Colab；先确认浏览器面板内已登录，再运行 `scripts/colab_bootstrap.sh`（尚未运行过）。

## 待负责人决定

- 生成与 Agent 使用的模型和费用上限（V0 的回答环节就需要）。
