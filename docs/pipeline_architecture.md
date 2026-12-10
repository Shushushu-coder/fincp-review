# 金融消保分层智能审计框架：标准化 Pipeline 架构规范（V2 · 审计加固收敛版）

> **架构定位**：本系统定位为**标准化、可扩展、可演进的分层智能审计框架（Layered Intelligent Audit Framework）**。通过**“Git 版本化场景策略包（Scene Pack） + 同步可单测分层审计内核 + 轻量关系型审计与版本下发账本”**架构，在保证 MVP 核心代码高价值聚焦（80%+ 复杂度投入规则消歧、法条/证据护栏、人工裁决门禁与同源评测）的同时，为横向扩展至财富代销、保险营销及多模态解析留出标准契约。  
> **核心原则**：**规则抓确定禁令、模型判上下文与证据边界、代码护栏做零信任校验与确定性回退、审查员握最终签发门禁。**

---

## 一、 架构全景与数据流转拓扑（L0—L6）

各阶段在工程实现上保持为**无副作用或显式上下文传递的可单测函数模块**，工作台在线审查与离线评测脚本复用**同一个 `Ours` 审查入口**（两条对照基线提供独立薄入口，杜绝状态污染）：

```mermaid
flowchart TD
    subgraph ConfigPlane["Plane A · Git 版本化受控策略与知识种子 (启动时 Pydantic 强校验)"]
        SP["scenes_and_rules.json<br/>场景策略包 / 必附要件 / L2 规则与豁免先例"]
        REG["regulations.json & penalties.json<br/>全量 7 部法规原子条款 + 按业态隔离实名罚单"]
        EVAL_SET["eval_assertions.json<br/>冻结标注断言集 + 独立护栏故障注入用例"]
    end

    SP --> L0["L0 · 场景与策略装配<br/>load_scene_profile()"]
    INPUT["送审材料列表 (materials[])<br/>首期读取主文本 (.txt/粘贴/预置样本) + 随附合同元数据"] --> L1["L1 · 材料接入与前置校验<br/>ingest_submission() · 有效字符 < 20 直接返 HTTP 422"]
    L0 --> L1

    L1 -->|"不可变原文快照 raw_text<br/>(绑定唯一 submission_id 版本行)"| L2["L2 · 确定性规则与要件初筛<br/>run_rule_sieve() · 禁用词 / 年化利率 / 合同要件 + 否定嗅探"]
    L2 -->|"RuleSignal[]"| L3["L3 · 受控知识装配与模型推理<br/>run_llm_harness() · deepseek-flash (temp=0.0)"]
    REG -->|"按 allowed_scopes & effective 过滤注入"| L3

    L2 --> L4["L4 · 后置确定性护栏与证据对齐<br/>run_post_guardrails()"]
    L3 -->|"RawLLMOutput (含 occurrence_index & context_snippet)<br/>+ reasoning_content 写入外置 traces/<exec_id>.jsonl"| L4
    REG -->|"存在性 × 适用性 × 三步回退核验"| L4

    L4 -->|"VerifiedFinding[]<br/>(non_compliant | needs_evidence | reminder)<br/>未锚定统一写 start/end_offset = -1"| L5["L5 · 人机裁决与意见书物理门禁<br/>adjudicate_finding() & generate_opinion()"]
    HUMAN["消保审查员 (Human-in-the-Loop)<br/>采纳 / 编辑后采纳 / 驳回误报 (乐观锁防并发竞态)"] --> L5
    L5 -->|"门禁铁律：① pending > 0 禁签同意上线<br/>② 仅 accepted/edited 准入 ③ 再改判自动使旧意见书失效"| DOC["《金融消费者权益保护审查意见书》"]

    EVAL_SET --> L6["L6 · 同源三模式评测与版本快照治理<br/>run_benchmark() & create_kb_snapshot()"]
    L5 -.->|"沉淀 adjudication_logs (原建议/终稿/驳回原因)<br/>可封存新 kb_version_snapshots 并记录下发时间与部门"| L6
```

---

## 二、 全局统一枚举与核心契约（前后端 & 评测同源）

为杜绝前后端、数据库与评测脚本出现命名分裂，全局强制锁定以下标准枚举：

