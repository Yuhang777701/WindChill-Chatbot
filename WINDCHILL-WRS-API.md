# Windchill WRS API 接入参考

调研日期：2026-10-30

适用项目：WindChill Chatbot / Windchill Impact Copilot。

> 本文记录当前内部环境中已查阅的 WRS 接口定义，以及面向文档变更影响分析的接入建议，不是全部 WRS 接口的完整手册。
>
> 本次只读取了登录后的文档、生成的 API 定义及 DocMgmt 元数据；没有读取业务文档对象、下载业务文件或执行业务写操作。浏览器中能够读取定义，不代表 Python 后端认证已经打通，也不代表账号有权读取所有对象。
>
> 本次仅编写文档，未创建或切换 Git 分支，未实现 API 客户端，未改变现有 Demo 的运行方式。

## 1. 结论与接入范围

WRS 是 Windchill REST Services，提供 Windchill 的 REST/OData 接口，不是大模型接口。

在当前项目中的分工：

- **Windchill / WRS**：提供对象身份、版本、状态、系统关系及文件内容入口。
- **现有分析程序**：提取正文、确定性比较父文档版本、检索下游相关条款。
- **公司批准的模型服务**：根据已授权的证据解释变化及潜在影响。
- **业务人员**：核实关系语义、适用条件及是否需要正式修改受控文档。

建议第一阶段只接入一个已知案例：父文档 `ST1126-2` 的 AC、AD，以及目前已确认的七份下游文档。目标是验证真实取数链路，而不是立即建设完整 Windchill 镜像或自动修改受控文件。

当前本地实现见 [Demo 使用说明](./demo/README.md)、[中文架构说明](./demo/ARCHITECTURE.zh-CN.md)和[场景配置](./demo/scenario.json)。

## 2. 环境与证据等级

### 2.1 已知入口

| 项目 | 地址或标识 |
|---|---|
| WRS 文档目录 | <https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/doc.html> |
| 本次查阅的文档域 | `PTC.DocMgmt`，API Version `7` |
| 该版本的服务根地址 | `https://windchill13.seagate.com/Windchill/servlet/odata/v7/DocMgmt` |
| 该版本的元数据 | <https://windchill13.seagate.com/Windchill/servlet/odata/v7/DocMgmt/$metadata> |
| 已观察到的网页认证入口 | 公司 Microsoft SSO 登录 |

`v7` 是本次查阅的 **DocMgmt 域 API 版本**，不是 Windchill 产品版本。其他域的版本应分别确认；不能直接把所有域都配置成 `v7`。开发前应与管理员确认受支持、推荐使用的版本。

### 2.2 本文中的“确认”是什么意思

| 证据等级 | 已完成的工作 | 不能据此推断的事情 |
|---|---|---|
| 域说明已查阅 | 阅读相关模块的说明页面 | 每个接口都已实测，或每个模块都已获得业务权限 |
| 接口定义已确认 | 阅读当前环境生成的 DocMgmt v7 API 定义 | 示例请求一定能在脚本中认证成功 |
| 元数据已确认 | 在已登录浏览器中读取 DocMgmt v7 `$metadata` | 目标业务文档一定存在、可见或关系完整 |
| 业务验证待完成 | 尚未调用目标文档的查询、关系和下载接口 | 已经取得 AC、AD 或验证了七份下游文档 |

## 3. 与本项目有关的模块

| 模块 | 已查阅到的能力 | 本项目用途 | 当前验证程度 |
|---|---|---|---|
| Document Management | 文档对象、版本、内容、文档结构 | 当前阶段的核心数据入口 | 已查阅说明、v7 接口定义及元数据 |
| Configurable Links | 自定义对象关系的只读查询和导航 | 核对公司定制文档引用关系 | 已查阅说明；DocMgmt 中已确认具体导航 |
| Product Management | Part、BOM、用量、单位、零件关联文档 | 后续扩展“零件/BOM → 文档 → 内容分析” | 已查阅域说明，尚未实测业务数据 |
| Change Management | 变更对象及受影响对象、结果对象等导航 | 后续扩展“变更单 → 对象 → 文档分析” | 已查阅域说明，尚未实测业务数据 |

Product Management 说明中包含 `DescribedBy`、`References` 等零件与文档的关联导航。Change Management 说明中包含 `AffectedObjects`、`AffectedByObjects`、`ResultingObjects` 等导航。它们不等于已验证的完整调用链，后续需要按选定域版本补充请求与实际响应。

## 4. DocMgmt v7 核心接口

