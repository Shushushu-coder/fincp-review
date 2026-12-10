# 金融消保分层智能审计框架（单场景深度验证原型 · MVP）

> **聚焦场景**：银行自营渠道 · 个人消费贷网络营销推文  
> **核心理念**：规则抓确定禁令 × 受控大模型（`deepseek-flash`）辨析否定语境与“依据不足（`needs_evidence`）”边界 × 后置确定性代码护栏零信任校验 × 消保审查员四态裁决与意见书物理双门禁。

---

## 公开演示

公开演示由同一个 FastAPI 服务提供 Vue 页面和 API。综合送审件使用已保存的模型初审结果，仍经过规则和护栏验证。研判助手展示与所选发现项关联的预置说明。自填材料与 TXT 上传实时执行规则初审。人工裁决、签发门禁和 Markdown 导出均可操作。

- 公开演示无需模型 Key，也关闭了模型配置接口。
- 每个浏览器的送审、裁决和意见书使用独立的临时工作区。会话一小时后失效，过期工作区定期清理，服务重启后清空。使用虚构材料，导出文书带有演示标记。
- Render 部署使用根目录的 `render.yaml` Blueprint 和 `Dockerfile`，启用 `FINCP_PUBLIC_DEMO=1`。实例使用单进程，HTTPS Cookie 保持开启。
- 域名使用 `fincp.shucubed.xyz`。服务创建后，在腾讯云 DNS 为主机记录 `fincp` 添加 CNAME，目标填 Render 分配的 `onrender.com` 服务地址，再在 Render 核验域名与 TLS。

本地用 HTTP 调试公开演示时，先在 `frontend` 执行 `npm run build`，再从仓库根目录启动：

```powershell
$env:FINCP_PUBLIC_DEMO = '1'
$env:FINCP_DEMO_INSECURE_COOKIE = '1'
.\.venv\Scripts\uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8001
```

---

## 一、 一键单进程启动（已内置 `frontend/dist` 静态工作台）

1. **配置 API Key**：复制 `.env.example` 为 `.env`，填入 `DEEPSEEK_API_KEY`（默认使用 `deepseek-flash`）。
2. **安装后端依赖**（Python 3.11+）：
   ```powershell
   C:\Python311\python.exe -m venv .venv
   .\.venv\Scripts\pip install -r backend\requirements.txt
   ```
3. **启动单端口全栈服务**（所有路径均基于 `__file__` 解析，支持从任意工作目录启动）：
   ```powershell
   .\.venv\Scripts\uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
   ```
   浏览器打开 `http://127.0.0.1:8000` 即可使用双栏智能审查工作台。

---

## 二、 运行核心护栏单元测试与三组同源基准评测

1. **运行 7 项核心审计不变量与门禁单元测试**：
   ```powershell
   .\.venv\Scripts\pytest backend\tests\test_audit_invariants.py -v
   ```
2. **运行 12 条冻结断言三组同源评测（`rule_only` vs `raw_llm` vs `controlled_harness` + 独立护栏故障注入验证）**：
   ```powershell
   .\.venv\Scripts\python backend\scripts\run_eval.py --stage initial
   ```
   - 汇总结果：`backend/data/evals/latest_eval_summary.json` 及 SQLite `eval_runs` 表
   - 逐例原始报文与判分明细：`backend/data/evals/<batch_id>.jsonl`
   - 智能体单次运行思考链轨迹：`backend/data/traces/<execution_id>.jsonl`

---

## 三、 架构与规范文档索引

- 产品与边界设计：[docs/demo_design.md](./docs/demo_design.md)
- L0—L6 标准化分层 Pipeline 规范：[docs/pipeline_architecture.md](./docs/pipeline_architecture.md)
- 7 表 SQLite 审计账本与外置轨迹规范：[docs/database_architecture.md](./docs/database_architecture.md)
- 2 天执行与止损计划：[docs/execution_plan.md](./docs/execution_plan.md)
- 权威法规、罚单、银行业务体量与 TRS 证据库：[database/README.md](./database/README.md)