- **发现项结论类型（`finding_type`）**：
  - `non_compliant`：明确不合规（触犯现行有效监管禁止性规定或缺失法定必含披露项）；
  - `needs_evidence`：依据不足 / 需补充核验（如提及息费或免违约金约定但送审未附产品合同无法按网络营销办法第 8 条核验一致性，或需人工核对投放版式显著性）；
  - `reminder`：规范性提示 / 护栏拦截后转人工核定依据提示。
- **检出通道（`source_channel`）**：`rule`（纯规则检出）| `llm`（纯模型语义检出）| `hybrid`（L2 规则与 L3 模型双重确认或护栏回退锚定）。
- **人工裁决状态（`human_decision`）**：`pending`（待处理）| `accepted`（直接采纳）| `edited`（编辑后采纳）| `rejected`（驳回误报）。
- **意见书审查结论（`conclusion`）**：`approve`（同意上线）| `conditional_approve`（有条件同意：落实修改/补齐依据后上线）| `return_for_revision`（退回修改）。

---

## 三、 分层职责、确定性算法与边界防御规范

### L0 · 场景与策略装配（`load_scene_profile`）

- **配置源与启动自检**：从 Git 版本化的 `backend/seeds/` 读取 `SceneProfile`、`RegulationClause[]`、`PenaltyCase[]` 与 `RuleDefinition[]`。服务启动时通过 `Pydantic v2` 执行**跨文件引用完整性强校验**（每条规则引用的 `target_clause_id` 与 `related_penalty_id` 必须真实存在且业态作用域一致），计算策略包整体 `SHA-256`，幂等注册为基线版本快照 `KBS-BASELINE-V1`（`KB-2026.12.v1.0-baseline`）。
- **MVP 消费贷场景配置（`retail_consumer_loan_v1`）**：
  - `allowed_scopes`: `["general_banking_cp", "retail_loan", "network_marketing"]`（数据库/内存双重隔离 `wealth_agency` 资管代销、`insurance` 保险及 `draft_reference` 未生效征求意见稿）；
  - `required_attachments`: `[{"code": "product_contract", "name": "个人消费贷款合同"}, {"code": "fee_schedule", "name": "服务收费公示表"}]`；
  - `confidence_threshold`: `8.0`（**严格限定作用域**：详见 L4 第 4 节）。
- **可复现性锁定**：预置 3 份边界样本演示与 L6 评测运行默认显式锁定基线快照 `kb_snapshot_id = "KBS-BASELINE-V1"`，确保任何后续子库修订草案绝不污染基准对比。

---

### L1 · 材料接入与前置校验（`ingest_submission`）

- **标准多材料入口契约（禁用无证据布尔放行开关）**：
  - 接口接收 `materials: list[MaterialInput]`（`role = "primary_marketing_text"` 为首期必选主文本；预留 `"product_contract"` 与 `"fee_schedule"` 附件槽位）。
  - **准确率护栏**：首期 P0 仅解析营销主文本，**不设“仅凭勾选布尔开关即豁免合同核验”的捷径**——只要未实际解析并比对底层产品合同条款文本，凡涉及网络营销办法第 8 条须与合同逐项核对的具体息费减免、授信参数承诺，统一保持 `needs_evidence` 输出并点明待核对的合同条款，杜绝无证据放行。
- **空文本与极短文本前置拦截（HTTP 422 Guard）**：
  1. 执行换行符统一（`\r\n` / `\r` ➔ `\n`），冻结生成不可变 `raw_text` 与 `content_sha256`；
  2. **硬门禁**：若 `len(raw_text.strip()) < 20`（含全空白符或零字节 `.txt`），**立即在 L1 终止并返回 `HTTP 422 Unprocessable Entity`（错误码 `SUBMISSION_TEXT_TOO_SHORT`）**，严禁将空文本送入 L2/L3 以防模型幻觉与失配异常。
- **不可变版本行模型**：每次送审或文本修改重新送审均写入一条全新的不可变 `submissions` 版本行（用 `submission_group_id + revision_no` 串联版本演进），彻底消除原地覆盖原文导致的字符偏移错位。

---

### L2 · 确定性规则与要件初筛（`run_rule_sieve`）

