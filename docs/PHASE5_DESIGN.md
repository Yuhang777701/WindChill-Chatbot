# Phase 5：当前实现核查与分任务内容策略设计

日期：2026-11-16。状态：**S0–S5 已实施，最终离线 suite 431/431；S6 门槛已核查，算法实验 blocked/pending，线上及业务验收仍待完成**。

## 0. 范围、证据等级与检查方法

本节记录最初设计核查轮次的范围：当时只新增本文档，不修改业务代码、
测试及断言、既有 baseline、配置和真实状态，也不执行真实模型请求、
Windchill 查询、写操作、去重、迁移或重启。
后续单独批准的 S0、S1 实施与验收结果见第 6 节；它们不改变当前回答策略。
后续连续实施授权见 [执行指令](../PHASE5_EXECUTION.md)；最新实现、限制及逐步测试
以 [进度记录](./PHASE5_PROGRESS.md) 为准。S2 引入显式总结路径，不修改旧计划的回放语义。
最终范围、默认策略、实际保留输入指标与未验收项目见
[实施报告](./PHASE5_IMPLEMENTATION_REPORT.md)。本文原始调用链及 S0/S1 停止点保留为历史核查记录，
不能取代后续实现状态。

先阅读了 [ROADMAP](../ROADMAP.md)、[demo 使用说明](../demo/README.md)、
[架构说明](./ARCHITECTURE.md)，再核对实际源码、留存对话、快照和原件。
初始核查时 HEAD 为 `c610f27`，工作区已有未提交的存储修正；**本核查以工作区实际代码为准，
不是仅以该提交或文档描述为准**。既有改动保持不动。

本文统一使用以下等级：

- **[事实]**：源码可直接验证，或本轮只读执行得到的结果。
- **[确认问题]**：存在可定位的实现缺口，或已经离线复现的失败机制。
- **[待验证]**：缺少对应请求、完整日志、原文对照或业务标注，不能认定根因。
- **[建议]**：未来实现方案和候选验收标准，尚未生效。

真实状态检查限于当前项目 `demo/state/wrs-chat`。SQLite 使用
`mode=ro&immutable=1` 读取，读取时未发现 library WAL 文件；没有实例化可能建表、
导入缓存或写入存储的 `DocumentLibrary` / `SQLiteStore`。快照引用在内存中按
origin、引用校验和、block ID 列表还原。解析和证据选择重放不调用网络、不保存结果。
未再次运行完整测试：本轮为文档任务，完整测试还可能生成缓存或产物。
此前文档中的“322 项通过”是历史结果，不是本轮新测试结果。

11 月 13 日发生过模型网关间歇性超时，但那不证明 11 月 16 日仍有同一故障，
更不能用来解释已经确定的内容选择问题。

## 1. 当前真实调用链

### 1.1 公共入口、路由和持久化