以下路径均相对于第 2 节中的 DocMgmt v7 服务根地址。`{DOCUMENT_ID}` 是实际返回的文档对象 ID 占位符，不是文档编号，也不是文件名；占位符必须替换后才能调用。

| 方法 | 相对路径 | 用途与证据 |
|---|---|---|
| GET | `/Documents` | 查询文档集合；API 定义已确认 |
| GET | `/Documents('{DOCUMENT_ID}')` | 查询指定文档版本对象；API 定义已确认 |
| GET | `/Documents('{DOCUMENT_ID}')/Revisions` | 查询 revision 相关集合；API 定义及元数据已确认 |
| GET | `/Documents('{DOCUMENT_ID}')/Versions` | 查询 version 相关集合；API 定义及元数据已确认 |
| GET | `/Documents('{DOCUMENT_ID}')/PrimaryContent` | 查询主内容信息；API 定义及元数据已确认 |
| GET | `/Documents('{DOCUMENT_ID}')/Attachments` | 查询附件信息；API 定义及元数据已确认 |
| GET | `/Documents('{DOCUMENT_ID}')/ReferencesSeaDocumentReferenceLink` | 查询该方向上的定制引用链接集合；API 定义及元数据已确认 |
| GET | `/Documents('{DOCUMENT_ID}')/ReferencedBySeaDocumentReferenceLink` | 查询相反方向上的定制引用链接集合；API 定义及元数据已确认 |
| POST | `/Documents('{DOCUMENT_ID}')/PTC.DocMgmt.GetDocStructure` | 查询文档结构的 action；API 定义已确认 |

另在元数据中确认了 `DocUsageLinks` 导航，类型是 `Collection(PTC.DocMgmt.DocumentUsageLink)`。这证明模型中存在标准文档结构入口，但其具体调用、展开方式及目标案例是否使用该结构，仍待验证。

### 4.1 查询参数与分页

`GET /Documents` 的 API 定义列出了：

```text
$select
$filter
$top
$skip
$count
$orderby
$expand
```

使用原则：

- 精确查询编号，按需选择字段，避免第一步拉取全部文档。
- 处理服务返回的分页信息；如存在 `@odata.nextLink`，应按服务提供的链接继续读取，不能把第一页当作全集。
- 不将 `$top` 理解为“返回全部”的保证，也不将空集合直接解释为业务上不存在该文档。
- 使用 HTTP 库的 URL 编码功能构建查询；不要把用户输入直接拼接成 OData 表达式，字符串中的单引号等字符必须按 OData 规则处理。
- 后续客户端应限制分页数量、超时和遍历范围；到达限制时明确报告“结果未完整获取”，不能悄悄截断。

### 4.2 `GetDocStructure` 的特殊注意点

该接口采用 **POST**，但其文档描述的用途是读取文档结构。业务只读不能简单等同于“只允许 GET”；后续客户端应按接口语义维护明确的允许列表。

本次生成的定义列出了：

- 路径参数：`DocumentId`。
- 查询参数：`$select`、`$expand`。
- 必需请求头：`CSRF_NONCE`。
- 成功响应类型：`PTC.DocMgmt.DocStructure`。

本次定义中未列出 `requestBody`。不要自行编造结构查询 payload；层级、展开方式、版本解析规则及 nonce 获取方式，应依据完整说明和实际验证补充。

这里仅记录 `CSRF_NONCE` 的要求，不提供未经确认的 nonce 获取接口，也不执行该 action。

## 5. 已确认的重要数据字段

### 5.1 文档身份与版本

当前环境的 `PTC.DocMgmt.Document` 定义包含以下字段：

| 字段 | 已确认的类型或性质 | 使用注意 |
|---|---|---|
| `ID` | 只读字符串 | 标识返回的文档对象；后续调用使用实际 ID |
| `Number` | 字符串 | 业务文档编号，不应代替具体版本对象 ID |
| `Name`、`Title` | 字符串 | 展示信息；也受访问权限约束 |
| `MasterID` | 只读字符串 | 有助于关联稳定对象身份；具体语义需与实例核对 |
| `Revision` | 只读字符串 | 不应通过文件名推断或自行拆分 |
| `Version`、`VersionID` | 只读字符串 | 保留服务原值，核实 revision / iteration 的表达方式 |
| `Latest` | 只读布尔值 | 不等于“最新已发布”或“当前适用” |
| `SeaLatestReleased` | 字符串 | 是实例中的定制字段，不能当作布尔值；含义及取值待确认 |
| `State` | 枚举类型引用 | 不能未经响应验证就假设为简单字符串 |
| `LastModified` | 日期时间 | 记录来源时间，但不能单独决定适用版本 |
| `SeaSecurity_Classification`、`SeaTypeAccessRestriction` | 定义中存在的定制字段 | 不等于完整有效权限判断，不应据此自行授予访问 |

