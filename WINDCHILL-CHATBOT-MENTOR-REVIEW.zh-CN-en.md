# Windchill Chatbot Demo — Mentor Review
# Windchill Chatbot Demo — Mentor 汇报与指导讨论

> **Purpose / 用途:** A bilingual presentation outline and speaker guide for a mentor review.  
> **汇报目的：** 面向 mentor 的中英文汇报提纲与讲稿。  
> **Status / 阶段：** Local read-only Demo / 本地只读 Demo（PoC）  
> **Suggested duration / 建议时长：** 12–15 minutes, including a 4–5-minute demo / 12–15 分钟，其中 Demo 约 4–5 分钟。

---

## Presentation story / 汇报主线

**中文：**我想做一个能通过 Windchill API 获取获准访问的文档、并根据文档原文回答问题的 chatbot。我先实现了一个 Demo 来验证这条流程。汇报中我会展示 Demo、解释架构、说明遇到的认证问题，最后请 mentor 指导下一步和长期方向。

**English:** I want to build a chatbot that can retrieve authorized documents from Windchill through its APIs and answer questions based on the source content. I built a Demo to validate this workflow. I will demonstrate what works, explain the architecture and authentication challenge, and ask my mentor to guide the next steps and long-term direction.

## Important distinction / 重要区分

- **GPT-6 Luna** was used as the AI development assistant in VS Code / Copilot SDK while working on this project and preparing this review.
- **GPT-6 Luna** 是我在 VS Code / Copilot SDK 中用于辅助项目开发和准备汇报的 AI 助手。
- This does **not** establish that the Demo itself runs on GPT-6 Luna. The Demo's runtime chat model is configured separately by the application environment. Confirm its actual provider/model from the approved configuration before presenting it.
- 这**不代表** Demo 运行时也使用 GPT-6 Luna。Demo 的聊天模型由应用自身的运行配置指定；汇报前应从获准的配置中确认实际 provider/model，不要把开发助手和产品运行模型混为一谈。

---

# Slide 1 — What I want to do
# 第 1 页——我想做什么

### On the slide / 页面内容

**中文**

- 我想探索：能否让用户用自然语言提问，由系统从 Windchill 获取相关文档，再基于原文回答。
- 重点是把 **Windchill API 获取、文档证据和对话问答** 连起来。
- 当前 Demo 用于验证基本流程，不代表完整产品或生产系统。

**English**

- I want to explore whether users can ask questions in natural language and have the system retrieve relevant Windchill documents and answer from their contents.
- The focus is connecting **Windchill API retrieval, document evidence, and conversational Q&A**.
- The current Demo validates an initial workflow; it is not a complete product or production system.

### Speaker notes / 讲稿提示

**中文：**我不是在解决“用户找不到文件”的问题。我的核心想法是：问题来了以后，系统能否通过 API 获取用户有权访问的 Windchill 文档，并用文档原文支持回答。

**English:** My goal is not simply to make files easier to find. The core question is whether the system can retrieve Windchill documents that the user is authorized to access and use their contents as evidence for an answer.

---

# Slide 2 — What I have built
# 第 2 页——我已经实现了什么

### On the slide / 页面内容

| Capability / 能力 | Current Demo / 当前 Demo |
|---|---|
| Windchill access / Windchill 接入 | Read-only WRS operations through a temporary bridge to an already signed-in Windchill page / 通过已登录 Windchill 页面上的临时桥接执行只读 WRS 操作 |
| Document acquisition / 文档获取 | Retrieve selected metadata and exact-version files on demand / 按需获取指定元数据和确切版本文件 |
| Document Q&A / 文档问答 | Extract text, retrieve relevant passages, and answer with source citations / 提取文本、检索相关段落并生成带来源引用的回答 |
| Version comparison / 版本比较 | Deterministic text diff with a natural-language explanation / 确定性文本差异，并由模型用自然语言解释 |
| Shared Document Library / 共享文件库 | Keep downloaded originals available across conversations; preview and download them / 下载的原文件跨对话保存，可预览和下载 |
| Evidence handling / 证据处理 | Keep source snapshots and validate citations / 保留来源快照并校验引用 |

### Speaker notes / 讲稿提示

**中文：**我先从小范围 Demo 开始，做通了从获取文档到回答和查看引用的流程。共享文件库是为了保存和复用已经获取的版本；它是支撑能力，不是项目的最终目的。

**English:** I started with a small-scope Demo and connected document retrieval to evidence-based answers and citations. The shared library preserves and reuses retrieved versions; it supports the workflow but is not the ultimate goal of the project.

---

# Slide 3 — Live Demo
# 第 3 页——现场演示

### Recommended end-to-end scenario / 建议演示流程

1. **中文：**先确认 Windchill 页面已连接，并选择一份已获准、当前文件库中没有的确切版本。  
   **English:** Confirm that the Windchill page is connected. Select an authorized exact version that is not already in the local library.