- **职责**：输出候选风险信号 `RuleSignal[]`（含精确 `[start_offset, end_offset)` 与关联 `target_clause_id`）：
  1. **禁用诱导词算子（`LexiconOperator`）**：匹配《金融产品网络营销管理办法》（八部门公告〔2026〕第9号）**第十条第（七）项**禁用词（“低风险”“低门槛”“秒到账”“高收益”“低利率”“无成本”等）及绝对化审批承诺词；
     - **同分句边界否定线索嗅探（Sub-Clause Bounded Negation Cue）**：仅在命中词前序**同一分句内**（严禁跨越 `，。！？；\n` 等句读边界，防止如“无需抵押，秒到账”中前句的“无”污染后句的“秒到账”）检测否定/免责引导词（“不承诺”“并非”“不以任何”“严禁”等）。**注意**：在 `Baseline-1 (rule_only)` 中保持纯确定性关键词检出不做豁免；在 `Ours` 中，`negation_suspected = True` 仅作为供 L3 重点核查语境的线索，L2 绝不自行静默豁免红线词。
  2. **必含年化利率算子（`DisclosureOperator`）**：依据 2022 年第 9 号令**第二十二条**，当检测到日息、月息、万元日息、优惠利率等计息表达但全文未明示年化利率时，锚定该计息表述区间产出缺失年化利率信号。
  3. **合同要件一致性触发算子（`PrerequisiteOperator`）**：依据《金融产品网络营销管理办法》**第八条**，当检测到具体息费减免（如“免收提前还款违约金”）、具体授信条件或“按贷款合同执行”表述且未随附可核验的产品合同文本时，锚定对应表述产出 `needs_evidence` 候选信号。

---

### L3 · 受控知识装配与模型推理（`run_llm_harness`）

- **受控法条隔离注入**：仅注入 `effective_status == "effective"` 且 `applicable_scopes` 命中 `SceneProfile.allowed_scopes` 的法规原文。
- **结构化输出契约（强制重复短语定位锚点）**：要求模型在 JSON 模式（`response_format={"type": "json_object"}`）下返回：
  - `findings[]`：每项必含 `finding_type` (`non_compliant` | `needs_evidence` | `reminder`)、`severity`、`confidence_score` (`1.0~10.0`)、`clause_id`、`exact_quote`（原文逐字子串）、**`occurrence_index: int`（该子串在原文中从 `0` 起算的出现次序）**、**`context_snippet: str`（包含该子串的前后约 30 字原文片段）**、`analysis`、`suggested_fix`；
  - `suppressed_signals[]`：对 L2 传入但经上下文确认为否定/免责合规提示的 `rule_id + matched_text` 显式给出消歧豁免理由。
- **模型参数与轨迹留痕**：
  - 统一接入 `deepseek-flash`，在线审查与评测均锁定确定性温度 `temperature = 0.0`、`max_tokens = 4096`（防内置思考 `reasoning_content` 挤占 JSON 输出）；
  - 每次调用如实记录请求 `requested_model` 与服务端实际返回的 `response_model`；完整 Prompt、`reasoning_content` 与原始报文写入外置 Append-Only `data/traces/<execution_id>.jsonl`。

---

### L4 · 后置确定性护栏与证据对齐（`run_post_guardrails`）

对模型原始输出执行四道**零静默吞信号、100% 确定可复现**的代码护栏：

1. **条款存在性与适用性护栏 + 阻断伪造依据原则（`ExistenceAndApplicabilityGuard`）**：
   - 校验模型输出的 `clause_id` 是否存在于本地受控库、是否为 `effective` 现行有效、且 `applicable_scopes` 与当前 `SceneProfile.allowed_scopes` 有交集。
   - **拦截与处置铁律（既不静默吞掉风险提示，也严禁自动猜测换引其他法条把错引包装成有效法律结论）**：
     - 一旦模型引用未通过存在性或适用性校验，必先记录 `guardrail_event`（标注 `non_existent_clause_blocked` 或 `inapplicable_clause_blocked` 及原错误法条）；
     - 若该文本区间已被 L2 确定性规则独立命中，保留 L2 自身确定性规则产出的发现项（依据 L2 规则自身绑定的已核验条款）；
     - 对于纯模型产出但引用校验失败的条目，**立即阻断该条法律定性结论**：严禁按前缀自动替换为其他法条，统一将 `clause_id` 置 `None`、降级为 `finding_type = "reminder"`，并显式输出 `legal_basis_label = "【模型原引法条未通过存在性/适用性护栏校验，已阻断自动定性，请审查员人工核定依据】"`。