`Revisions` 与 `Versions` 在元数据中均返回文档集合。二者对历史 revision、iteration、工作副本的实际覆盖范围仍需验证，不能仅凭端点名称保证“包含所有历史文件”。

### 5.2 主内容与文件下载

`PrimaryContent` 的声明返回类型是 `PTC.ContentItem`。定义中还存在 `PTC.ApplicationData`，包含：

```text
FileName
MimeType
FileSize
Content
```

其中 `Content` 引用 `PTC.Hyperlink`，该类型具有 `URL` 和 `Label` 字段。

因此，预期的接入流程是：

1. 读取指定版本的 `PrimaryContent`。
2. 检查实际返回的 `@odata.type` 和字段，确认是否为文件内容，以及是否需要类型转换或其他查询方式。
3. 按实际响应取得内容 URL，而不是自行拼接下载地址。
4. 在批准的下载来源及认证规则下取得文件，并核对响应类型，防止把 SSO 登录 HTML 保存成 Word/PDF。
5. 确认文件属于所选版本后，再交给现有正文提取流程。

以上是接口定义支持的接入方向，尚未下载真实文件。主内容可能不存在或不是预期文件类型，文件内容也可能受到单独的权限限制。

**主内容、附件和 representation 都不自动等于 child document。** 它们可能属于同一个受控对象，不能直接加入下游文档清单。

## 6. 重点调查：父子关系到底是哪一种链接

### 6.1 标准文档结构

文档管理说明介绍了：

- `DocumentUsageLink`：用于展开文档结构。
- `DocStructure`：用于表达父文档、子文档及路径信息。
- `DocumentUse`：表达父文档和子文档之间的使用链接。
- `DocUsedBy`、`DocUses`：说明页列出的结构导航方向。

当前 DocMgmt v7 元数据中也确认了 `Document.DocUsageLinks`。但目标业务案例是否用标准文档结构维护，尚未确认。

### 6.2 当前环境的定制引用关系

当前 API 定义中实际存在：

```text
PTC.ConfigurableLinks.SeaDocumentReferenceLink
Document.ReferencesSeaDocumentReferenceLink
Document.ReferencedBySeaDocumentReferenceLink
```

这不是仅根据 PTC 通用能力作出的猜测，而是本环境已暴露的类型与导航名称。

Configurable Links 说明指出：

- 支持自定义关系的只读查询和导航。
- 关系连接 RoleA、RoleB；具体导航与类型配置有关。
- 该域仅定义实体类型，没有独立实体集合；不能据此假设存在可直接枚举所有链接的 `/ConfigurableLinks/Links` 接口。

需要用一对已知关联的父、子文档核对：

1. Windchill 界面中关系所在的页签和业务名称。
2. 关系属于标准结构，还是 `SeaDocumentReferenceLink` 等定制链接。
3. 哪个导航从上层到下层，哪个导航返回上层引用者。
4. 链接端点绑定具体版本、revision 还是 master。
5. 若需按规则解析版本，规则是“最新”“最新已发布”还是其他配置。
6. API 中未出现的已知下游文档，是关系未维护、权限不可见，还是关系类型或方向选错。

不能把“引用关系”“被引用关系”和业务上的“父层要求 → 下层实施”直接画等号。系统关系确定候选范围，正文证据决定实际影响；内容相似不能替代权威关系。

## 7. 请求示意：仅供后续验证

以下是相对服务根地址的 HTTP 请求示意，**不是已经执行成功的业务请求**。带花括号的 ID 必须替换；认证信息刻意省略。集合查询不假定只返回一个版本。

### 7.1 按编号查询

```http
GET /Documents?$filter=Number%20eq%20%27ST1126-2%27&$select=ID,Number,Name,Revision,Version,State,MasterID&$top=20
Accept: application/json
```

先核对返回的编号、类型、版本和容器上下文。若返回多个对象或版本，必须明确选择，不应直接取第一个。

### 7.2 查询版本相关集合

```http
GET /Documents('{DOCUMENT_ID}')/Revisions
Accept: application/json
```

```http
GET /Documents('{DOCUMENT_ID}')/Versions
Accept: application/json
```