2. **中文：**在聊天中询问该文件的具体内容，展示系统按需获取文件并回答。  
   **English:** Ask a specific question about that document and show the on-demand retrieval and answer.
3. **中文：**打开回答引用，核对它指向的原文段落。  
   **English:** Open a citation and verify the source paragraph.
4. **中文：**打开 Document Library，展示获取后的文件、版本、Preview 和原文件下载。  
   **English:** Open the Document Library and show the acquired file, version, preview, and original-file download.
5. **中文：**如时间和模型状态允许，再比较两个已保存版本。  
   **English:** If time and model availability allow, compare two saved versions.

### Demo narration / 演示时可以这样说

**中文：**这一步我问的是一个指定 Windchill 文件的内容问题。系统先理解问题并确定要执行的操作，再获取相应版本，检索相关段落，最后生成带引用的回答。这里请注意区分实时从 Windchill 获取的文件和本地库里已经保存的文件。

**English:** I am asking about a specific Windchill document. The system first interprets the question and selects an allowed operation, then retrieves the relevant version, searches for relevant passages, and generates an answer with citations. I will distinguish a live Windchill retrieval from a file already saved in the local library.

### Demo fallback / 演示备用方案

- The model service has returned HTTP 429 during previous testing. Check the model endpoint and quota before the meeting.
- 模型服务曾在测试中返回 HTTP 429。会前检查模型服务和可用额度。
- If live retrieval or model generation fails, show a prepared recording or screenshots and label them as a recorded/previous result. Do not describe a cached-file flow as a live Windchill API call.
- 如果实时获取或模型生成失败，改为展示预先准备的录屏或截图，并明确标注为录制／历史结果。使用缓存文件时，不要说成刚刚实时调用了 Windchill API。

---

# Slide 4 — How the Demo works
# 第 4 页——Demo 架构与工作流程

```text
User question / 用户问题
        |
Configured LLM interprets intent and proposes an allowed operation
已配置的 LLM 理解意图并提出一个允许的操作计划
        |
Python validates operation, document/version, and scope
Python 校验操作、文档/版本和范围
        |
        +-- Conversation: no Windchill retrieval
        |   普通交流：不读取 Windchill
        |
        +-- Metadata / tree / exact-version document request
            元数据 / 树关系 / 指定版本文档请求
                    |
        Existing signed-in browser bridge -> WRS
        已登录浏览器页面桥接 -> WRS
                    |
        Extract document text; search relevant passages
        提取文档文本；检索相关段落
                    |
        Configured LLM generates a grounded answer
        已配置的 LLM 根据证据组织回答
                    |
        Python checks citations and saves the evidence snapshot
        Python 校验引用并保存证据快照
```

### Key clarification / 关键澄清

**中文：**LLM 先判断的是“问题应调用哪个操作流程／工具”，例如文档问答、版本比较、树查询或影响分析；它不是在多个 LLM 之间动态选择模型。当前 Demo 的运行模型来自应用配置。路由和回答都使用应用配置的模型能力。

**English:** The LLM first decides which allowed operation/tool should handle the question—for example, document Q&A, version comparison, a tree query, or impact analysis. It does not dynamically choose among multiple LLMs. The Demo's runtime model comes from the application configuration; routing and answer generation use the configured model capability.

### Retrieval and impact analysis / 检索与影响分析

- **中文：**版本差异由程序直接比较新旧文本；这不是向量搜索。
- **English:** Version differences are computed by directly comparing old and new text; this is not vector search.
- **中文：**文档问答和下游影响分析会检索相关段落。当前 WRS 路径使用词法检索；命中的段落是候选证据，不代表已证明存在影响，也不代表覆盖完整。
- **English:** Document Q&A and downstream impact analysis retrieve relevant passages. The current WRS path uses lexical retrieval. Retrieved passages are candidate evidence; a match does not prove impact or guarantee exhaustive coverage.
- **中文：**当前 WRS Demo 未启用 embedding 混合检索，也未使用向量数据库。
- **English:** The current WRS Demo does not have embedding-based hybrid retrieval enabled and does not use a vector database.

---

# Slide 5 — Problems and limitations
# 第 5 页——遇到的问题与当前边界