**[事实]** WRS 正常启动路径为
[main](../demo/app.py#L388) →
`WrsConversation(..., lambda data: create_service(data, semantic=False, ...))`。
HTTP 问题经 [LocalHandler.do_POST](../demo/app.py#L251) 的 `/api/chat` 分支进入
[WrsConversation.ask](../demo/wrs_chat.py#L275) →
[_ask](../demo/wrs_chat.py#L888)：

1. 加载环境隔离的会话，整理已验证事实、active selections、直接关系、library 元数据、
   最近四个成功回答的摘要。
2. [ModelClient.plan](../demo/llm.py#L552) 返回 WRS JSON plan；
   [validate_wrs_plan](../demo/wrs_chat.py#L163) 检查任务、编号、版本和方向。
3. [_answer](../demo/wrs_chat.py#L680) 分派内容任务；多根元数据/关系走独立
   `tool_task`，不应把它当成内容总结器。
4. 内容分析统一进入 [_run_analysis](../demo/wrs_chat.py#L459)，建立
   `ChatService`，传入已确定的内部 plan，不再执行第二次普通路由。
5. [ChatService.ask](../demo/chat.py#L714) →
   [EvidenceIndex.context](../demo/chat.py#L280) →
   [ModelClient.complete](../demo/llm.py#L761) →
   引用/结构校验 → 保存 analysis session → 保存 WRS turn。
6. [renderAnswer](../demo/web/app.js#L250) 显示回答和引用；比较另外显示完整 scoped diff。
   `/api/case` 经 [snapshot](../demo/wrs_chat.py#L244) 检查会话所有权并还原历史快照。

原件路径共用 [CachedClient.download](../demo/wrs_chat.py#L100) →
library 精确版本选择、来源身份和哈希校验；已存在则直接使用共享原件路径。
缺失才调用 [WrsClient.download/store_file](../demo/wrs.py#L384) 下载，
再由 [ContentAcquisition.acquire](../demo/content.py#L51) →
[extract_document](../demo/content.py#L22) → DocumentStore 命中或 extractor 执行。
不是每次问题都重新下载/重新解析；refresh 检查元数据也不等于重传原件。

[reference_case / restore_case](../demo/library.py#L152) 保存/还原共享历史文档引用；
源身份为 origin + number + exact version + SHA-256。正文 block 与源引用并不属于
某次检索的临时 chunk。来源 ID 当前为 `document_id:block_id`，其完整身份还需
结合快照、来源环境及原文哈希，不能仅按字符串跨环境合并。

### 1.2 文档总结

**[事实]** 没有独立的 `document_summary` 路由。总结与定向问答都使用
`document_qa`：

```text
问题 → WRS plan(document_qa，多个 selections)
 → _library_answer 或 _selections + prepare_documents
 → ContentAcquisition / 已存解析结果
 → EvidenceIndex.context 的 overview 正则与抽样分支
 → complete 的普通 QA prompt/schema
 → validate_answer → 普通 QA 输出
```

[_library_answer](../demo/wrs_chat.py#L628) 可以离线使用已存版本；
否则 [prepare_documents](../demo/wrs.py#L443) 获取每个精确版本。
若请求的是“最新”，是否执行 live metadata 取决于 freshness 与所走路径；
library 中无版本选择表示最新**已保存**版本，不自动等同 live latest。

overview 判定发生在使用 `plan.query` 替换问题之前，依据用户原始问题的正则，
包括 `summarize/summary/overview`、“概述/概括/主要内容/讲什么”等。
**裸“总结”不在该正则中**；不能假定模型 query 含 summarize 就会启用 overview。

抽样策略见 [context 的 QA 分支](../demo/chat.py#L476)：

- 每份文档种子数 `max(1, 24 // 文档数)`。
- 先取开头 `min(6, 每份配额)` 个 block，再尝试 purpose/scope/objective/
  introduction 等命中及后两个 block，最后尝试均匀采样。
- 再追加每个种子的前后一个 block；种子整体先于追加邻居。
- 最终只考虑前 24 项，且所有文档共用 23,000 个**文本字符**预算。
- **四份及以上时，每份配额至多六个，开头已经占满，后两种抽样实际上没有空位。**
  这不是结构覆盖，更没有正文/修订记录分类。

**[确认问题]** 总结没有独立输出契约：QA 的 `documents=[]`、
`required_document_ids=[]`。只要有来源就要求总体引用，但不强制每个请求文档
都有单独摘要或明确失败状态，也不校验每个正文主题是否覆盖。
“所有文件下载成功”与“所有文件内容总结完成”是两件事。

### 1.3 定向问答

**[事实]** 获取/解析路径与总结共用，但未命中 overview 时：

```text
问题 → plan(document_qa，独立检索 query，精确 selections)
 → library / prepare_documents / 可用 snapshot
 → EvidenceIndex._rank(query, 所有选中文档, limit=8)
 → ±1 block 扩展 → 前24项 / 共23,000字符
 → QA LLM → source ID/结构校验 → 回答及引用
```

[_rank](../demo/chat.py#L253) 在正常 WRS 中是词法排序。Top-8 是跨选中文档的
**总数**，不是每文档八条；没有多文档最低配额。邻居按扁平序号取，不识别同节、
表头、例外从句或正文边界。coverage 只为真正保留了来源的文档生成。

[validate_answer](../demo/chat.py#L148) 限制引用必须存在于本次 sources，
QA 不得输出 parent_changes/impact cards。有 sources 时必须有总体引用；
**不做“每句话是否被原文语义支持”的确定性验证**。

[_answer 的 follow_up 分支](../demo/wrs_chat.py#L686) 另有重要区别：
`follow_up` 复用上一成功回答的 sources，不重新检索；想补充新事实应由路由选择
新的 `document_qa`。不能把“继续解释”自动视为已扫描全文。

### 1.4 版本比较

**[事实]**

```text
问题 → plan(change_summary)
 → library 两个明确版本，或 live resolve/latest_major_pair
 → prepare_case(两个父版本，无 children)
 → analysis.build → analysis.compare → word_diff
 → context(change_summary，直接使用 scoped changes，无 Top-K 检索)
 → 比较专用 prompt/schema → 来源绑定/全量 change coverage 校验
 → 主题概览 + 可展开确定性原始 diff
```

[compare](../demo/analysis.py#L91) 的真实对齐：

- DOC/DOCX/PDF 和非双 XLSX：按**全篇有序 block 文本**执行
  `SequenceMatcher(autojunk=False)`，不是章节对齐；不做语义移动识别。
- 双 XLSX：按 sheet name + **物理行号**匹配，每个改变行独立成差异；
  不是业务键/零件号对齐，插行可能造成大量伪 replace。
- [word_diff](../demo/analysis.py#L32) 在每个 hunk 内对空白/非空白 token 做确定性 diff。
- 通常使用 generic 分类，仅区分 editorial/content；只有特定调用条件及双侧
  SHA-256 匹配的历史 ST1126-2 样例才应用特例分类。显式 library pair 不自动取得
  这个样例分类。不能把 offset 特例推广成通用章节识别。

[prepare_case](../demo/wrs.py#L490) 在**构建完整 diff 以后**检查 raw changes > 40，
超限明确报错，不是静默取前 40；单个 hunk 的长度、比较输入 token 数没有独立上限。
普通 local build 没有同一位置的 WRS 40-change 前置保护。

比较输入只发 substantive 原文，secondary kinds 发数量并由服务绑定说明；
完整 scoped raw changes 留在 turn。WRS 启用 strict comparison coverage，
每个 scoped substantive CHG 必须且只能分到一个主题；替换必须保留 old/new 双侧来源。
最多六个主要主题，每侧不超过 60 个空白分隔“词”（不是 tokenizer token，
也不是中文字数）。这些校验验证对齐后结果的结构，不验证对齐本身正确。

### 1.5 Parent → Child 影响分析

**[事实]**

```text
问题 → plan(impact_analysis)
 → _pair 取得父 old/new；_tree 取得 new 的直接下游
 → _selections 验证 Child 属于该关系及精确版本
 → prepare_case(两个 Parent + 选定 Children)
 → 确定性 Parent diff
 → 每个 Parent change × 每个 Child 独立检索
 → change_evidence 映射 → LLM 解释 → 双侧来源绑定/校验
 → 各 Child 卡片及 coverage
```

关系读取是直接层；downstream 对应 where-used/Structure ancestors，不是递归影响图。
默认选择 latest 两个不同字母 revision，再取各自最新可见 iteration；
状态不是 released-only 筛选。关系不能自动证明业务影响。

[change_query](../demo/retrieval.py#L34) 包含 change 标题、行动提示、old/new 原文及
父差异前后邻居；context 再加入问题，避免只拿泛化问题查 Child。

当前预算需区分调用方，不能笼统称“所有影响分析 Top-2”：

- [context](../demo/chat.py#L550) 在显式 child IDs 下每个 change/child 取 **Top-3**，
  每个 Child 23,000 字符。
- 内部 plan 无显式 IDs 的 all-children 分支才是 **Top-2 / 每 Child 6,500 字符**。
- **正常 WRS 即使请求全部直接下游，也会解析为 selections 并把 child IDs 传入
  `_run_analysis`，因此通常走 Top-3 / 23,000 分支。**
- Child 没有与 QA 相同的 ±1 邻居扩展；候选按 rank → change → child 轮转装包，
  重复 block 不重复扣字符，但可映射到多个 change。
- Parent 所选 change 正文/邻居没有统一总字符预算；Child 每份预算也不是总输入 token 上限。

[bind_impact_sources](../demo/llm.py#L254) 在 WRS 中按模型选定的 change/child
映射绑定双侧 sources；[validate_answer](../demo/chat.py#L148) 检查该映射、同一 Child、
父 change 报告、每个必需 Child 的卡片。空证据必须 insufficient_evidence，
不能声称具体影响。四份以上 Child 时每份最多三个 relevant areas/impacts。
**来源存在/绑定正确不等于存在冲突，也不等于已检查全部条款。**

## 2. 当前限制与是否显式报告

除注明外均为当前默认值；不是未来推荐参数。

| 层 | 当前限制/预算 | 超限或遗漏的真实行为 |
|---|---|---|
| 问题及 query | 6,000 字符；clarification 1,000 字符 | 校验报错 |
| 内容获取 | `WC_MAX_CONTENT_DOCUMENTS=12` | 明确拒绝，非静默裁剪 |
| 比较/影响 | 两个 Parent；`WC_MAX_IMPACT_CHILDREN=10`；总数同时受 12 限制 | 明确报错；不自动分批 |
| 原件/解析 | 每格式默认 20 MiB；ZIP 5,000项/64 MiB 解包；XLSX 100,000行/1,024列；PDF 2,000页 | 明确报错；混合 PDF 的无文本页列警告；纯无文本/加密 PDF 明确失败，无 OCR |
| 关系/版本 | 直接层最多200边；metadata集合最多200条/10页；exact ID每批25 | 不完整/超限报错；不能视为完整树 |
| 通用 WRS diff | raw changes最多40，先计算再检查 | 明确拒绝；不是局部 diff 成功 |
| QA/总结种子 | QA全局Top-8；overview共24按文档整除分配 | 不报“Top-K超限”；属于抽样。overview的开头偏置无专门告警 |
| QA上下文 | ±1；只看 expanded 前24项；共23,000原文字符 | 超长block直接跳过，24项以后不再考虑；无逐项 omitted reason |
| QA coverage | 只列有来源的文档；无每文档必需输出 | 缺失文档无必然错误；UI仅通用“selected excerpts”提示，不保证展示所有遗漏 |
| 影响检索 | 每change/child Top-3或2；每Child 23,000或6,500字符 | 预算不够跳过；保存coverage/空映射，但无逐项截断原因 |
| 历史事实 | `VerifiedEvidence.context` 共24,000序列化字符 | 返回 omitted_records，存储事实未删除；新结论仍需本次来源 |
| 历史回答 | WRS路由最近4个成功turn摘要；生成最近3个成功turn，最多6条message | 摘要切片无逐项提示；旧完整会话仍保存。不是无限历史上下文 |
| 生成历史长度 | 普通摘要每turn最多3,500字符；证据型follow-up最多16,000字符 | 切片，不是token预算 |
| 模型输出 | WRS route 1,600 tokens/60秒；local route 1,200/30秒；比较6,500；普通QA 6,500；至少4个required children或changes>12时10,000 | 非stop finish_reason报错；七文档QA的required IDs为空，通常仍是6,500 |
| 生成/响应 | 默认每次生成100秒；响应读取上限2,000,000字节；通用数组校验最多40项、未另设时单文本最多12,000字符 | 明确错误；一次校验纠正，不对网络错误自动重试。特定temperature=400仅允许协议兼容重发 |
| embedding | 每批1–192个输入，每个最多20,000字符；512维；请求最多30秒 | 明确失败；没有长block自动切片；仅配置模型不代表WRS已启用 |
| 总输入token | 无统一token计数、上下文装包器或历史+schema+来源总预算 | 不会预先准确报告超窗范围；可能直到模型拒绝才失败；未保存provider usage |
| 外层等待 | WRS单工作线程；future等280秒，浏览器290秒 | 明确提示仍在处理/超时；future超时不等于后台任务已取消 |

配置来源见 [ContentPolicy](../demo/content_config.py#L8)；
token/传输见 [ModelClient](../demo/llm.py#L629)；
存量事实预算见 [VerifiedEvidence](../demo/evidence.py#L38)。

**[确认问题]** “有通用抽样提示”不能等同于“有明确遗漏清单”。目前无法从所有成功
输出中区分未命中、被Top-K挤出、邻居截断、超字符预算和未被模型采用。
token限制也不能用23,000字符或文件页数作替代。

## 3. WRS 与 evaluation harness：共用与偏差

**[事实]** 本轮安全读取的配置为 OpenAI-compatible、chat `azure/gpt-6-luna`，
embedding `azure/text-embedding-3-small`、512维。
这是当前文件/本次进程可解析配置，不是历史每个turn的配置证明，也不代表启用 embedding。

| 维度 | 正常 WRS 运行路径 | 当前 harness |
|---|---|---|
| 入口与任务 | 自然语言plan后执行QA/比较/影响 | [evaluate](../demo/evaluate_retrieval.py#L154)，使用预写query/target，不路由 |
| retrieval mode | startup显式`semantic=False`，`EvidenceIndex` lexical-only；overview和比较还会绕过词法检索 | lexical / semantic / hybrid三种；semantic/hybrid CLI需要`--live` |
| embedding model | 本路径不建HybridEvidenceIndex，不调用embedding | HybridEvidenceIndex与实际配置；保留baseline为text-embedding-3-small/512维 |
| 索引单位 | DOCX正文/表格单元格paragraph；DOC主流段；XLSX物理行带列名；PDF页内按空行分段，可能整页一block | 同一文档block表示；向量输入是block原文，没有统一`document > section`前缀 |
| 语料 | 该次准备的精确文档/版本，来源环境隔离；IDF取该case全部block | 默认历史local case，缺失N/AY走明确授权的冻结fixture；不是当前M/AV，也不是live WRS corpus |
| 过滤 | QA选定文档；影响按直接关系、精确Child及change；无正文/修订记录过滤 | 每case只在一个指定target document内排名；校验source hash/版本/expected anchors；不是自动发现Child |
| 词法算法 | EvidenceIndex._rank：ASCII/数字token，至少两个命中；d2000前缀/effectivity可单命中；按IDF计分 | lexical直接调用同一函数，底层相同；中文不做分词，WRS可能借plan.query转成英文，但不保证 |
| semantic/hybrid算法 | 正常WRS不执行 | semantic为归一化向量点积、floor0.2；hybrid调用同一生产ranker：RRF 0.45/0.55、分母60；其词法分量与纯lexical计分公式不同 |
| Top-K | QA全局8；overview24分摊；影响每pair3/2；比较无检索Top-K | 先给rank limit=该target全部block数；报告R@1/3/5/10、全eligible排名的MRR |
| query | QA用路由query；影响用问题+change old/new+父邻居 | 直接使用case.query；parent_change字段用于元数据/存在性核验，不自动生成change_query |
| 上下文扩展 | QA ±1；影响有父邻居但Child不扩展；比较直接传diff | 无邻居扩展、证据装包或生成 |
| 证据预算 | QA24项/23k字符、影响每Child字符预算、生成history等 | 只排种子，没有这些生成证据预算；embedding输入限制仍存在 |
| 校验/输出 | 引用、必需Child、双侧映射、比较覆盖、持久化/UI | expected blocks/locations、版本/hash校验；只保存检索指标，不生成答案、不评impact标签 |

共用不等于端到端一致：共用的是 block、tokenizer、底层ranker和向量实现；
query构造、语料分布、过滤范围、Top-K、装包、路由和验证不是同一个实验条件。
现有 [parity测试](../demo/test_evaluation.py#L154) 证明底层排序调用一致，
不证明 WRS 七文档总结或影响结论质量。

[既有baseline](../demo/evaluation/baselines/20261112T050852.954625Z-6f2405876dc6c9d48505.json)
保持不变，SHA-256：
`f92f75706e7c05732664f45843eceb00f320a85e782a3195b7d2c67ed70d46af`。

| 模式 | R@1 | R@3 | R@5 | R@10 | MRR | label-relative FP@10 |
|---|---:|---:|---:|---:|---:|---:|
| Lexical | 0% | 20% | 40% | 40% | .1500 | 22 |
| Semantic | 0% | 40% | 40% | 60% | .2579 | 47 |
| Hybrid | 0% | 60% | 60% | 80% | .3063 | 46 |

五个developer smoke labels主要是单条款问答，并不覆盖摘要结构、七文档输出、
DOC正文可见性、版本对齐或影响判断。FP是“不在已标注集合”，不是业务已判定错误。
**不能用这张表作为当前WRS质量，也不能用Recall提升代替摘要/影响质量验收。**

## 4. ST1126-2 AD.9 七份直接下游真实案例

### 4.1 可定位的留存证据

**[事实]** 本轮找到一个与请求直接对应的七文档总结：

- 会话 `79f8c917df2a479084dd29980ec29b2d`，环境windchilldev。
- 前两轮分别count/list，根版本AD.9；第三轮问题：
  “can you check the newest version of these 7 files and summarize the 7 content of these files”。
- turn `3a1e3420463d47dd9972d84a86a4d016`，
  时间 `2026-11-16T01:13:48.891750+00:00`，耗时32,415ms。
- 路由document_qa、freshness=refresh、七个selection均无显式版本；
  最终解析为下表版本。七份execution files均为library复用，不是新下载。
- 快照 `7b89acb18b1603889a5e`。
- 按留存内部plan离线重放当前 `EvidenceIndex.context`，**24个source ID的顺序及
  原文逐项完全相同**。当前sources正文合计仅 **526字符**，远未耗尽23k字符预算。
  该数不包括另行传入的verified facts/history，不能当作整个prompt大小。

| 文档 | 已解析blocks | 实际进入当前sources |
|---|---:|---|
| 10404100 V.4 | 182 | P0001–P0004：审批开头 |
| RPSGL001 AC.6 | 206 | P0001–P0004：标题/编号 |
| D0000153955 AH.3 | 381 | P0001–P0004：PCA/当前修订封面 |
| FMITW015 D.6 | 121 | P0001–P0003：标题/编号标签 |
| CC0302 AE.4 | 228 | P0001–P0003：审批开头 |
| RQIDC001 AV.4 | 659 | P0001–P0003：标题/编号标签 |
| QPR00029 M.8 | 144 | P0001–P0003：审批开头 |

**[确认问题]** 七文档配额为 `24//7=3`，每份前三个开头block占满种子；
再加邻居只让顺序靠前的三份得到第四个block。此次正文选不进来是可重放的
**overview选择/分配机制缺陷**，不是“23k字符太小”，也不是embedding召回失败。
留存答案明确承认只获得封面摘录，无法总结实质内容；状态complete仅证明处理成功，
不意味着用户的总结目标已满足。

### 4.2 FMITW015 D.6 分层定位

| 阶段 | 本轮证据与判断 |
|---|---|
| 下载/复用 | **[事实]** library原件存在，3,540,992字节；SHA-256为`64b115202856954b97bbed34776a674f0d8cb9fb7d7e64c7e4114b7a333adae5`，与记录一致。目标turn是library复用。不能归因为“文件没有下载” |
| 转换 | **[事实]** 当前没有DOC→DOCX、Word/LibreOffice转换步骤；由`extract_doc`直接读取OLE piece table。不能把没有正文一律称为“转换失败” |
| 解析 | **[事实]** 本轮对该原件直接重解析得到121个block、6,115字符，与已存block ID和文本完全一致；P0045/46为PURPOSE/正文，P0047/48为SCOPE/正文，P0085有PROCEDURE。不是整份DOC只有标题 |
| 解析完整性 | **[待验证]** 主文本存在不证明版式/文本框/表格完整。当前明确不读独立textbox、页眉页脚、图像，表格结构丢失。尚未用Word原文逐页对照，不能保证所有业务正文都提取 |
| 索引 | **[事实]** 已存`doc-1`解析结果及历史文档；library的block_vectors当时为0行，正常WRS本就未启用向量检索。此处“没有向量”不等于解析文本未索引，也不说明其他state DB无向量 |
| 召回/选择 | **[确认问题]** 此七文总结用overview抽样，不执行向量/词法种子排名；只选P0001–3。正文在解析层但没进入本轮sources |
| 单文对照 | **[事实]** 仅用相同存储文档，在内存执行“What is FMITW015 D.6 about?”的单文overview，24个来源中包含P0046/P0048。不调用LLM；证明当前选择器在不同scope下可以送出正文 |
| 生成/呈现 | **[待验证]** 本轮未重新生成模型回答；用户所说每次都没有正文的全部追问链未定位。不能保证单文重试一定有正确摘要 |

### 4.3 修订记录与追问：不能合并成一个虚构的请求链

**[事实]** 另一个较早的会话 `7c4412364f2f478298e6ed5a6c0752fd` 中：

- 11月10日影响turn `1021483fda864509959e4a888807da73` 的10404100来源包含
  P0043/P0080/P0083修订记录。
- 11月11日问operative responsibilities，turn
  `1ad13013c16c49048c26c75152f03247` 只取P0042–44；
  继续要求指定章节，turn `e3deaa3f34444c94852bdc1bf5b28107` 虽有24条来源，
  仍含多条修订记录，模型回答不能提供这些章节的正文。
- 该旧影响turn的FMITW015来源**实际上含P0104/P0108等正文**，
  不仅封面；正文存在不代表与Parent变化相关或足以支持影响结论。

因此，应分别记录三种现象：七文总结取到封面、定向检索取到修订记录、
来源中有正文但回答仍认为不足。**“回答没有正文摘录”不等于解析器没有正文。**

**[待验证]** 用户描述的“部分文档追问后才找到正文”尚无完整、唯一对应的同一会话
链；本轮找到的上述10404100追问仍未成功，不将其他环境/旧会话的成功QA拼接为其
后续成功。两个环境即使原件哈希相同也不混用证据。

### 4.4 归因边界

- **[确认问题]** 没有正文/修订记录角色过滤、章节指定解析和语义否定过滤。
  “excluding revision history”只是query文字，不是硬过滤。
- **[确认问题]** 总结的开头配额缺陷已精确重现；旧QA选到修订记录也有实际来源佐证。
- **[待验证]** 哪些正文应排在某条修订记录前，需要对query、候选分数、正文结构和
  业务相关性分别评估；现有turn没有完整候选轨迹，不能断言唯一是词法算法或模型。
- **[待验证]** 没有逐阶段耗时、token usage或完整provider请求日志，不能把某次
  32秒或先前100秒分配给下载、解析、路由或生成。一次成功不证明网络稳定。

## 5. 建议架构：共享原文底座，按任务选择处理策略

以下均为 **[建议]**，本轮不落业务实现，也不启用任何新配置。

### 5.1 三层内容身份，不重写历史

```text
共享源层：原件 + origin/number/exact version/hash + 已有immutable blocks
  │
  ├─ 派生结构视图：章节树、内容角色、表格/表头关系、解析缺口
  ├─ 派生检索视图：可调chunk + 原block/字符区间映射 + 可选embedding
  └─ 任务处理：Summary / QA / Comparison / Impact
        → 预算装包 → LLM解释 → 引用/覆盖校验 → 输出 + 范围声明
```

1. 继续复用当前library、DocumentStore/VectorStore与历史archive；不复制原件。
2. 原block ID、文本、来源哈希、历史snapshot/citation不变。结构/分块为**可重建sidecar**，
   key含完整SourceIdentity及structure/chunk policy version。
3. 每个chunk保存有序的`(原block_id, start, end)`映射；可以一块多chunk或多block一chunk。
   生成时引用仍绑定原source ID，必要时展示原block的精确span；不把chunk ID冒充原文引用。
4. 章节标题、doc label等前缀是检索上下文，不可伪装成原文或独立引用。
   向量身份需新增chunk policy和**实际embedding文本哈希**，不能沿用旧block向量身份。
5. DOCX style、已有table location、XLSX sheet/row/header、PDF page与编号文本用于建视图；
   DOC/PDF标题推断需记录依据/置信度，低置信段标unknown，不丢弃原文。
6. 内容角色至少区分正文、修订记录、审批/封面、目录、参考文献、unknown。
   分类保留理由/区间，不按一个固定前N段粗暴丢弃。
7. parser若未来确需改进，只创建新版本解析表示，不覆盖旧archive或重新编号旧blocks。
   新旧表示没有可靠映射的部分显式标不可迁移；本Phase优先消费既有block。

不增加通用代理框架。最小实现可由一个显式task dispatch和现有模块内的独立函数组成，
不需要先做插件平台或引入一套抽象类。

### 5.2 总结：逐文档、正文结构覆盖，不靠Top-K问答代替

- 路由输出显式content task/subtype，保留完整选择范围、summary depth与版本语义；
  “分别总结”生成每文档独立工作项，不由正则猜是否需要summary。
- 先建立每文档正文结构清单，再按section/window有序读取；每个正文单元都记录
  summarized / irrelevant-to-request / excluded-role / unreadable / pending-budget。
- 正文、修订说明分开处理；默认总结正文，修订记录单独标注，用户明确要求变更历史时才
  改变重点。标题与目录不能作为“已了解整篇内容”的证据。
- 在预算内短文直接完整处理；长文按节做带引用的局部摘要，再合并本文件摘要，
  最后合并多文件展示。**合并中只能引用底层原文，不把上层摘要当新的事实来源。**
- 每文档至少输出：编号/版本、目的与适用范围、主要过程/职责/要求、关键条件/例外、
  来源、覆盖与不足。不存在某栏目则明示，不编造。
- 不共用“24个block除以文件数”的公平性假象；一个文档预算不足不挤掉另一文档。
  超出本次总工作预算显示partial及未处理章节/文件；不把完成下载写成完成总结。
- 单文重试只处理失败/缺失工作项，保留其他已核验结果；不得静默减小用户范围。

### 5.3 定向问答：问题检索 + 条件闭包

- 先按origin、精确版本、选定文档硬过滤；用户要求具体章节时使用结构定位，
  不是只把“2.0/3.1”拼进词法query。
- 候选以检索chunk为单位，可先保持词法模式；结构前缀、semantic/hybrid分别作为
  独立实验，不一次改变所有因素。
- 优先正文；修订历史请求允许历史，正文缺失时可以显示历史线索，但不得拿它回答
  当前生效要求。unknown内容不静默丢弃。
- 命中后扩展同节标题、定义、限定条件、例外、表头和必要相邻行。扩展停止于结构边界
  和预算，而不是无条件取前后一个段落；无法纳入必要条件时标上下文不足。
- 多文件问题保证每个目标都有answered / insufficient / failed / pending状态；
  全局排名不能让某份文件“消失”。
- 只有解释已有答案才保留no-retrieval follow_up；要求新章节/正文时重新构造QA工作项。

### 5.4 版本比较：完整确定性差异与展示压缩分离

- 固定old/new顺序和hash，先建立结构对齐表，再在匹配节内做确定性block/word diff。
  章节匹配依据为显式编号、标题、结构路径；歧义/重排/跨节移动单列待核，不自动认成删除。
- 相同section hash跳过后仍记录“已比较且相同”；不能将跳过计算变成跳过覆盖。
- XLSX默认保持当前物理行策略作为兼容基线；业务键仅在明确指定、唯一性验证后启用，
  不能默认首列是主键。sheet重命名/重复键明确报告。
- 保存全量diff和对齐依据；“LLM只解释本次哪些hunks”另列范围。超预算分批，
  列出总数、已解释数、待处理ID/节及原因，不伪装成全量比较。
- 不改历史CHG/source/citation。先以新分析run中的派生对齐清单shadow运行，
  保留旧CHG及原block关联；如新对齐改变hunk边界，不覆盖旧快照或其编号。
  新run中局部CHG引用始终与run/snapshot绑定。
- 模型负责解释变化意义，不负责发现、补造或删除差异。章节对齐也不等于业务影响确认。

### 5.5 影响分析：Parent变化驱动，双侧条件完整

- 继续先确定Parent diff及获授权的直接Child集合，不扫描无关全库、不递归扩图。
- 对每个Parent change/Child显式建立工作项，包括不适用、无候选、缺正文、
  预算未处理等状态。无候选不能输出no impact。
- 检索query包含变化前后、作用对象、适用条件、例外、术语/明确引用；
  用Child自己的结构扩展相关条款和条件，不只匹配“change”等公共词。
- 复用QA的结构视图/候选引擎和引用映射，但不用QA的单一全局Top-K装包方案。
- 每条影响绑定具体Parent old/new差异来源和对应Child条款；明确区分文本不一致、
  需要复核、仅参考和证据不足，不从一个引用编号推导未提供指令的实际规则。
- 保持当前assessment兼容字段；若未来采用Phase 6更细标签，另经确认，
  不能在本Phase顺手改变已有输出契约。
- 每个Child输出已检查/未检查的change、正文范围及证据不足，不能用“最多三张卡片”
  声称排除了其他影响。

### 5.6 共同预算、诊断和失败契约

采用一个轻量EvidenceBundle装包约定，四任务有各自policy，不共享一个固定Top-K：

- 输入包含task、SourceIdentity、分析run、候选、必需上下文、证据角色。
- 输出记录selected原block/spans、完整预算使用、覆盖状态和每项omitted reason。
- 分别记录query候选数、Top-K后数量、扩展后数量、预算后数量、被引用数量；
  不能用一个retrieved_paragraphs混合表示这些阶段。
- 预算配置区分文档/section/chunk/字符/token/调用数/耗时；每次请求显式计算
  system + schema + history + facts + sources + output reserve。
  模型有效窗口/分词规则未验证前，不杜撰固定“能装多少页”；保守估算须标estimated，
  超出时显式分批/partial，不能静默切断条件。
- 保存per-stage timings、输入输出token usage（provider未返回则unknown），
  parser/chunk/retrieval/prompt policy版本、mode、model、scope和source hash；
  诊断默认只含ID/数量/耗时，原文与凭据不进入普通日志。
- 校验错误、网络超时、缺内容、预算不足分别报告。模型不可达不回退成“影响不大”；
  业务质量评估与服务可用性分开统计。

## 6. 最小实施步骤及依赖

以下为分步设计；目前只获准完成 S0、S1，其余仍待确认。每个步骤独立评估，每步只改变一个主要机制，
通过后才启用下一步。保留现有行为基线并支持按analysis run显式选用新policy；
不重算历史回答、不迁移路径、不改去重和环境隔离。

### S0：建立可重放输入、阶段诊断与任务评估契约

**实施结果（2026-11-16）**：仅完成本步骤。新增
[诊断观察器](../demo/diagnostics.py)、
[独立任务 case/report 与只读重放](../demo/evaluate_tasks.py)、
[四任务脱敏格式示例](../demo/task_evaluation/cases.example.json)及
[回归测试](../demo/test_diagnostics.py)。工作区原有存储修正已先记录并保留。
18 项新增测试、226 项相关测试及 340 项完整测试通过；测试阻断外网并隔离状态目录。
七文总结失败样例及两条历史 QA 的来源 ID、顺序、文本重放一致；七文样例仍是
21 个 seed、28 个扩展 block、24 条最终来源、526 字符，不是摘要质量已改善。
363 个真实状态文件及旧 baseline 哈希不变，12 个共享原件未新增、删除或迁移。
真实输入不复制入 Git，未调用在线模型、embedding 或 Windchill。

新诊断只添加到新 turn；相同快照不再为更新时间戳而重写，身份冲突明确停止，
意外异常也不会把当前诊断附加到历史 turn。未知 token usage 标 unknown，
未标注业务质量仍是 unlabeled，未增加估算或自动质量通过。
工程上具备开始 S1 的前置条件，但本文其余建议尚未实施或验收；需另行确认。

- **范围**：围绕现有route、content、context、LLM及validator增加ID/耗时/预算追踪；
  新增独立任务case格式/追加报告，不改旧五例和旧baseline。
- **依赖**：设计确认；真实样例进入测试需另获授权，不自动提交私有原文/会话。
- **回归**：[routing/grounding](../demo/test_chat.py)、
  [WRS orchestration](../demo/test_wrs_chat.py)、[harness](../demo/test_evaluation.py)；
  确认只加诊断时source顺序/文本及回答请求参数不变。
- **效果评估**：冻结七文summary及两个history问答的scope/IDs/hash，
  建任务质量记录；没有业务标注的字段标unlabeled，不计为质量通过。
- **自动验收**：四任务均可分辨下载/解析/召回/扩展/预算/生成/验证；
  无凭据日志、无新重复原件；旧baseline文件hash不变。
- **业务确认**：选定摘要必需主题、QA条件、真实diff及已知Parent→Child影响案例。

### S1：只增加稳定block上的派生结构视图

**实施结果（2026-11-16）**：新增
[结构 sidecar](../demo/structure.py)、
[独立离线构建入口](../demo/build_structure.py)、
[20 项合成回归测试](../demo/test_structure.py)。不修改任何既有 Python 文件，
不接入回答链路；所有原 block 文本、ID、顺序、来源哈希保持不变。
独立缓存身份包含 origin/编号/版本/hash/object ID/document ID、原解析表示指纹、
结构 policy version/rules 及是否补读已验证原件；改环境、版本、policy、表示均隔离。
字符区间约定为原 block 内 Unicode code point 的 0-based、左闭右开索引，校验边界。

DOCX 只读补充 outline/style 继承和显式表头/grid 信息，并先逐项核对原有完整
text/style/location 序列。章节语义仅依据结构标题的完整标签及显式样式；
没有前 N 段排除，也不因正文提及 revision 而把整节判成修订记录。
重复标题分开建节点，缺失上级标 partial，缺乏可靠边界的标签只作候选。
XLSX 多行表头须与现有投影及原件单元格唯一有序对应，回指原 row block；
重复/模糊匹配标 unknown。DOC/PDF 不虚构层级、表格或视觉结构，不新增转换/OCR。

相关测试 **107/107（19.311 秒）**，完整 suite **360/360（108.924 秒）**；
测试阻断外网并隔离状态，新文件 Pylance 无诊断项。七份真实 sidecar 重建字节一致；
S0 七文总结及两条 QA 的最终来源 ID、顺序、文本不变。
全部 363 个真实状态文件、12 份原件、旧 baseline 和既有 Python 源码哈希不变。
私有 sidecar/报告在 Git 与真实状态目录之外，不复制原件，不提交真实会话。

实际范围为 1,921 个留存 block、324 个 outline 节点、17 个未确认标题候选，
其中 **1,429 个 block 的内容角色仍为 unknown**。100% 回指只验证映射，
不能当作章节/角色分类准确率；真实业务分类保持 unlabeled。
FMITW015 P0045/P0047/P0085 分别匹配 Purpose/Scope/Procedure 独立文本标签，
但仍是低置信候选：121-block 主流解析不能证明层级、正文边界或 Word 完整性。
工程上可准备 S2，但须显式处理 unknown 并另获批准，不得将其当作非正文丢弃。
**本轮停止于 S1，不宣称摘要质量改善。**

- **范围**：在既有documents/formats输出之上生成章节/role/header映射sidecar，
  先不改变ranker、embedding输入或LLM证据。
- **依赖**：S0；优先支持既有block，DOC不能可靠识别的结构标unknown。
- **回归**：[Word源提取](../demo/test_demo.py)、[格式](../demo/test_formats.py)、
  [存储](../demo/test_storage.py)、[library](../demo/test_library.py)、
  [去重/历史还原](../demo/test_deduplicate_state.py)。
- **效果评估**：对独立标注的正文/修订页/目录/多行表头检查分类与结构映射，
  不用检索Recall替代结构正确率。
- **自动验收**：100%派生span可回指原block，零原文/ID/hash/历史快照改写；
  同源重建确定一致，改policy不会复用旧派生缓存，origin间不能串用。
- **业务确认**：核对FMITW015原件与121-block主流解析的完整性及表格/图片缺口；
  确认正文角色划分，不能仅凭解析器自评通过。

### S2：独立总结策略，先修七文档正文覆盖

- **范围**：路由增加明确summary subtype；逐文档正文section读取/分批合并、
  每文档输出和partial范围；不启用semantic/reranker，不改变QA排名。
- **依赖**：S0、S1。
- **回归**：[内容获取](../demo/test_content.py)、[WRS](../demo/test_wrs_chat.py)、
  [library复用](../demo/test_library.py)，新增封面长、修订页长、正文在后、
  单大block、中英文“总结”、7/12份文档、预算超限、个别解析失败测试。
- **效果评估**：逐文档主题覆盖、条件/例外保留、正文与历史混淆、事实支持和用户可用性；
  同一文件单独总结与批量总结的关键事实一致性。
- **自动验收**：7/7目标都有结果或明确未完成状态；测试中指定正文必需单元全部处理
  或列入pending；不能再仅以526字符封面完成“正文总结”；每项可回指原文；
  任一单文失败不静默掉项，重试不重复下载。
- **业务确认**：七份实际文件的摘要能说明用途/范围/主要内容，而非标题改写；
  哪些主题“必须讲到”由文档owner确认。

### S3：定向QA增加结构定位与必要上下文装包

- **范围**：保留词法候选作为对照，仅增加章节定位、正文role偏好、同节条件/例外/
  表头扩展及逐文档状态；不同时改embedding模型和fusion参数。
- **依赖**：S0、S1；不依赖S2上线。
- **回归**：[grounding](../demo/test_chat.py)、[XLSX/PDF](../demo/test_formats.py)、
  [follow-up](../demo/test_wrs_chat.py)，新增跨block例外、仅历史提到章节、
  重复标题、否定条件、稀疏行/表头和超预算条件丢失测试。
- **效果评估**：保留旧seed Recall/MRR作诊断，同时评最终bundle条件完整性、
  答案事实正确性、引用支持和应拒答时是否拒答。
- **自动验收**：指定节不能只回历史记录；必要上下文缺失必须标不足；
  所选文档不消失；对“取新正文”的追问不能复用仅封面的sources。
- **业务确认**：条件/例外解释、章节语义和可执行性；不能只看citation有效。

### S4：章节对齐diff先shadow，再允许分批解释

- **范围**：新增派生对齐表及章节hash跳过；保留旧全篇diff和CHG为兼容对照，
  新run的差异/解释scope分离。XLSX业务键不在默认范围。
- **依赖**：S0、S1；不依赖新检索。
- **回归**：[ComparisonTests](../demo/test_chat.py#L409)、
  [row diff](../demo/test_formats.py#L144)、[WRS上限](../demo/test_wrs.py)；
  新增重排、同名节、插行、长hunk、超过40changes、纯移动和提取不完整样例。
- **效果评估**：与人工核对的新增/删除/替换/移动事件比较，评正确对齐与误报/漏报；
  同时报告耗时，不能只比较生成摘要是否流畅。
- **自动验收**：受控编辑集100%事件可追踪，unchanged节确实相同；
  所有未对齐/未解释范围显式列出；历史CHG和引用不变，零静默截断。
- **业务确认**：对齐对应的是同一要求/流程，主题压缩不混淆不同例外。

### S5：按Parent change × Child构造双侧完整证据包

- **范围**：复用S3候选/结构扩展，引入显式pair覆盖状态，Parent条件与Child条款
  联合装包；保持当前assessment兼容，独立比较新旧impact策略。
- **依赖**：S0、S1、S3；先用现有确定性diff即可，不强依赖S4新对齐启用。
- **回归**：[双侧grounding](../demo/test_chat.py#L318)、
  [跨格式](../demo/test_formats.py#L155)、[关系隔离](../demo/test_wrs_chat.py)；
  新增无候选、历史误命中、仅引用无正文、父例外、错Child/版本和预算pending测试。
- **效果评估**：专家标注的pair级影响判断、关键影响漏报、误报、理由/建议正确性、
  双侧语义支持，以及分母明确的已检查范围；检索Recall仅为其中的诊断。
- **自动验收**：每个requested pair都有可解释状态；每个影响有正确双侧源；
  无源/仅相似度不得判确定冲突；缺内容或未评估不得输出no impact。
- **业务确认**：哪些Child需要改动、优先级及建议可执行性，由流程/文档owner判断。

### S6：最后再决定是否增加检索算法实验

- **范围**：只有S2–S5暴露出可量化的召回缺口时，分别测试结构chunk、contextual
  headers、可选semantic/hybrid或层次候选；每次只启用一个变量。
  不预设GraphRAG、reranker或更换模型；无增益则不引入。
- **依赖**：S0、S1及对应任务评估集；启用真实embedding/模型调用需批准。
- **回归**：[ranker parity](../demo/test_evaluation.py)、[向量身份](../demo/test_storage.py)、
  全部来源/历史/去重测试。
- **效果评估**：相同scope/corpus/query/预算下看seed、final bundle、最终任务质量和成本；
  与WRS路径一致的新实验报告追加保存，旧baseline不动。
- **自动验收**：缓存身份与映射无冲突；没有端到端退步或明确报告退步；
  新报告包含完整配置，不能以默认历史五例成绩代替当前M/AV。
- **业务确认**：收益足以抵偿延迟/成本且关键结论没有回退；否则维持更简单实现。

每一步未来实施完成后运行最小相关测试，再运行完整现有suite作为合并门槛；
不能通过改旧断言、删困难case或覆盖baseline让门槛变绿。
需要更新架构/README/ROADMAP的工作留到对应实现获准后，本轮不改它们。

## 7. 评估与验收：自动可证和业务可证分开

以下是**建议门槛，需确认后才作为发布标准**，不是当前已达标声明。

| 任务/层 | 可自动验证 | 需要业务owner确认 |
|---|---|---|
| 存储/引用 | 原件复用、快照/ID不变、origin隔离、chunk到原block映射、无错版本 | DOC/PDF视觉内容是否遗漏业务关键部分、授权数据范围 |
| 总结 | 每文档状态完整率100%；结构单元处理/遗漏清单100%；来源存在；正文不能由纯封面替代 | 重点主题覆盖、事实支持、条件/例外不丢、正文/历史不混淆、摘要可用性 |
| QA | exact scope、期望原block/span是否进入最终bundle、条件/表头闭包、引用合法、无源拒答 | 最终答案正确、完整、针对问题；引用是否真的支持该句 |
| 比较 | 合成受控修改集事件覆盖100%；旧/新双侧、hunk核算、明确截断；对齐结果可重复 | 实际文档要求对齐正确，移动/改名不是错误新增删除，解释保留业务差别 |
| 影响 | requested pair状态100%；双侧来源/版本与change绑定；缺证据不冒充清除影响 | pair级impact precision/recall与分类正确、关键漏报、建议正确；需独立金标，不用retrieval Recall冒充 |
| 服务/成本 | 各阶段p50/p95、失败率、重用次数、调用数、tokens或unknown标记、超预算声明 | 可接受延迟/成本及可用性目标，由业务与平台共同确认 |

建议摘要人工rubric按“主题覆盖、准确性、条件保留、历史区分、可用性”各1–5分，
候选发布门槛为平均至少4分且无关键事实错误；影响分析另要求已确认高风险样例无关键
漏报。**这些数值尚未由业务确认**；样本不全时不得宣称总体质量或统计显著性。
真实摘要/影响金标尚未完成，不能给出已达到的业务质量百分比。

评估执行规则：

1. 冻结原件hash、版本、环境、问题及任务scope；对照实验保持同一corpus，
   同时记录parser/chunk/retrieval/prompt/model配置，不混用N/AY与M/AV标签。
2. 将测试分为 acquisition/parser、structure、seed retrieval、final bundle、
   generation/validation、business task 六层，各自报告失败原因。
3. 摘要标注主题/正文要求和历史边界，不只标一组“相关block”；
   影响金标包含Parent变化、Child条款、条件、预期判断及理由。
4. 生成质量试验至少做重复运行（建议3次）以暴露随机性，并进行新旧输出盲评；
   固定model/temperature也不能声称完全确定。
5. 网络/鉴权失败单列availability，业务质量统计列出实际成功样本分母，
   不静默丢弃失败；也不能把失败请求当成一个正确的insufficient-evidence回答。
6. 新建追加式实验报告，不覆盖既有baseline；测试夹具和真实私有样例分离，
   采用真实业务原文作fixture/报告前先确认可存储和提交范围。

## 8. 已确认结论、待验证项与停止点

### 当前已确认

- 共享内容获取/解析/存储与引用底座已经存在；不需要再造一套library或复制原件。
- 总结目前是QA的正则/抽样分支，非结构覆盖；七文档前三段机制已重放确认。
- 此次FMITW015原件和主文本解析可用，正文未进入该轮summary sources；
  不能据此要求先增加DOC转换工具。
- WRS lexical-only与harness三模式/历史语料/seed-only范围不一致；
  底层算法共用不代表端到端评估一致。
- diff和双侧impact引用约束已存在，需改进对齐、上下文/覆盖和可观测性，
  不能把“引用合法”视为语义/业务准确性。

### 必须继续验证，不能写成根因

- 用户完整追问链及哪些文件何时真正获得了正文；
  不同日期/任务/环境的turn不能拼接。
- DOC主文本之外、复杂PDF阅读顺序和真实FMEA表头/行内容的完整性。
- 对具体业务问题，修订记录高排位究竟来自哪个query/候选/结构因素；
  需要S0诊断与标注，不预判“换模型/加reranker必好”。
- 模型有效context window、tokenizer/usage支持和可接受延迟；
  不能把此前网关故障或输出token上限当成全文处理能力。
- 摘要重点、比较语义和影响判断的业务金标与正式发布阈值。

**历史停止点：S0–S1 当时已完成并等待确认。** 后续已根据
[连续执行授权](../PHASE5_EXECUTION.md) 实施 S2–S5，并完成 S6 证据门槛核查。
当前停止于安全离线交付：真实生成/业务验收未完成，S6 算法实验 blocked/pending；
没有重跑或覆盖旧 baseline，没有修改真实状态，也没有在线调用。
不以全面切换 embedding/模型或引入 GraphRAG 作为下一步前置条件。