2. **重复短语确定性坐标锚定护栏（`QuoteGroundingGuard`）**：
   - 针对 `exact_quote` 在不可变 `raw_text` 中可能出现 0 次、1 次或多次（如“低利率”“免违约金”重复出现）的情形，按以下确定性算法计算偏移：
     - 用 `re.finditer(re.escape(exact_quote), raw_text)` 获取全部非重叠匹配列表 `matches`；
     - **单次命中（`len(matches) == 1`）**：直接取 `matches[0]` 的 `(start, end)`，置 `quote_verified = 1`；
     - **多次重复命中（`len(matches) >= 2`）**：
       1. 若 `context_snippet` 非空且在 `raw_text` 中精确匹配，筛选落在 `context_snippet` 区间内的 `match`；若唯一则直接采用；
       2. 否则校验 `0 <= occurrence_index < len(matches)`：若在界内，先对比各候选匹配前后 25 字符窗口与 `context_snippet` 的字符重合度（若 `context_snippet` 有效且存在严格最高重合候选则优先采用，无 `context_snippet` 或平局则严格取 `matches[occurrence_index]`）；
       3. 若 `occurrence_index` 越界，取与 `context_snippet` 编辑距离最小（平局取最小下标）的候选匹配；
     - **零命中（`len(matches) == 0`）**：执行空白符折叠与全半角标点归一化映射反查原始偏移；若仍无法精确映射，**原子置 `quote_verified = 0, start_offset = -1, end_offset = -1`**（绝不写入 `NULL`）。
3. **置信度阈值精确过滤护栏（`ConfidenceThresholdGuard`）**：
   - **严格限定过滤范围**：`SceneProfile.confidence_threshold`（默认 `8.0`）**仅对同时满足 `source_channel == "llm"` 且 `finding_type == "non_compliant"` 的纯模型推测项生效**（低于阈值项移入轨迹日志 `low_confidence_filtered`）；
   - **豁免铁律**：`source_channel` 为 `"rule"` 或 `"hybrid"` 的发现项，以及所有 `finding_type` 为 `"needs_evidence"` 或 `"reminder"` 的发现项，**一律豁免阈值过滤**，防止误杀合理的“依据不足”提示。
4. **通道融合与异常降级保底（`MergeAndFallback`）**：
   - 先执行 `QuoteGroundingGuard` 再做区间重叠融合：L2 与 L3 指向同一文本区间与同一法规维度时合并为 `source_channel = "hybrid"`；L2 信号未被 L3 显式列入 `suppressed_signals` 时作为 `source_channel = "rule"` 保底保留；若 L3 API 超时或解析失败，自动平滑降级输出全部 L2 确定性发现并置 `degraded_mode = 1`。

---

### L5 · 人机协同裁决与意见书物理门禁（`AdjudicationGate` & `OpinionBuilder`）

1. **乐观锁防双击并发竞态**：
   - 每条 `audit_findings` 维护递增 `decision_version`；裁决更新必须携带当前版本号做 `WHERE finding_id = ? AND decision_version = ?` 原子更新，失配返回 `HTTP 409 Conflict`。
2. **裁决变更自动联动使旧意见书失效**：
   - 若当前 `execution_id` 下已生成过《消保审查意见书》，审查员后续对任意发现项修改了 `human_decision` 或 `human_final_fix`，后端在**同一数据库事务**中将该意见书标记为 `is_invalidated = 1` 并写入失效原因，前端立即展示“裁决已变更，请重新生成意见书”警告横幅并锁死下发动作。