目标是准确定位 AC、AD 及各自 iteration，并记录状态和对象 ID，而不是将“最新修改”当作“最新已发布”。

### 7.3 查询主内容

```http
GET /Documents('{EXACT_VERSION_DOCUMENT_ID}')/PrimaryContent
Accept: application/json
```

这里读取的是内容信息，不代表该响应本身就是文件二进制。

### 7.4 核对两个方向的定制关系

```http
GET /Documents('{DOCUMENT_ID}')/ReferencesSeaDocumentReferenceLink
Accept: application/json
```

```http
GET /Documents('{DOCUMENT_ID}')/ReferencedBySeaDocumentReferenceLink
Accept: application/json
```

先检查实际链接响应及相关类型定义，再决定如何展开目标对象；本文不提供尚未验证的嵌套 `$expand` 表达式，也不假设集合成员就是可直接下载的子文档。

## 8. 认证、权限与异常处理

### 8.1 认证边界

- 公司浏览器 SSO 登录成功，不等于 Python 客户端已具备认证能力。
- 应请管理员确认批准的脚本/应用认证方式、用户身份传递方式、会话或凭证有效期，以及 CSRF nonce 的要求。
- 不复制浏览器 Cookie 作为长期方案，不要求用户把密码、验证码或 token 发到聊天。
- Windchill 凭证与现有 GenAI token 是不同用途的凭证；不能假定可互用。
- 后端持有凭证，不发送到前端、模型、Git 仓库或普通日志。
- 保持 HTTPS 和 TLS 证书校验；企业证书问题应通过批准的信任配置解决，不关闭校验。
- 下载跳转及目标主机必须符合管理员批准的规则，不能把认证头盲目转发到其他域名。临时签名下载 URL 也应视为敏感信息。

### 8.2 数据访问边界

- 查询对象、遍历关系、下载文件和展示引用，都必须遵守当前用户的有效读取权限。
- 用高权限服务账号取得数据，不代表每个使用 Chatbot 的用户都有权查看。
- 安全分类字段不是完整授权结果，读得到父文档也不自动代表读得到所有子文档。
- 不将不可见对象的名称、编号、计数或正文通过日志、缓存、对话历史间接泄露。
- 本地缓存和分析快照需要考虑权限撤销与有效期，不能声称离线缓存天然保证实时授权。

### 8.3 客户端应显式处理的情况

| 情况 | 应有行为 |
|---|---|
| 认证失败、会话过期或跳到 SSO | 明确报告认证问题；检查重定向、内容类型，不能把 `200 + HTML` 当作 JSON 成功 |
| `403` 或其他访问拒绝 | 明确报告权限不足，不伪装成“无相关文档” |
| `404`、空集合 | 结合 ID、版本、查询范围和可见性核查，不立即推断业务对象不存在 |
| `429`、服务异常、超时 | 限制调用；读取请求的重试应有明确上限，不盲目重试业务写操作 |
| 分页或结构遍历未完成 | 标记覆盖范围不完整，不输出“所有下游均已检查” |
| 无主内容、类型不匹配、下载异常 | 停止该文件的正文分析并报告缺口，不返回成功形态的空文件或空分析 |
| 元数据、字段或关系定义变化 | 明确报错或要求重新适配，不用静默默认值掩盖契约变化 |

## 9. 与现有 Demo 的接入建议

以下是后续试验分支的建议，不是本次已实施的改动。

```text
输入文档编号和明确的比较范围
    ↓
认证并查询对象身份、精确版本和状态
    ↓
读取经业务确认的结构／引用关系
    ↓
确定每份下游文档的准确版本及读取权限
    ↓
下载父文档旧版、新版及获准读取的下游文件
    ↓
复用现有正文提取、父文档 diff、下游检索和模型分析
    ↓
输出带对象身份、版本、关系来源及正文引用的分析
```

实施约束：

- 先做独立的只读取数验证，再接入现有流程；不要一开始就重写分析核心。
- 保留当前本地文件方式作为明确可选择的模式；不要在 API 失败时静默回退到本地旧文件并冒充实时结果。
- 不自动下载全库、不递归遍历无限层级、不自动启动批量模型或 embedding 请求。
- 先使用已有明确案例核对关系和版本，不用 AI 推断的关系填补系统缺口。
- 只有确实需要复现、离线处理或降低重复调用时，才保存范围有限的文件或关系快照；不必先搭建完整关系数据库。
- 自动化测试使用脱敏/合成 fixture 和模拟传输；真实环境请求作为另行授权、显式运行的检查。
- 第一版不创建、修改、删除对象，不检出/检入文件，不变更生命周期，不发起或审批变更流程。