| Topic / 主题 | What I observed / 已观察到的情况 | Why it matters / 影响 |
|---|---|---|
| WRS authentication / WRS 身份认证 | Direct local backend requests were redirected to the corporate sign-in flow; the Demo currently relays read-only requests through an already signed-in browser page. / 本地后端直接请求被重定向到公司登录流程；Demo 当前通过已登录浏览器页面转接只读请求。 | This validates a prototype path but does not establish an approved long-term backend authentication design. / 这验证了 Demo 路径，但没有确定长期、获批的后端认证方案。 |
| User permissions / 用户权限 | The final approach must clarify whether requests run as the individual user or an application identity. / 需要确定请求是代表当前用户执行，还是使用应用身份。 | The system must not expose documents beyond the requesting user's authorization. / 系统不能让用户看到超出其 Windchill 权限的文档。 |
| Model availability / 模型可用性 | A model request previously failed with HTTP 429 during question routing. / 之前在问题路由阶段遇到模型 HTTP 429。 | Model-dependent natural-language flows can be interrupted. / 依赖模型的自然语言流程可能中断。 |
| Retrieval coverage / 检索覆盖 | The current WRS path uses lexical retrieval. / 当前 WRS 路径使用词法检索。 | Different wording may cause relevant passages to be missed; retrieved candidates are not an exhaustive impact assessment. / 不同措辞可能造成漏检；候选段落不等于完整影响评估。 |
| Relationship scope / 关系范围 | The implemented tree flow reads the initial direct-child scope, not recursive discovery of every downstream object. / 当前树流程读取初始直接子节点，不是递归发现所有下游对象。 | Results must be reported with the actual scope. / 结果必须明确说明实际范围。 |
| API relationship discovery / API 关系发现 | On 2026-11-03, both DocUsageLinks/DocUses and GetDocStructure returned ST1126 U.7 from ST1126-2 AD.9 with HTTP 200, rather than the seven documents previously read from Document Tree / Latest. / 2026-11-03 实测：从 ST1126-2 AD.9 调用 DocUsageLinks/DocUses 和 GetDocStructure 均返回 HTTP 200，关联对象为 ST1126 U.7，并非此前从 Document Tree / Latest 读取的七份文档。 | Relationship reads work, but a supported reverse/where-used API matching the page's relationship type and Latest rules remains unverified. Database persistence does not guarantee that the same query is exposed by WRS. / API 可以读取关系，但尚未验证与页面关系类型及 Latest 规则一致的反向／where-used 接口；底层存在关系数据不等于 WRS 已开放相同查询。 |

### Speaker notes / 讲稿提示

**中文：**我用浏览器转接先验证了产品流程，但我不想未经确认就把它当作正式认证方案。接下来最需要的是平台和 IT 同事帮助我确认受支持的 WRS 认证与权限模型。另一个重要限制是当前影响分析使用词法检索，只能提供候选证据。

**English:** I used the browser relay to validate the product workflow, but I do not want to assume it is the approved long-term authentication design. I need platform and IT colleagues to confirm the supported WRS authentication and authorization model. Another important limitation is that current impact analysis uses lexical retrieval and provides candidate evidence only.

**中文（关系问题补充）：**关系 API 已经调通，但当前返回方向与页面树中显示的七份文档不同。我还不能说 API 不支持这棵树；需要平台同事帮助确认相同关系类型、方向和版本规则的受支持查询入口。目标是按权限返回业务关系记录，不是直接导出数据库关系表。

**English (relationship issue):** Relationship API calls are working, but their current direction differs from the seven documents shown in the page tree. I cannot conclude that the API does not support that view. I need platform guidance on a supported query with matching relationship type, direction, and version rules. The goal is authorized access to business relationship records, not a raw database-table export.

---

# Slide 6 — Guidance I am asking for
# 第 6 页——我希望 mentor 帮助指导的事项

1. **Authentication / 身份认证**  
   **中文：**谁是确认 WRS 正式认证方式的正确联系人？接下来应先验证哪种获批方案？  
   **English:** Who is the right contact to confirm the approved WRS authentication method, and which approved option should I validate first?

2. **Authorization / 权限模型**  
   **中文：**系统应该如何保留每位 Windchill 用户的访问权限？应用身份是否可用，还是必须采用用户委托？  
   **English:** How should the system preserve each user's Windchill permissions? Is an application identity acceptable, or is delegated user access required?

3. **Business priority / 业务优先级**  
   **中文：**在文档问答、版本比较和下游影响筛查中，哪一个场景最值得先做深？  
   **English:** Which use case should I develop first: document Q&A, version comparison, or downstream impact screening?

4. **Evaluation / 验收评估**  
   **中文：**谁能提供有代表性的历史案例，帮助判断答案、引用和影响候选是否有用？  
   **English:** Who can provide representative historical cases to evaluate the usefulness of answers, citations, and impact candidates?

5. **Next milestone / 下一阶段**  
   **中文：**在认证和首期场景明确后，您建议我下一阶段交付什么可验证结果？  
   **English:** Once authentication and the first use case are clarified, what verifiable outcome should I deliver next?

