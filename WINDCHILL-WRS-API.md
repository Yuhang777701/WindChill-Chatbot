# Windchill WRS API 接入参考

调研日期：2026-10-30

适用项目：WindChill Chatbot / Windchill Impact Copilot。

> **2026-11-09 实现更新：** Demo 默认环境已切换至 `windchilldev`；关系已接入 Structure `ancestors` / `descendants` API，不再读取 Document Tree 页面。DocMgmt v5 根据结构返回的精确 OR ID 解析编号、版本和状态，所有可见文档都可作为查询根，支持按追问继续查询下一层。请求保留浏览器会话认证，OAuth 尚未打通。九个已上传文件不是下载白名单；其他文档若有获准的 Word 主内容也允许获取。服务器来源隔离和查询边界见 [Demo 使用说明](./demo/README.md#development-server-chat-and-api-relations)。下文 v7 与页面树描述是历史验证记录。

> **2026-11-06 只读验证补充：** 对 ST1126-2 AD.9 的实际 VR，DocMgmt v5 `DocUsageLinks/DocUses` 与 REST Structure `descendants` 都返回 ST1126 U.7；REST Structure **`ancestors`** 则返回七个对象，其精确 ID 经 WRS 查询后，编号和版本全部匹配此前 Document Tree / Latest 的七项记录。这是反向发现入口的样本验证，尚未接入 Demo，未重新核对当前 UI，也不代表后端 OAuth 已打通。请求、对象身份、状态及环境限制见[会议记录第 8 节](./api_meeting/MEETING-NOTES.zh-CN.md#8-2026-11-06-后续只读实测反向结构入口)。下文较早的“反向入口待确认”描述保留为历史记录。

> **OAuth 目标已确认：** mentor 指定 `https://windchilldev.seagate.com/Windchill/` 为后端 OAuth 接入环境，应用使用已注册的 `http://localhost:8501/callback`。不能假定其他 Windchill 环境具备相同 OAuth 配置。上述七项精确版本匹配来自 `windchill13`，不能直接视为 `windchilldev` 的验证；两环境对象、iteration、状态和内容须分别核对。配置说明见[会议记录第 3 节](./api_meeting/MEETING-NOTES.zh-CN.md#3-oauth-登录与应用接入)。

> 本文记录当前内部环境中已查阅的 WRS 接口定义，以及面向文档变更影响分析的接入建议，不是全部 WRS 接口的完整手册。
>
> 首次调研读取了登录后的文档、生成的 API 定义及 DocMgmt 元数据。早间三个样本下载返回 HTTP 500；之后用户上传文件，AC.4 已返回 HTTP 200 并取得完整 DOCX 字节。两次结果对应不同 iteration，不能互相替代。早期独立 Edge 登录和手动文件包原型已退役；它们不代表后端获得了企业服务端认证。
>
> 原本地文件启动方式保留。当前 WRS 聊天通过已登录页面的只读桥接取数；独立 Edge 登录及手动导入模式不再提供。后端直接认证仍待管理员确认。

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
| 样本对象与主内容已验证 | 已查询 `ST1126-2` 的 AC.3、AD.8，以及 `10404100` 的 V.3，并读取主内容信息 | 已取得文件正文，或已核对系统关系 |
| 历史样本文件下载失败 | 早间三个指定版本返回 HTTP 500，详见第 13 节 | 所有 Windchill 文件均不可下载，或已确定具体服务器配置根因 |
| AC.4 文件字节已验证 | 用户上传后，指定 AC.4 返回 HTTP 200、1413652 字节，符合 DOCX 文件头，大小匹配 | AC.3、AD.8 已恢复，或所有历史 iteration 均有内容 |
| 样本关系已验证 | 已登录浏览器实测七份测试文档的结构链接，端点编号包含 ST1126-2；另核对两个定制引用方向，详见第 17 节 | 已实现从父文档自动发现全部下游、已下载所有正文，或已打通后端认证 |

## 3. 与本项目有关的模块

| 模块 | 已查阅到的能力 | 本项目用途 | 当前验证程度 |
|---|---|---|---|
| Document Management | 文档对象、版本、内容、文档结构 | 当前阶段的核心数据入口 | 已验证样本元数据、AC.4 文件字节及七份测试文档的结构链接；结构反向发现仍待实现 |
| Configurable Links | 自定义对象关系的只读查询和导航 | 核对公司定制文档引用关系 | 已实测两个方向和链接端点；本环境使用该域 v1，不能覆盖全部测试文档的结构关系 |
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

本次定义中未列出 `requestBody`。不要自行编造结构查询 payload；层级、展开方式及版本解析规则应依据完整说明和实际验证补充。

2026-11-03 已依据 Common Domain v5 元数据确认 nonce 获取接口，并成功执行该只读 action，详见第 17.6 节。此前仅记录定义，不代表当时已经执行。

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
| `Latest` | 只读布尔值 | 样本查询中多个不同 revision 均为 `true`，不能据此选择全局最新版本、最新已发布版本或当前适用版本 |
| `SeaLatestReleased` | 字符串 | 是实例中的定制字段，不能当作布尔值；含义及取值待确认 |
| `State` | 枚举类型引用 | 本次样本返回含 `Value`、`Display` 的对象，不是简单字符串 |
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

本次三个样本的 `PrimaryContent` 均实际返回 `#PTC.ApplicationData`，并包含文件名、大小和 `Content.URL`。但请求这些 URL 后均收到 HTTP 500 和 `Cannot complete action. Content file not found`，尚未取得有效文件。元数据可读不等于内容文件可用；其他对象还可能存在无主内容、类型不匹配或内容权限限制等情况。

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

以下是相对服务根地址的 HTTP 请求示意，**不表示整条调用链已经验证通过**。初次探测仅执行编号和主内容信息查询；后续文件下载、关系验证分别见第 14、17 节。带花括号的 ID 必须替换；认证信息刻意省略。集合查询不假定只返回一个版本。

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

1. **认证**：Python/后端应用应采用什么批准的认证方式？怎样体现最终用户身份和权限？具体问题见[后端认证问题文档](./WINDCHILL-WRS-SERVER-AUTH-QUESTIONS.zh-CN.md)。
2. **域版本**：开发应固定哪个 DocMgmt 版本？Product Management、Change Management 后续分别使用哪个版本？
3. **关系**：已知父子文档在界面中的关系名称是什么？是否对应标准结构或 `SeaDocumentReferenceLink`？RoleA/RoleB 和导航方向如何定义？
4. **版本**：本次查到 AC.3 为 `Released (Prod Rel)`、AD.8 为 `Released (Inactive)`；业务上应选用哪些 iteration、如何解释 AD 的非活动状态？关系指向什么身份？“最新已发布”的权威解析规则是什么？
5. **定制字段**：`SeaLatestReleased` 的业务含义、实际取值和适用范围是什么？
6. **内容**：本次三个样本均报告内容文件不存在；请管理员核查该环境的文件库内容、挂载、迁移/同步和下载路由。历史版本是否已迁移？其他文件是否可在同环境中手动下载？下载 URL 是否需要额外认证、指定网络或文件服务器访问？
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

后续验证应继续补充日期、认证方案名称、脱敏请求/响应结构、权限范围和已确认的关系语义，将“定义已确认”“样本验证结果”和“后端接入已完成”分开记录。

## 13. 2026-10-30 最小只读实测结果

### 13.1 测试方式

- 使用现有浏览器 SSO 会话，通过页面内 HTTP 请求调用 DocMgmt v7。
- 先按文档编号查询对象，再对明确的版本对象读取 `PrimaryContent`，最后请求 API 返回的内容 URL。
- 只请求当前案例中的两个父文档版本和一个下游对照版本，没有枚举全库或调用业务写接口。
- 未使用 PostgreSQL、其他数据库、模型服务或 embedding 服务，也未运行现有影响分析。

### 13.2 结果

| 文档 | 版本 | API 返回的状态 | 文件名 | 主内容信息 HTTP | 元数据声明的文件大小（字节） | 实际文件下载 HTTP |
|---|---|---|---|---|---|---|
| `ST1126-2` | `AC.3` | `Released (Prod Rel)` | `ST1126-2_AC.docx` | 200 | 1413652 | 500 |
| `ST1126-2` | `AD.8` | `Released (Inactive)` | `ST1126-2_AD.docx` | 200 | 1411904 | 500 |
| `10404100` | `V.3` | `Released (Prod Rel)` | `10404100_V.docx` | 200 | 157383 | 500 |

上表大小来自元数据，不是已下载字节数。没有取得有效 Word 文件，也未计算文件摘要或与现有本地输入比较。

三个内容请求都在跳转后的 Windchill 下载链路返回错误页，`Content-Type` 为 `text/html;charset=UTF-8`，错误为：

```text
Cannot complete action. Content file not found
```

没有把错误 HTML 保存为 `.docx`。本地测试摘要保存在被 Git 忽略的 `demo/state/wrs-probe/20261030-0954/result.json` 中，不包含 Cookie、认证头、临时下载 URL 或签名参数。

### 13.3 当前能得出的结论

1. 已登录会话可以查询这些业务对象及主内容记录，不再只是读取 API 说明。
2. 当前三个样本的文件获取验证未通过；故障点出现在内容下载链路。
3. 错误与文件库内容缺失或不可用相符，但尚不能确定是未迁移文件、存储挂载、路由还是其他服务端配置问题，需要管理员核查。
4. 不能据此断言所有文档均无法下载，也不能把失败解释为无下游关系、无正文要求或无变更影响。
5. AD.8 的非活动状态与 AC.3 不同，后续分析必须保留该差异，不能直接把 AD 当作当前生效要求。
6. 独立后端认证、历史集合语义、关系导航和现有分析接入仍未验证。

下一步应先让同事在**同一个 `windchill13` 环境**手动下载同版本文件，并向管理员提供测试时间、版本、对象身份及测试摘要中的请求 ID。若手动下载也失败，优先修复环境的内容可用性；若手动成功，再对照批准的下载方式排查 API 下载链路。当前问题不需要引入 PostgreSQL 来解决。

## 14. 后续 AC.4 验证及已退役原型

用户手动上传后，重新精确定位 `ST1126-2 / WINDCHILL CHANGE PROCESS / AC.4`，对象 ID 与之前的 AC.3 不同。AC.4 的文件请求返回 HTTP 200，声明和实际大小均为 1413652 字节，DOCX 文件头为 `504b0304`，SHA-256 为 `7a012bd5989d6f5d92310cc402eeb61029dfa175c044c6149675d119aede9651`。该次浏览器内取得完整字节的结果不表示原失败 iteration 已修复，也不应冒充独立后端认证验证。

早期曾实现独立 Edge `--wrs` 登录原型，之后也实现过浏览器导出/手动导入原型。两种模式已于 2026-11-02 按用户决定从应用入口、界面和专用代码中移除；本节仅保留历史 API 调研结果，不是可运行指引。

## 15. 无浏览器会话的后端直连验证

2026-10-30 按“复用现有聊天界面，先直接请求 API”的方向，使用本机 .NET HttpClient 对 DocMgmt v7 的 `ST1126-2` 查询进行两次验证。没有借用 VS Code 浏览器或交互式 Edge 的会话，没有导出 Cookie，也没有跟随登录跳转。

| 请求方式 | 对象查询 HTTP | 返回类型 | 跳转目标 | 是否取得文件 |
|---|---|---|---|---|
| 后端直接请求，不提供浏览器会话或凭证 | 302 | `text/html` | Microsoft 公司 SAML 登录入口 | 否，尚未通过对象查询阶段 |
| 后端使用当前 Windows 默认凭据，不提供浏览器 Cookie | 302 | `text/html` | 同一 Microsoft 公司 SAML 登录入口 | 否，尚未通过对象查询阶段 |

两次响应均没有提供 `WWW-Authenticate` 认证方案。当前结果表示**后端直连仍被交互式 SSO 登录拦截**，不是 AC.4 文件下载再次返回内容不存在，也不能据此认定账号没有下载权限。已登录浏览器中 AC.4 的成功结果仍然有效，但不能作为无浏览器后端认证已打通的证明。

后续产品主通路应保持为：聊天提问 → 后端解析文档和精确版本 → 已认证 WRS 连接取数 → 本地快照 → 正文检索／确定性差异／影响分析 → 带引用的回答。独立连接工作台不是该业务主通路的要求。

继续实现前，需要管理员确认批准的程序化认证方式、对应入口、应用或账号授权流程，以及是否支持最终用户身份委派。不要猜测 Basic/Bearer 配置，不复用 GenAI token，不把临时签名下载 URL 或浏览器 Cookie 当作长期认证方案。此认证阻塞不需要通过引入 PostgreSQL 解决。

## 16. 已退役的手动文件包试验

曾尝试由已登录的 Windchill 页面下载文件包，再由本地聊天界面导入。该流程需要人工运行脚本和导入文件，不符合目标聊天体验，已于 2026-11-02 移除对应模式、界面和专用代码。它仅作为历史方案记录；当前实现不再接受 `.wrs.json` 文件包。

## 17. 连续对话目标与测试环境关系实测

### 17.1 已确认的首版交互

用户于 2026-10-30 明确要求复用原聊天界面，围绕以下连续问题工作：

1. “ST1126-2 最近有没有更新？”——查询版本元数据，展示版本、更新时间和生命周期状态；不把重新上传或最新修改直接解释为最新生效修订版。
2. “新版本和旧版本发生了什么改变？”——继承上一轮编号和已明确的版本对，后台取文件、缓存、比较，并返回正文依据。
3. “对下游有什么影响？”——继承版本对和变更结果，读取 WRS 系统关系及测试范围内的下游正文，给出有引用的候选影响和待核实事项。

第一轮不应依赖全部文件已下载。后续提问不要求重复编号或手动准备文件包。版本存在歧义时在聊天中确认。测试范围外、无权限或下载失败的文档必须明确列为未分析，不能据此回答“没有影响”。首版不需要 PostgreSQL。

本节记录接入前的调查结果，不证明 Python 已取得浏览器会话。后续已通过保留会话在浏览器内、仅回传读取结果的连接器实现聊天取数；当前运行状态和限制见第 19 节。

### 17.2 当前父文档版本

2026-10-30 下午查询编号 ST1126-2，并按 `CreatedOn desc` 查看前五条记录，前两条为：

| 版本 | 对象 ID | LastModified（UTC+08:00） | 状态 |
|---|---|---|---|
| AD.9 | `OR:wt.doc.WTDocument:1192633403` | 2026-10-30 13:50:05 | Released (Inactive) |
| AC.4 | `OR:wt.doc.WTDocument:1192616199` | 2026-10-30 10:51:06 | Released (Prod Rel) |

这些是服务返回的对象版本与修改时间，不是新版本正式生效日期。AD.9 的状态仍是 Inactive；不能仅凭版本字母或修改时间声称它已经取代 AC.4 正式生效。

### 17.3 两类系统链接均实际存在

DocMgmt v7 元数据引用的 Configurable Links 元数据地址为：

```text
/Windchill/servlet/odata/v1/ConfigurableLinks/$metadata
```

该域 v7 请求返回 404。v1 中 `SeaDocumentReferenceLink` 继承 `ConfigurableReferenceLink`，导航端点是 `References`、`ReferencedBy`，不是猜测的 `RoleA`、`RoleB`。

对 ST1126-2 AD.9 实测：

| 查询方向 | 观察结果 |
|---|---|
| `ReferencesSeaDocumentReferenceLink` | 13 条链接，13 个被引用文档编号 |
| `ReferencedBySeaDocumentReferenceLink` | 完整读取 18 页，`@odata.count=428`、实际收到 428 条链接，涉及 73 个引用者编号；含同一文档的不同历史版本 |
| `DocUsageLinks` 展开 `DocUses` | 1 条结构链接，端点编号为 ST1126 |

**73 个引用者编号不等于 73 份已验证业务下游，也不等于本次上传的测试文件。** 引用方向和业务影响方向需要区分，历史版本需要去重并按明确规则选取。

分页注意：实测指定 `$top=100` 后，分四页只得到总计 100 条链接，最终也没有 `nextLink`。因此 `$top` 是总结果上限，不是每页大小；不能仅凭没有下一页就声称已读完所有关系。去掉该上限后取得上述 428 条，并核对总数。

### 17.4 七份测试文档的结构链接核对

从每份已知测试文档查询 `DocUsageLinks` 并展开 `DocUses`，下列七个对象的返回端点编号均包含 ST1126-2：

| 测试文档 | 本次核对的 WRS 对象版本 | 状态 | 同版本定制引用中也发现 ST1126-2 |
|---|---|---|---|
| 10404100 | V.4 | Released (Prod Rel) | 是 |
| CC0302 | AE.4 | Released (Prod Rel) | 否 |
| D0000153955 | AH.3 | Released (Prod Rel) | 是 |
| FMITW015 | D.6 | Released (Prod Rel) | 否 |
| RPSGL001 | AC.3 | In Work (Prod Rel) | 否 |
| QPR00029 | M.9 | Released (Inactive) | 本轮未从该版本正向核对 |
| RQIDC001 | AV.4 | Released (Prod Rel) | 本轮未从该版本正向核对 |

前五项按原测试清单的编号和 revision 查询。QPR00029 的 N、RQIDC001 的 AY 在本次编号加 revision 查询中没有返回；分别按编号查询并以 `CreatedOn desc` 取首条后得到 M.9、AV.4，再核对其结构链接。因此表格不是一套已经批准的“最新生效版本”选择规则。

本地文件名中的 N、AY 不能作为测试环境对象版本的替代。尚未在本轮验证这些对象的主内容文件名、字节和正文是否就是用户期望比较的内容。

已执行的读取形式：

```http
GET /Documents('{DOCUMENT_ID}')/DocUsageLinks?$expand=DocUses
GET /Documents('{DOCUMENT_ID}')/ReferencesSeaDocumentReferenceLink?$expand=References,ReferencedBy
GET /Documents('{DOCUMENT_ID}')/ReferencedBySeaDocumentReferenceLink?$expand=References,ReferencedBy&$count=true
Accept: application/json
```

### 17.5 尚未解决的自动发现入口

2026-11-03 复测：现有 Windchill 页面上的请求最初被重定向至 SSO。刷新同一标签页并由用户完成身份验证后，重新附加现有浏览器连接器成功；按编号查询 ST1126-2 和下列关系查询均返回 HTTP 200：

```http
GET /Documents('OR:wt.doc.WTDocument:1192633403')/DocUsageLinks?$expand=DocUses($select=ID,Number,Name,Version)&$count=true
```

返回 `@odata.count=1`，无 `@odata.nextLink`。唯一链接为 `OR:wt.doc.WTDocumentUsageLink:1192633409`，展开的 `DocUses` 是 ST1126 U.7（`OR:wt.doc.WTDocument:1111803734`，WINDCHILL PRODUCT LIFECYCLE MANAGEMENT OVERVIEW）。这不是 Document Tree / Latest 中的七个直接子项；不能将该导航的返回方向与 UI 树的显示方向混为一谈。本次查询未修改 Windchill 数据，也未重新核对 UI 树。

本轮确认的是“已知七个测试编号 → 对应结构链接 → ST1126-2”，不是“只给 ST1126-2 → 自动枚举全部业务下游”。

尝试用 `Documents` 集合过滤反向查找：

```text
DocUsageLinks/any(link:link/DocUses/Number eq 'ST1126-2')
```

实际返回 HTTP 400，错误代码 `EMPTY_TRAVERSAL_ERROR`，消息 `No traversal provided for the navigation property DocUsageLinks.`。不能把该请求写成已可用的自动下游发现方案，也不能用返回为空替代错误。

后续接入必须验证结构关系的受支持反向读取方法；只用定制引用导航会遗漏上述部分测试文档。若首版仅在已知测试编号内逐个核对结构，必须明确展示“测试范围内关系核对”，不能宣称已经自动发现全部下游。本文记录这一边界，不默认退回手工维护关系或扫描整个 Windchill 文档库。

### 17.6 GetDocStructure 只读 action 实测

2026-11-03，在用户重新完成 SSO 并重新附加浏览器桥接后，读取当前环境的 DocMgmt v7 元数据和生成的 OpenAPI 定义。元数据将 `GetDocStructure` 标记为 `PTC.ReadOnly`；action 只有绑定的 `Document` 参数，OpenAPI 未声明请求体。

Common Domain v5 元数据确认 `GetCSRFToken()` 返回 `NonceKey` 和 `NonceValue`。以下请求在同一已认证浏览器会话内执行，nonce 只在调用内存中使用，未记录其值：

```http
GET /Windchill/servlet/odata/v5/PTC/GetCSRFToken()

POST /Windchill/servlet/odata/v7/DocMgmt/Documents('OR:wt.doc.WTDocument:1192633403')/PTC.DocMgmt.GetDocStructure?$expand=Document($select=ID,Number,Name,Version),Structure($expand=Document($select=ID,Number,Name,Version))
Accept: application/json
CSRF_NONCE: <本次会话返回的 NonceValue>
```

POST 未发送请求体，返回 HTTP 200：

| 层级 | 编号 | 版本 | 对象 ID | HasChildren |
|---|---|---|---|---|
| 根 | ST1126-2 | AD.9 | `OR:wt.doc.WTDocument:1192633403` | true |
| Structure 第一层 | ST1126 | U.7 | `OR:wt.doc.WTDocument:1111803734` | false |

唯一第一层节点的 `DocumentUseID` 为 `OR:wt.doc.WTDocumentUsageLink:1192633409`，`TreeId` 为 `/ST1126-1192633409`。根节点 `HasUnresolvedObjectsByAccessRights=false`；该子节点对应字段为 null，不应将 null 描述为 false。响应没有下一页链接。

该 action 在本案例中返回的第一层与 `DocUsageLinks/DocUses` 指向同一文档，并没有返回此前 Document Tree / Latest 中的七个直接子项。因此，结构读取 API 已验证可用，但默认方向不能替代页面的 where-used 关系视图。本次只展开第一层，不宣称验证了任意深度、其他版本配置或七个子项的反向发现；没有修改 Windchill 数据。

## 18. 用户确认的大版本规则与 Document Tree 核对

2026-10-30 15:30，用户进一步明确以下业务规则。本节记录验收口径和初次 UI 核对；后续实现与实测见第 19 节。

### 18.1 只比较最新两个大版本

- 字母 revision 表示大版本，数字 iteration 表示小版本。针对 ST1126-2，“有没有更新”关注 AC → AD，不把 AC.3 → AC.4 或 AD.8 → AD.9 单独计作新的大版本更新。
- 从同一文档身份的可见版本记录中，选取最新两个**不同的大版本**。未来出现 AE 时，应比较 AD → AE，不再固定 AC → AD。
- 每个选定大版本使用其最新可见小版本获取文件，保留准确对象 ID、完整版本和状态。本次候选文件版本为 AC.4 → AD.9；业务比较标题可以显示 AC → AD。
- 使用 API 的 `Revision` 分组，不能取更新时间最新的两条记录，也不能仅取数字最大的两个 iteration。字母序列需要正确处理 Z → AA；同一 revision 内的 iteration 按数字比较，例如 AD.10 晚于 AD.9。
- 状态作为来源信息展示，不自动套用“最新已发布”或“最新生效”的筛选口径。AD 的 Inactive 状态不阻止用户要求的 AC → AD 内容比较，但答案不能声称 AD 已正式生效。
- 首次查询陈述“查到大版本 AD，前一大版本为 AC”，不凭一次查询声称“今天新发布 AD”。再次上传同一大版本只改变具体取数 iteration，不新增大版本。
- 只有一个可见大版本时，明确说明缺少大版本比较基线；不退回比较同一大版本的两个小版本。记录不完整、身份有歧义或文件不可用时明确提示，不静默换版。

### 18.2 以 Document Tree 而非普通引用列表确定下游

已在真实 ST1126-2 AD.9 信息页打开 **Document Tree** 标签。页面同时存在 **Structure**、**Document Tree**、**Related Objects**，不能仅因都涉及结构就把它们的范围视作相同。

当前 Document Tree 的 **Latest** 视图初始展开显示 **8 objects**：根 ST1126-2 和以下七个下游节点：

```text
ST1126-2
  10404100     V.4
  CC0302       AE.4
  D0000153955  AH.3
  FMITW015    D.6
  QPR00029    M.9
  RPSGL001    AC.3
  RQIDC001    AV.4
```

这与第 17 节逐个文档读取 WRS 结构链接所得的测试编号、版本相符。该标签另有 **Has Complying Documents**、**Complies with Documents** 区域；本次 Has Complying Documents 显示 31 条，包含历史版本，不能直接作为 Latest 树的七个节点使用。

浏览器实际加载的组件包括：

```text
/Windchill/ptc1/comp/enterpriseUI.whereUsed.view.multi
/Windchill/ptc1/object/SeaUsageLinkRoleATable
/Windchill/ptc1/object/SeaUsageLinkRoleBTable
/Windchill/ptc1/ds
```

这些是页面内部读取组件的观察结果，**不是已确认受支持的 WRS 接口契约**。它们将调查范围缩小到 Document Tree 的 where-used 视图及其版本过滤；不能据此假设 `GetDocStructure` 默认方向就会返回这七个下游。

后续自动取数需与该 Latest 视图逐项核对编号、版本、方向和树路径。本轮只核对初始展开的测试节点，没有递归展开整棵树；本轮也没有验证文件下载或三轮聊天执行。引用链接的 428 条记录、Has Complying Documents 的历史记录和 Document Tree 的当前节点必须分开处理。

## 19. 已登录页面连接器与聊天 PoC

2026-10-30 后续实测：以 `python .\demo\app.py --wrs-chat --port 8767` 启动原聊天 UI，不启动新的 Edge。通过开发助手已有的浏览器工具，向已经登录的 Windchill 应用页附加仓库内的临时连接器。此后用户只需连续提问，不需要逐次下载/导入文件。

### 19.1 已验证的取数通路

- 元数据查询选定 AC → AD，对应 AC.4 → AD.9；状态分别为 Released (Prod Rel)、Released (Inactive)，不作正式生效断言。
- 两份 parent 均通过 WRS 的主内容 URL 下载，并校验大小、格式和 SHA-256；字节与原本地 AC、AD 样本完全一致。
- 下游通过已登录页面读取 **Document Tree / Latest** 初始直接子节点，核对 8 行（根 + 7 个子节点）及版本；随后通过 WRS 下载第 18 节所列七个 child。未用 428 条引用链接替代这棵树。
- 源文件、对象版本、状态、哈希和查询时间保存在本地忽略目录；比较与影响复用已固定的父文件，历史引用保留各自快照。Sources 实测为 9 份文件。

这是“WRS 下载 + 已认证 UI 树适配器”，不是已发现一个受支持的反向 Document Tree WRS 接口，也没有递归清查全部下游。

### 19.2 登录与连接边界

登录会话留在浏览器。Python 通过仅监听 loopback 的队列发布限定只读任务；页面使用自身登录态请求 Windchill，再回传结果。浏览器桥接端点校验配置的精确 Windchill Origin 和内存 capability，不使用通配 CORS、不复制 Cookie/密码、不关闭浏览器安全限制。正常聊天和来源接口不向 Windchill 页面开放跨域访问。

**当前连接器由开发工具附加，不是浏览器插件或自动发现服务。** 用户需保留该已连接页面；关闭/刷新它或重启 Python 后要重新附加。仅运行启动命令并不能自动借用任意 Edge/VS Code 页面的登录态。持久部署、多用户权限隔离和权限撤销后本地缓存治理尚未完成。

### 19.3 分类与答案验证

仅当编号为 ST1126-2、revision 为 AC/AD，且两份字节哈希分别如下时，使用 `verified_st1126_ac_ad` 分类配置：

```text
AC  7a012bd5989d6f5d92310cc402eeb61029dfa175c044c6149675d119aede9651
AD  1a4a426e372a0fda08ce7c74d16ff433593bd3b71e6c1485d1e6bd18a6e68c7a
```

该配置复用原分类/检索规则，而非预填结论：24 处差异分为审批/历史 8、编辑 7、引用 1、要求 5、术语 2、未分类 1。审批和未分类变化仍保留供复核，不自动推导业务影响。动态 child 不启用原固定文件名样本提示；D2000034047、D2000034046 原文缺失继续列为证据边界。其他字节或未来大版本采用通用文本候选，不套用这对样本的位置规则。

修正后真实模型 `azure/gpt-4.1-mini` 曾成功生成完整比较及七份文档的影响候选，通过变化覆盖和来源校验；比较保留 24 处差异并归为六个主要主题。点击引用已打开 AD.9 原文、准确对象 ID 和匹配哈希。以上属于上一版固定流程的验证，不代表后续对话路由已验证。模型配置后来切换为 `azure/gpt-6-luna`。

**结构校验不代表每句模型解释正确。** 本次生成的比较仍将工厂 DA/CRB 例外并入持续时间例外主题，并过度推断缺失工作指令所允许的时限。这是待完善的语义质量边界；目前应作为带原文的复核助手，不能把引用例外直接解释为已证实的特定时限许可或下游冲突。审批变化误入业务候选的问题已在确定性分类层排除，业务结论仍须负责人核对。

## 20. 自然聊天与受控工具路由

聊天入口采用模型生成的 JSON Schema 工具计划，后端按固定白名单执行，再将工具结果交给模型组织答案。该实现不是模型可调用任意 URL、命令或 Windchill 写操作的通用 Agent，也不依赖网关原生 function-calling 协议。

计划操作包括：普通对话、元数据查询、Document Tree 直接子项计数/列表、指定文档正文问答、最新两个大版本比较、下游影响分析、基于上一回答的追问及必要澄清。普通对话不连接 Windchill；工具计划中的文档编号和版本由 Python 校验，子文档必须在本次 Document Tree / Latest 直接子项范围内。计数和版本选择由程序计算。文本问答继续使用原检索、来源锚点和答案校验；树/元数据结果携带读取范围及时间，不伪装成段落引用。

正文按需获取：树和元数据查询不下载正文；指定文档问答仅获取选中的版本；比较/影响流程才获取所需父子文件。缓存标识绑定精确 WRS 对象，刷新失败不覆盖之前的快照。错误记录阶段，允许明确基于先前成功答案追问。

本节描述代码实现目标和边界；新路由、连续工具决策及 GPT-6 Luna 的真实聊天语义效果**待用户在网页端验收**。此前已知的 Windchill 登录页会话过期需在原标签页重新登录；不要为此自动新开浏览器或提取凭证。