### 9.1 每次分析应保留的来源信息

建议在获准保留的本地分析记录中保存：

- 环境、域和 API 版本，获取时间。
- 文档编号、对象 ID、master 身份、revision / iteration 原值及生命周期状态。
- 父文档修改前、修改后的精确对象 ID。
- 下游每份文档的精确版本及选版规则。
- 关系类型、链接 ID、方向、端点身份，以及结构路径或遍历范围。
- 文件名、内容类型、内容标识及文件摘要；不保存凭证或临时签名下载 URL。
- 缺失对象、失败请求和未完成的分页/遍历范围。

这些记录用于追溯本次分析，不构成另一套 Windchill 权威关系。

## 10. 第一阶段验证清单

| 阶段 | 验证内容 | 通过标准 |
|---|---|---|
| 认证 | 按批准方式从后端访问选定域 | 能区分有效认证、会话失效和访问拒绝；不依赖硬编码浏览器 Cookie |
| 对象查询 | 查找 `ST1126-2` | 编号、对象类型、身份和上下文与 Windchill 界面一致 |
| 版本定位 | 查找 AC、AD | 两个版本的对象 ID、revision / iteration 和状态可明确核对 |
| 文件获取 | 获取两个父文档版本的主文件 | 确实取得各自版本的有效文件，不是登录页，也不是两次取得同一最新文件 |
| 关系核对 | 与现有七份下游文档逐一对照 | 每份文档的关系类型、方向、版本解析方式有证据；缺口有明确原因或待查项 |
| 范围控制 | 检查分页、层级、重复与循环 | 遍历有界，完成程度可报告，不把部分结果当成完整关系集 |
| 下游文件 | 获取确定版本且有权读取的文件 | 每个文件能关联到准确对象和版本；失败项不进入成功清单 |
| 分析复用 | 用 API 取得的同版本文件运行既有流程 | 相同文件的提取与确定性 diff 保持可核对；模型表述不要求逐字一致 |
| 权限与异常 | 模拟或授权验证拒绝、超时、无内容等情况 | 不泄露不可见信息，不静默降级成“无影响” |

如果系统链接未覆盖当前七份下游文档，应记录实际覆盖和缺口，而不是补造链接或强行宣称验证通过。当前人工确认集合是核对样本，不等于已经证明的完整系统下游集合。

## 11. 需要同事或管理员确认的信息

1. **认证**：Python/后端应用应采用什么批准的认证方式？怎样体现最终用户身份和权限？
2. **域版本**：开发应固定哪个 DocMgmt 版本？Product Management、Change Management 后续分别使用哪个版本？
3. **关系**：已知父子文档在界面中的关系名称是什么？是否对应标准结构或 `SeaDocumentReferenceLink`？RoleA/RoleB 和导航方向如何定义？
4. **版本**：AC、AD 的完整 revision / iteration 及状态是什么？关系指向什么身份？“最新已发布”的权威解析规则是什么？
5. **定制字段**：`SeaLatestReleased` 的业务含义、实际取值和适用范围是什么？
6. **内容**：历史版本主文件能否读取？下载 URL 是否需要额外认证、指定网络或文件服务器访问？
7. **运行限制**：分页上限、速率限制、允许的批量范围、结构遍历限制和服务支持窗口是什么？
8. **数据政策**：哪些文件允许缓存、保留多长时间、能否进入当前公司批准的模型及 embedding 服务？

凭证通过公司批准的安全渠道提供，不附在本文、截图、示例响应或 Git 提交中。

## 12. 参考资料与更新方式

以下为本次查阅的原始入口，需要公司网络及相应登录权限：

- [WRS 目录](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/doc.html)
- [Document Management 域说明](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/catalog/docmgmtdomain.html)
- [Document Management API Version 7](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/index.html?v=7&d=DocMgmt#/Service32Endpoints)
- [DocMgmt v7 元数据](https://windchill13.seagate.com/Windchill/servlet/odata/v7/DocMgmt/$metadata)
- [Configurable Links 域说明](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/catalog/ConfigurableLinkdomain.html)
- [Product Management 域说明](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/catalog/prodmgmtdomain.html)
- [Change Management 域说明](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/catalog/changemgmtdomain.html)

后续业务验证完成后，应补充验证日期、认证方案名称、脱敏请求/响应结构、权限范围和已确认的关系语义，将“定义已确认”与“真实业务已验证”分开记录。不要把仅在浏览器中查看成功的接口标记成后端接入已完成。