6. **Relationship API / 关系查询接口**  
   **中文：**哪个受支持的 API 能从 ST1126-2 反向查询使用它的文档，并与 Document Tree / Latest 的关系类型和版本规则一致？如果标准 WRS 没有开放这个查询，应联系谁确认其他受支持入口或评估自定义只读接口，而不是直接查数据库？  
   **English:** Which supported API can find documents that use ST1126-2, matching the relationship type and version rules of Document Tree / Latest? If standard WRS does not expose this query, who can confirm another supported entry point or assess a custom read-only endpoint instead of direct database access?

### Desired meeting outcomes / 希望会议结束时明确的事项

- Named technical contact for WRS authentication / WRS 认证问题的技术联系人
- Technical owner and supported query path for reverse document relationships / 文档反向关系查询的技术负责人及受支持入口
- Initial user and document scope / 首期用户与文档范围
- One or more business acceptance examples / 一组业务验收案例
- A mentor-aligned next milestone / 经 mentor 指导确定的下一阶段目标

---

# Slide 7 — Long-term direction (open for mentor guidance)
# 第 7 页——长期方向（请 mentor 指导，不作为既定承诺）

### On the slide / 页面内容

**中文**

我的长期兴趣是探索一个更完整的 Windchill Chatbot：在权限控制前提下，逐步理解 Part、BOM、Document、Change 及其关系，并根据授权证据回答结构化和文档内容问题。

我希望与 mentor 一起决定：

- 这个愿景是否符合团队方向；
- 应先从哪些对象、关系和用户场景开始；
- 当前 PoC 应如何演进为可评估、可维护、符合安全要求的方案。

**English**

My long-term interest is to explore a broader Windchill chatbot that can, subject to access control, understand Parts, BOMs, Documents, Changes, and their relationships, and answer structured and document-content questions using authorized evidence.

I would like to work with my mentor to determine:

- Whether this vision aligns with the team's direction;
- Which objects, relationships, and user scenarios should come first;
- How this PoC should evolve into an evaluable, maintainable, and security-compliant solution.

### Closing / 结束语

**中文：**我今天主要想展示已经验证的 Demo 流程，并请您帮助我确认认证方向和下一阶段重点。更大的 Windchill Chatbot 愿景，我希望在听取团队建议后再逐步定义。

**English:** Today I mainly want to demonstrate the workflow I have validated and ask for guidance on authentication and the next milestone. I would like to shape the broader Windchill chatbot vision incrementally, based on the team's input.

---

## Presenter checklist / 汇报前检查清单

### Content / 内容

- [ ] Keep the current Demo scope separate from the long-term proposal.  
  [ ] 明确区分当前 Demo 范围和长期愿景。
- [ ] State that the WRS retrieval mode is lexical-only.  
  [ ] 说明当前 WRS 检索模式是词法检索。
- [ ] Do not claim complete downstream impact detection or production readiness.  
  [ ] 不宣称已完整发现下游影响或已达到生产就绪。
- [ ] Identify GPT-6 Luna as the development assistant only, unless the Demo runtime configuration is separately verified.  
  [ ] 除非另行确认 Demo 运行配置，否则只把 GPT-6 Luna 说成开发辅助模型。

### Live Demo / 现场演示

- [ ] Confirm the local WRS chat server is running.  
  [ ] 确认本地 WRS 聊天服务已启动。
- [ ] Reconnect the already signed-in Windchill page and verify an authorized live read before the meeting.  
  [ ] 重新连接已登录的 Windchill 页面，并在会前验证获准的实时读取。
- [ ] Confirm the model service is available; routing and answer generation depend on it.  
  [ ] 确认模型服务可用；路由和回答生成都依赖模型。
- [ ] Choose an authorized exact document version not already in the library if the goal is to demonstrate a fresh API retrieval.  
  [ ] 若要演示实时 API 获取，选择一份已获准且当前不在文件库中的确切版本。
- [ ] Prepare a short recording or screenshots. Label them as backup, not live calls.  
  [ ] 准备简短录屏或截图作为备用，并明确它们不是实时调用。
- [ ] Do not display API keys, personal access tokens, or sensitive document content beyond what is approved.  
  [ ] 不展示 API key、个人访问令牌或未经批准的敏感文档内容。

## Appendix — Suggested verbal opening
## 附录——建议开场白

**中文：**

> 我想做的是一个能通过 Windchill API 获取获准访问文档，并基于文档原文回答问题的 chatbot。我先做了一个本地 Demo，验证从问题路由、文档获取、段落检索到引用回答的流程。今天我会展示 Demo 和架构，也会说明目前的认证问题；最后希望请您指导正式的 WRS 接入方向，以及下一阶段最值得优先解决的业务场景。

**English:**

> I want to build a chatbot that can retrieve authorized Windchill documents through its APIs and answer questions based on their source content. I built a local Demo to validate the flow from question routing and document retrieval to passage search and cited answers. Today I will demonstrate the Demo and its architecture, explain the current authentication challenge, and ask for your guidance on the approved WRS integration path and the business use case to prioritize next.