3. **意见书生成双门禁（服务端强制读取已落库裁决）**：
   - **门禁一（未决项阻断“同意上线”）**：服务端实时核查该 `execution_id` 下的 `pending` 项数量。**只要 `pending_count > 0`，严禁推荐或签发 `approve`（同意上线）**，正式签发/下发接口直接拒绝（`HTTP 400 PENDING_FINDINGS_REMAIN`），防止因当前已确认数为 0 而误放行未审完材料。
   - **门禁二（正文准入白名单）**：意见书正文 `confirmed_items` **物理仅纳入 `human_decision IN ('accepted', 'edited')` 的项**；其中 `edited` 项严格采用审查员确认的最终文本 `human_final_fix`；`rejected` 与 `pending` 项 0 混入。

---

### L6 · 同源三模式评测与版本快照校验（`EvalRunner`）

1. **物理分文件隔离与快照硬锁定**：
   - 前端 `/api/bootstrap` **仅读取** `preset_samples.json`（3 份工作台演示样本）；`eval_assertions.json` 中的人工金标仅供离线外部评分器读取，绝不流入在线审查链路；
   - `eval_assertions.json` 顶层 `meta` 显式锁定 `locked_kb_snapshot_id: "KBS-BASELINE-V1"` 与 `locked_kb_sha256`；`run_eval.py` 启动时强制核验当前受控快照 ID 及内容哈希与 `meta` 完全一致，不一致立即中止报错，彻底杜绝评测条件漂移。
2. **先冻结断言与外部统一评分器，再跑三组同源对照**：
   - **Mode 1 (`rule_only`)**：仅跑 `L1 ➔ L2` 纯确定性关键词与披露/要件规则（无否定消歧、无大模型）；
   - **Mode 2 (`raw_llm`)**：跑 `L1 ➔ 单次裸调 deepseek-flash (temperature=0.0)`，绕开法规注入、L2 规则线索与 L4 后置修正，且强制置 `confidence_threshold = 0.0` 全量直出；
   - **Mode 3 (`controlled_harness`)**：跑工作台实际使用的 `Ours` 统一入口（同样锁定 `deepseek-flash` 与 `temperature = 0.0`）；
   - **统一外部判分**：三组输出统一交由同一个独立外部评分器计算指标，完整保存原始输出、`requested_model`、`response_model`、策略与测试集 SHA-256、耗时与失败状态。
3. **分母同源透明与故障注入独立分列**：
   - 每项指标均显式记录实际适用分子与分母（无适用输出时记为 `NULL / N/A`）；
   - **故意错引法条的故障注入用例**存放在评测文件独立的 `fault_injections` 字段中，单独验证并报告 L4 护栏是否成功阻断，**三组 12 条主评测质量指标的分母均严格排除该故障注入项**，且绝不将其冒充真实评测 Badcase；
   - 真实评测暴露的 Badcase 完整保留首次原始输出；若据此修复策略，保留首次结果并将复跑结果单列。

---

## 四、 单端口托管与路由挂载硬约束（交付与验收规范）

为支持“开发态 Vite (`:5173`) 代理 `/api` ➔ `:8000`、交付态单 Python 进程直接托管 `frontend/dist`”，`backend/app/main.py` 强制遵守三条工程铁律：

1. **基于 `__file__` 解析绝对路径**：所有种子目录（`seeds/`）、运行数据目录（`data/`）及前端构建产物目录（`frontend/dist`）均基于 `Path(__file__).resolve()` 定位，禁止依赖当前工作目录 `os.getcwd()`，确保从仓库根目录以外任意路径启动均正常工作。
2. **先注册 `/api` 路由、再设置未知 `/api/*` JSON 404 兜底、最后挂载 `StaticFiles`**：
   ```python
   # IMPORTANT: API routers MUST be registered before StaticFiles mount
   app.include_router(api_router, prefix="/api")

   @app.api_route("/api/{unmatched_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
   async def api_not_found(unmatched_path: str):
       raise HTTPException(status_code=404, detail=f"API route /api/{unmatched_path} not found")

   # StaticFiles MUST come last so it never intercepts /api/* requests
   if dist_path.exists():
       app.mount("/", StaticFiles(directory=str(dist_path), html=True), name="frontend")
   ```
3. **预览与签发分离**：意见书接口允许在审查过程中实时预览当前已确认（`accepted` / `edited`）条目，但只要 `pending_count > 0`，服务端锁死正式签发动作并禁止输出“同意上线”结论。
