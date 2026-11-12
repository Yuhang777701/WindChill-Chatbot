# Windchill Document Structure REST API 与 OAuth 会议记录

## 文档说明

- **主题：** Windchill Document Structure REST API 与 OAuth 接入
- **会议标题：** Windchill Oath Connection and REST API for STRUCTURE DOCUMENTs
- **会议日期：** 现有材料未注明
- **分享者：** Vaibhav Kadu
- **整理依据：** 用户提供的会议摘要、Vaibhav 邮件正文、OAuth 配置文件字段，以及一次 DocMgmt v5 OData XML 响应。
- **证据边界：** 本文不是会议原始 transcript 的逐字稿；会议中的 API 行为以实际环境测试为准。

> 不在本文记录 Client Secret、访问令牌、Cookie 或其他凭证。请勿将这些信息提交到版本库或写入日志。

## 一句话总结

会议给出了读取 Windchill 文档结构的 API 线索，以及 OAuth 用户登录接入方向。2026-11-06 后续只读验证发现：对 ST1126-2 AD.9，`DocUsageLinks/DocUses` 和 REST `descendants` 都返回 ST1126 U.7；REST **`ancestors`** 则返回七个对象，其精确 ID 经 WRS 查询后，编号及版本全部匹配此前 Demo 已核对的七份文档。这为替代页面取数找到了已实测的候选入口，但尚未接入 Demo，也未打通本地后端 OAuth。详见第 8 节。

## 1. 文档结构 API

### 1.1 REST Structure API

邮件原始接口形式（保留原文；用户于 2026-11-06 确认已与 mentor 核实 URL 没有问题）：

```http
http://<hostName>/Windchill/servlet/rest/structure/objects/VR:wt.doc.WTDocument:437458392/descendants?$select=Number,Name,Description,Location$orderby Name Desc
```

- 使用指定文档版本的 **VR（Version Reference）** 作为路径参数。
- `descendants` 从名称上看可能包含多层后代，不应未经测试就认为只返回直接子文档。
- 用户已确认 URL，不再将邮件排版视为已证实的接口错误，也不擅自改写参数。实际请求应通过 HTTPS 访问获准环境，并记录服务器是否接受查询参数及实际返回范围。
- 会议称此前使用的某个 Document Structure API 存在已向 PTC 报告的问题，并介绍了替代查询方式。具体问题、受影响版本及修复状态未在现有材料中明确。

### 1.2 DocMgmt OData API

邮件提供的接口形式：

```http
GET /Windchill/servlet/odata/v5/DocMgmt/Documents(
    'VR%3Awt.doc.WTDocument%3A<branchIDiterationInfo>'
)/DocUsageLinks?$count=false&$expand=DocUses
```

其目的，是以一个具体版本的文档为上下文读取 `DocUsageLinks`，并通过 `DocUses` 展开关联的文档对象。邮件示例使用 **DocMgmt v5**，不是项目现有调研文档中的 v7 请求。

### 1.3 OR 与 VR

根据会议和邮件中的解释：

| 标识 | 邮件中的含义 | 用途提示 |
|---|---|---|
| `OR:wt.doc.WTDocument:<idA2A2>` | Object Reference；邮件将其对应到数据库对象的 `idA2A2` | 标识对象记录 |
| `VR:wt.doc.WTDocument:<branchIDiterationInfo>` | Version Reference；邮件将其对应到 `branchIDIterationInfo` | 标识版本分支；结构查询示例使用此引用，其 iteration 解析规则需验证 |

`:` 在 URL 中可编码为 `%3A`。OR 与 VR 指向语义不同，不能只替换字符串前缀后假设结果等价。邮件里的数据库 SQL 是诊断示例，不意味着应用应直接查询 Windchill 数据库；应用优先使用获准的 API。

**精确版本注意：** 不能把 VR 本身当作锁定某个 iteration 的保证。读取具体文件或比较版本时，应核对实际返回的 `ID`、`VersionID`、`Revision` 和 `Version`，保留具体对象身份，而非假定同一 VR 永远解析到同一个 iteration。

## 2. 已提供的 v5 API 响应

用户提供的 XML 是以下查询形式返回的 Atom/OData feed：

```http
GET /Windchill/servlet/odata/v5/DocMgmt/Documents(
    'VR:wt.doc.WTDocument:437458392'
)/DocUsageLinks
```

响应中显示了两条 `DocumentUsageLink`，每条均展开了一个 `DocUses` 文档：

| 子文档编号 | 响应中的版本 | 状态 |
|---|---|---|
| `DQIQA018` | `AA.8` | `Released (Prod Rel)` |
| `WQIFA013` | `F.7` | `Released (Prod Rel)` |

这是一项有价值的正向证据：**该环境中的 DocMgmt v5 `DocUsageLinks` 查询，对这个 VR 返回了结构关联文档及其元数据。**

但响应尚不能证明：

- 这两条就是该版本的全部关系（所贴内容没有展示总数或分页元数据）。
- 该结果与 Windchill 页面上的 Document Tree / Latest 范围完全一致。
- API 返回的一定只有直接子项，或一定覆盖整棵树。
- 该响应是通过 OAuth 而不是其他已认证会话取得的。
- 该接口已适用于目标项目的 `ST1126-2` 测试案例。

响应里的 `Latest=true` 是对象字段，不能单独作为“全局最新版本”“最新已发布”或“当前生效版本”的证明。分析时应保留响应提供的版本、状态和对象标识。

## 3. OAuth 登录与应用接入

用户于 2026-11-06 进一步确认 mentor 的接入要求，后续 OAuth 实现及验证固定使用以下配置，不再将环境或应用回调地址列为待选择项：

| 配置 | 已确认的值 | 用途 |
|---|---|---|
| Windchill 目标环境 | `https://windchilldev.seagate.com/Windchill/` | mentor 指定的已配置 OAuth 的服务端 |
| 本地应用入口 | `http://localhost:8501` | 本地应用需要在此端口接收请求；本项不限定应用框架 |
| 应用 OAuth 回调 / `redirect_uri` | `http://localhost:8501/callback` | 已注册的本地回调，应用须处理 `/callback` 路径 |

不是所有 Windchill 环境都已配置 OAuth。不得因 `windchill13` 中浏览器取数成功，就认为该环境支持同一套后端 OAuth 接入。

会议描述的概念流程为：

```text
应用发起 OAuth 登录
        ↓
用户使用公司身份完成登录
        ↓
应用取得 token
        ↓
应用携带 token 调用 Windchill REST API
        ↓
Windchill 按登录用户的权限返回数据
```

邮件明确要求不要把 Client ID 和 Client Secret 写进源码，并建议通过环境变量或 `.env` 管理。若使用 `.env`，必须确认它已被 `.gitignore` 排除；生产环境应使用公司批准的密钥管理方式。前端代码、模型输入、普通日志中都不应出现 Secret 或 token。

本地接入配置现保存于 [.env.oauth.local](./.env.oauth.local)，由已有 `.env.*` 忽略规则覆盖；原始 `OauthDetails.txt` 也已加入忽略规则。应用仍需显式加载该文件或对应环境变量，不能把“文件已保存”写成“OAuth 已打通”。忽略规则不会取消已跟踪文件的 Git 跟踪状态；当前终端限制下未能核实这两个文件的跟踪状态。真实 Secret 已在聊天中出现，建议由管理员轮换，且不在本文记录其值。

### 已确认的应用回调与配置文件的区别

本项目应用使用 **`http://localhost:8501/callback`**，不再因为 [OauthDetails.txt](./OauthDetails.txt) 记录了另一个服务端地址而要求用户重新选择。文件中 Windchill 服务端回调地址的内部用途尚未独立核实，但不应拿它替换应用已确认的 localhost 回调。

实施时需保持授权请求和换取 token 时的 `redirect_uri` 与注册值一致，不能擅自改成 `127.0.0.1`、其他端口或路径。应用运行在本机，业务 API 请求则发往 `windchilldev`；它们不是同一个地址。

尚需实际验证的是授权流程、token 受众/资源、scope、有效期和续期、用户权限映射及后端凭证处理，而不是重新确认上述两个已指定的地址。Client Secret 只能由获准的后端组件持有，不能交给前端或模型。

会议提到 Tier 2 后 token 问题应有所改善，但 Tier 2 可能涉及模型服务的配额或访问等级；它不能代替验证 Windchill OAuth 和 API token。

## 4. 与项目现有 API 调研的关系

项目已有的 [WINDCHILL-WRS-API.md](../WINDCHILL-WRS-API.md) 记录了 DocMgmt v7 的样本测试，包括使用 OR 对象引用查询结构，以及 `GetDocStructure` 的结果。该测试与本次邮件/响应中的 **v5 + VR** 查询并非相同请求，因此结果不应直接互相否定。

项目现有记录还指出：目标案例的 Document Tree / Latest 与已测 WRS 结构方向/结果有差异。本次提供的 XML 证明另一条 v5 查询路径可以返回结构关联，但样本文档并非已确认的 `ST1126-2` 七个下游文档。因此，目标案例仍需逐项核对。

## 5. 建议的验证步骤

1. **使用已确认的 URL：** 按 mentor 提供且用户已确认的请求测试；继续核对分页方式、响应层级及版本解析规则。
2. **选定同一测试对象：** 明确一个 Windchill 文档编号、revision、iteration 和对应 VR；不要用不同版本的 OR/VR 做结果对比。
3. **并行验证两种接口：** 对同一 VR 调用 Structure `descendants` 和 DocMgmt v5 `DocUsageLinks?$expand=DocUses`，记录响应状态、对象编号、版本及关系方向。
4. **对照页面：** 与相同版本/配置条件下的 Document Tree 对照，区分直接子项、深层后代、历史版本及分页结果。
5. **验证 OAuth：** 使用已确认的 `windchilldev` 环境和 `http://localhost:8501/callback`，验证 token 流程并调用只读元数据请求；不要将登录成功等同于结构接口和文件下载均已验证。
6. **验证反向关系：** 若目标是“子文档变更会影响哪些父文档”，还需验证从子项反查父项的受支持导航/接口，不能只依赖从父到子的结果。
7. **记录边界和失败：** 对权限拒绝、无内容、分页未完成、版本缺失等情况明确报告，不将其伪装成“无相关文档”或“无影响”。

## 6. 尚待确认的问题

- REST Structure API 的已知问题是什么？影响哪个 Windchill/WRS 版本？
- `descendants` 是直接子项还是递归后代？有无最大深度、分页或版本解析规则？
- `DocUsageLinks` 的关系方向、目标版本选取规则，是否与 Document Tree / Latest 一致？
- XML 响应中的两条关系是否完整？是否存在 `nextLink`、总数或权限过滤？
- 目标 `ST1126-2` 的准确 VR 是什么？v5 请求是否能返回与页面七个子项一致的集合？
- OAuth 环境和应用回调已确认，见第 3 节；配置文件中另一个服务端回调的用途未核实，不改变本地应用的指定回调。
- OAuth token 的受众、scope、授权类型、用户身份传递及续期方式是什么？
- 会议提到的 Tier 2 解决的是哪类 token/配额问题，是否与 Windchill OAuth 无关？

## 参考材料

- [OAuth 配置记录](./OauthDetails.txt)（含敏感配置；不要复制 Secret 到本文或 Git）
- [项目 WRS API 调研](../WINDCHILL-WRS-API.md)
- [项目 Demo 说明](../WINDCHILL-CHATBOT-DEMO.md)

## 7. 2026-11-06 验证启动与环境阻塞

用户已授权开始只读验证，目标是核对 ST1126-2 的结构结果，并验证 OAuth 后端接入条件。

| 尝试 | 实际结果 | 能否据此判断 API 可用 |
|---|---|---|
| 打开 `https://windchill13.seagate.com/Windchill/` | 浏览器工具报告该域名被网络策略阻止，并指向 `chat.agent.sandbox.network.allowedDomains` / `chat.agent.sandbox.network.deniedDomains` 设置 | 不能；这是工具网络限制，不是 Windchill 响应 |
| 通过终端检查 Git 状态和 Python/Node 命令 | 命令执行前报 `Invalid sandbox host rule: use a hostname, IP address, or *.example.com (no URL or port)` | 不能；终端尚未执行任何 API 请求 |
| 阅读现有客户端代码 | 当前 `WrsClient` 固定 DocMgmt v7，文档查询选取字段未包含 `VersionID`，`document_url` 仅接受 OR | 证明当前客户端还不能直接套用会议中的 v5 + VR 路径，不等于服务端拒绝该路径 |

本轮未取得新的 HTTP 状态、ST1126-2 的 VR、结构结果或 OAuth token；未修改 Windchill 数据，也未修改认证/客户端实现。

继续验证前，需要修复沙箱主机规则格式，并在公司允许范围内放行必要主机：

- `windchill13.seagate.com`：现有样本与 Demo 关系核对。
- `windchilldev.seagate.com`：mentor 指定的 OAuth 开发环境。
- `login.microsoftonline.com`：所提供 OAuth 配置中的身份平台；登录若需要其他域名，应根据实际提示再确认。
- 本地回调 `http://localhost:8501/callback` 的服务访问须获准；网络主机规则应填写主机名，不填写完整 URL、端口或路径。

如域名同时被拒绝规则命中，需要按公司政策处理对应拒绝项。不得通过其他工具、代理或关闭安全检查绕过限制。

### 10:20 设置调整后重试

- Windchill 浏览器入口现已可访问，并跳转到 Microsoft 公司 SAML 登录页；不再是入口域名直接被策略阻止。
- 登录页正文为空，控制台出现多个 `net::ERR_BLOCKED_BY_CLIENT`。页面资源涉及 `login.live.com`、`aadcdn.msauth.net`、`aadcdn.msftauth.net` 和 `login.microsoftonline.com`。尚未逐个确认具体阻止项，应检查对应域名策略；不能将空白登录页理解为认证成功或 Windchill API 失败。
- 终端仍在命令执行前报相同的 `Invalid sandbox host rule`，说明格式错误尚未消除或更改尚未应用。
- 本次仍未取得已认证的业务 API 响应，也未启动 OAuth 后端服务。

## 8. 2026-11-06 后续只读实测：反向结构入口

### 8.1 认证与环境

- 已通过浏览器进入 `windchill13` 和 `windchilldev`，并分别取得 DocMgmt v5 的业务 JSON 响应。
- 这些请求使用已认证的浏览器上下文，不是本项目后端通过 OAuth 取得 token 后发出的请求。
- 两个环境的样本文档版本不同，不跨环境复用对象 ID 或假定内容相同。
- 后续后端 OAuth 接入已指定使用 `windchilldev` 和 `http://localhost:8501/callback`。第 8.3 节七项精确版本匹配来自 `windchill13`，不能直接当作开发环境的同版本验证结果。

| 环境 | ST1126-2 样本 | 对象 ID | VersionID / VR | 状态 |
|---|---|---|---|---|
| `windchill13` | AC.4 | `OR:wt.doc.WTDocument:1192616199` | `VR:wt.doc.WTDocument:654390140` | Released (Prod Rel) |
| `windchill13` | AD.9 | `OR:wt.doc.WTDocument:1192633403` | `VR:wt.doc.WTDocument:1192633402` | Released (Inactive) |
| `windchilldev` | AC.3 | `OR:wt.doc.WTDocument:657871158` | `VR:wt.doc.WTDocument:654390140` | Released (Prod Rel) |
| `windchilldev` | AD.8 | `OR:wt.doc.WTDocument:1180246095` | `VR:wt.doc.WTDocument:797785684` | Released (Prod Rel) |

查询按编号过滤，选择 `ID,VersionID,Number,Revision,Version,State,MasterID` 等字段；两个环境各返回 19 条版本记录及 `@odata.count=19`，未显示下一页链接。表中仅列出本次关注的 AC/AD，不将环境间的状态差异解释为业务批准结论。

### 8.2 正向接口并不返回目标七项

在 `windchill13` 查询 AD.9 的实际 VR：

```http
GET /Windchill/servlet/odata/v5/DocMgmt/Documents('VR:wt.doc.WTDocument:1192633402')/DocUsageLinks?$count=true&$expand=DocUses($select=ID,VersionID,Number,Name,Version,State)&$format=json
```

实际返回 `@odata.count=1`：

- 关系：`OR:wt.doc.WTDocumentUsageLink:1192633409`。
- `DocUses`：ST1126 U.7，`OR:wt.doc.WTDocument:1111803734`。
- 这不是目标七份文档。

按邮件原格式（只替换环境及目标 VR）请求：

```http
GET /Windchill/servlet/rest/structure/objects/VR:wt.doc.WTDocument:1192633402/descendants?$select=Number,Name,Description,Location$orderby%20Name%20Desc
```

返回 XML，包含同一个 ST1126 对象和同一个使用关系。因此，mentor 给的路径可以取得数据；但这不证明服务器按预期解释了每个查询参数，也不表示默认方向符合 Demo 的下游口径。

在 `windchilldev`，AD.8 的 v5 `DocUsageLinks/DocUses` 同样返回一条关系，目标也是 ST1126 U.7。仅改变 v5/v7 或 OR/VR，不能认为就能解决方向问题。

### 8.3 反向 `ancestors` 返回目标对象

对 REST Structure 路径测试反向入口：

```http
GET /Windchill/servlet/rest/structure/objects/VR:wt.doc.WTDocument:1192633402/ancestors?$select=Number,Name,Version
```

实际 XML 返回七个对象。虽然响应根元素名仍是 `descendantList`，请求路径为 `ancestors`；不能仅凭 XML 元素名推断业务方向。响应中的对象 ID、关系 ID、`parentId` 及树路径可用于记录来源。

该响应未提供可直接用于核对的 `Version` 属性。因此，再以返回的七个精确对象 ID 构建一个有界的 WRS 查询：

```http
GET /Windchill/servlet/odata/v5/DocMgmt/Documents
    ?$filter=ID eq '<returned OR 1>' or ID eq '<returned OR 2>' or ...
    &$select=ID,VersionID,Number,Version,State
    &$count=true
    &$format=json
```

以上是查询形状示意；实际请求对字符串和查询参数进行 URL 编码，不包含省略号。实际 JSON 返回 `@odata.count=7`，七个对象如下：

| 编号 | 版本 | 精确对象 ID | 状态 |
|---|---|---|---|
| 10404100 | V.4 | `OR:wt.doc.WTDocument:1192624196` | Released (Prod Rel) |
| CC0302 | AE.4 | `OR:wt.doc.WTDocument:1192630126` | Released (Prod Rel) |
| D0000153955 | AH.3 | `OR:wt.doc.WTDocument:1192630157` | Released (Prod Rel) |
| FMITW015 | D.6 | `OR:wt.doc.WTDocument:1192630193` | Released (Prod Rel) |
| RPSGL001 | AC.3 | `OR:wt.doc.WTDocument:1192632474` | In Work (Prod Rel) |
| QPR00029 | M.9 | `OR:wt.doc.WTDocument:1192633428` | Released (Inactive) |
| RQIDC001 | AV.4 | `OR:wt.doc.WTDocument:1192633465` | Released (Prod Rel) |

**七个编号和版本全部匹配项目此前记录的 Document Tree / Latest 七个直接节点。** 这是从指定 ST1126-2 VR 出发，经 API 取得对象，再解析精确版本的正向进展；不是对全库扫描，也没有先用七个编号作为 `ancestors` 的输入。

仍需保留边界：

- 此次访问了 AD.9 信息页，但工具点击 Document Tree 标签时超时，未完成该标签的重新读取。上面的“匹配”是与此前已验证并记录的清单比较，不是本轮重新确认当前 UI。
- 只验证指定用户、环境、对象和请求；未验证其他文档、历史配置、分页上限、任意深度遍历或完整性保证。
- API 的结构方向与业务影响方向不同：业务上称为“下游”的实施文档，在此使用关系模型中通过 `ancestors` 返回。不能全局反转所有关系含义。
- 本次没有重新下载正文，没有重新运行 diff、影响分析或模型调用。
- 浏览器导航未提供可单独核对的 HTTP 数字状态；本文依据实际读取的 XML/JSON 业务响应记录成功取数，不补写未经观察的 HTTP 200。

### 8.4 终端限制的进一步定位

用户设置中的 `allowedDomains` 第一项为空字符串 `""`。经用户明确同意，已只删除该无效项，保留其余域名及沙箱安全设置。

删除后，终端不再报无效主机格式，而是在执行前报告：

```text
Sandboxing is enabled but this policy is not supported on this host:
This Windows host cannot run a sandbox proxy or host rules.
```

错误提供的支持说明：<https://aka.ms/ghcp-sandbox-os-support>。

因此，继续添加域名不能解决当前终端问题。需由用户/管理员确认受支持的 Windows 与沙箱运行环境或公司批准的策略；本轮未关闭沙箱、移除有效安全策略或使用其他执行工具绕过限制。

### 8.5 当前完成度

| 项目 | 状态 |
|---|---|
| mentor 正向接口对目标 VR 的响应 | 已取得，返回 ST1126 U.7 |
| 自动发现与 Demo 七项一致的反向结构对象 | 已通过 `ancestors` 样本验证，并逐个精确 ID 核对版本 |
| 当前 Document Tree 标签重新核对 | 未完成，工具点击超时 |
| OAuth 开发环境浏览器业务访问 | 已验证，不等同后端 OAuth |
| 本地 callback、授权码交换、token 续期及 Bearer API 请求 | 尚未验证；终端受平台/沙箱兼容性阻塞 |
| 将 API 结果接入 Demo，替换页面树适配器 | 尚未实施；需保留现有行为并补充针对性测试 |

## 9. 独立 OAuth 验证程序已准备

用户确认普通 VS Code 终端可以运行 Python。由于 Agent 的自动执行环境仍受 Windows/沙箱兼容性限制，采用“准备代码及静态检查，由用户在公司允许的普通终端启动”的方式推进，不关闭沙箱或通过其他执行工具绕过限制。

- 程序：[demo/oauth_probe.py](../demo/oauth_probe.py)。
- 专用依赖：[demo/requirements-oauth.txt](../demo/requirements-oauth.txt)，不改变原 Demo 的依赖或聊天主流程。
- 合成测试：[demo/test_oauth_probe.py](../demo/test_oauth_probe.py)，不读取真实凭证、不请求公司服务器。
- 配置：加载本地 `.env.oauth.local`，同名环境变量可覆盖文件；应用回调固定为 `http://localhost:8501/callback`。
- MSAL 负责授权码流程；使用 `form_post` 接收回调，校验 state、十分钟有效期及单次使用。凭证、授权响应和 token 不写入日志或持久化缓存。
- API 探测仅请求 ST1126-2 元数据，令牌不出现在 URL 或页面；保持 TLS 校验，并禁止携令牌跟随重定向。
- 页面分别显示是否取得 access token、是否取得 API JSON，以及本页条数和分页标记。不下载文档、不调用模型、不修改 Windchill 对象。

默认 API 根路径为此前通过浏览器读取过的 `windchilldev` DocMgmt v5 路径。这不证明该路径接受 OAuth 令牌。若返回登录重定向，需要确认受支持的 OAuth API 入口。程序允许显式配置同主机的 `/Windchill/oauth/servlet/odata/v5/DocMgmt` 候选路径，但不会自动回退，也不宣称该路径已验证。

### 检查结果与待运行步骤

- Pylance：程序和测试文件均无语法错误；测试文件无诊断项。
- 编辑器当前环境尚未解析 `msal`、`dotenv` 和 `requests` 导入，需安装专用依赖。程序另有标准库覆写方法的未使用参数提示。
- **合成测试尚未实际执行；本地服务尚未启动；公司登录、授权码交换和 OAuth API 读取尚未验证。** 静态检查不替代这些步骤。

在项目根目录的普通终端逐条执行；上一步失败时先停止并处理错误：

```powershell
python -m pip install -r .\demo\requirements-oauth.txt
python -m unittest discover -s .\demo -p test_oauth_probe.py
python .\demo\oauth_probe.py --check-config
python .\demo\oauth_probe.py
```

打开 `http://localhost:8501/`，点击公司登录按钮，并由用户完成登录/MFA。只分享程序的脱敏状态或错误码，不分享配置文件、回调表单、授权码或 token。详细说明见 [Demo README](../demo/README.md#standalone-oauth-verification)。

## 10. 用户普通终端实测：身份资源解析错误

用户反馈：

1. 专用依赖安装后，合成测试结束显示 `OK`。该测试由用户运行，不是 Agent 执行。
2. 本地页面显示 OAuth Probe 的 Ready 状态，证明本地服务已启动并响应；此时 access token 和 API JSON 状态均为 no。
3. 点击公司登录后，程序返回 `invalid_resource (AADSTS500011)`，没有取得 access token，也没有进入 Windchill 元数据请求。

微软[官方错误说明](https://learn.microsoft.com/en-us/troubleshoot/entra/entra-id/app-integration/error-code-aadsts500011-resource-principal-not-found)指出，该错误表示请求的资源主体在租户中未找到，可能与资源应用未预配、未获得同意、资源 URI 不正确或租户不正确有关。现有证据不足以断言其中某一个原因。

需由 mentor/身份平台管理员核对资源 API 的 Application ID URI、完整 delegated scope、所属 tenant，以及 Enterprise application / service principal 的预配和 consent。客户端 Client ID 不应被自动当作资源 API ID；只有管理员确认两者一致时才可使用对应的 scope。

不改动已确认的 localhost callback，不猜测替代 scope、租户或授权类型，也不将此错误归因于 Windchill 文档关系或内容下载。

程序原先将所有 MSAL 错误统一标为 Token exchange。现已区分回调携带的授权错误与真正的令牌交换错误，并补充对应合成测试。首次反馈的旧提示不能单独证明错误最初来自授权端点还是 token 端点。修改后的测试及真实登录仍需再次运行，不能沿用修改前的 `OK` 作为新测试已通过的证明。

### 后续直接复现与配置诊断

- Agent 已直接打开运行中的 `http://localhost:8501/`，读取到同一脱敏错误，再导航到本地 `/login` 重新发起登录，回到 `/callback` 后仍收到 `invalid_resource (AADSTS500011)`。这不是仅根据用户描述推测的故障。
- 本地配置文件 `.env.oauth.local` 存在；同目录 `.env.oauth` 未找到。运行中应用仍显示旧版统一的 Token exchange 提示，说明修改后需要重新启动进程。
- 文件参数存在不等于已证明它们就是进程的有效参数：同名环境变量可能覆盖文件，运行中进程也不会自动重新读取文件。
- 新增非敏感诊断：页面显示有效 Authority、Requested scope 和应用回调；`--check-config` 另显示配置文件路径和被环境变量覆盖的键名。不会显示 Secret、授权码、token 或原始回调。
- 尚未确认当前进程的有效 scope 是否与文件完全一致；应先重启并核对这些诊断，再判断资源应用/租户侧是否需要调整。

## 11. 2026-11-11：OAuth 登录及 PTC 服务入口验证成功

用户更新本地连接配置后，Agent 复现了配置读取失败：文件使用 `WC_*` 字段，而验证程序只识别原来的 `WINDCHILL_*` 字段。旧版校验还只接受 `api://` scope 和 DocMgmt v5 路径，无法使用此次提供的 HTTPS delegated scope 及 PTC v4 入口。

已修复 [OAuth 验证程序](../demo/oauth_probe.py)，并同步 [使用说明](../demo/README.md#standalone-oauth-verification)：

- 兼容新旧字段名，以及用户提供的 `Client ID=...`、`Client Secret=...` 本地凭证标签，不重写或输出凭证文件。
- 环境变量可跨字段别名覆盖文件；同一来源的别名值冲突会明确报错，不显示值。
- 接受完整的 HTTPS 或 `api://` delegated `WINDCHILL_READ` scope。本次使用 `https://seagate.com/windchill/WINDCHILL_READ`；不使用参考字段中的 `.default` 替代它，也不根据 Client ID 猜测资源 URI。
- 应用回调仍为已注册的 `http://localhost:8501/callback`。配置中的 Windchill 服务端 callback 仅作参考。
- 对此次配置的 `/Windchill/oauth/servlet/odata/v4/PTC` 请求服务目录，不错误地拼接 `/Documents`、猜测其他 API 路径或跟随目录内的 URL。
- 页面分别显示 access token、API JSON 和文档元数据的验证状态，保留 TLS 校验、state 校验、单次回调及禁止携令牌跟随重定向等行为。

### 验证证据

- Agent 使用项目虚拟环境实际运行 [OAuth 合成测试](../demo/test_oauth_probe.py)：**32 项通过**。
- 实际本地配置通过 `--check-config`；有效 scope、localhost 回调及 PTC API 根地址与新配置一致，无环境变量覆盖。编辑器对程序和测试均未报告错误。
- Agent 浏览器访问 localhost 被沙箱网络策略拒绝；工具启动的服务虽显示成功绑定端口，用户浏览器当时也无法访问，因此未把启动日志等同于真实登录成功。
- 用户随后在普通 PowerShell 终端运行同一程序，并完成浏览器登录。用户于 2026-11-11 提供的脱敏结果为：

```text
Access token acquired and PTC service index verified. Document metadata was not requested.
Access token acquired: yes. API JSON verified: yes.
Document metadata verified: no.
```

返回目录包含 `GetCSRFToken`、`GetAllStates`、`GetWindchillVersion` 等 `FunctionImport`。这证明本次本地授权码流程已取得 access token，且该 token 可用于读取所配置的 PTC 服务入口；旧的资源解析错误未在本次成功流程中重现。

**当前边界：** OAuth 登录及 PTC 服务目录验证已完成；`Document metadata verified: no` 是未请求文档元数据的预期状态，不是认证失败。仍未验证 OAuth DocMgmt 文档查询、ST1126-2 读取、结构接口、token 续期或 OAuth 接入聊天主流程。后续需要独立验证文档 API，不能将此前浏览器会话取数的结果直接视作 OAuth 文档访问证据。

## 12. 2026-11-11：主程序 OAuth 文档查询、结构关系及下载接入

用户要求将 OAuth 文档查询接入主程序，替代日常浏览器桥接，并选择单端口方案：

```powershell
& '.\.venv\Scripts\python.exe' '.\demo\app.py' --wrs-chat
```

聊天与回调共同运行在 `http://localhost:8501/`；需先停止占用同端口的独立 Probe。模型配置不变，OAuth 仍读取已有本地配置。主程序不再实例化浏览器桥接，不要求连接 Windchill 标签页，也不会在失败时回退到 Cookie 或其他来源。本地样本模式保持 8765。

### 实现范围

- [wrs_oauth.py](../demo/wrs_oauth.py) 提供内存令牌、账户缓存、静默续期、明确的重新登录状态，以及受限的后端 Bearer GET。
- DocMgmt 使用 `/Windchill/oauth/servlet/odata/v5/DocMgmt`；Structure 使用 `/Windchill/oauth/servlet/rest/structure/objects`。根路径沿元数据、分页、结构、缓存客户端、任务预算客户端及下载链路一致传递，不将 PTC v4 当作文档域。
- JSON/XML 不跟随重定向；原文件最多五次同一 HTTPS Windchill 来源的重定向，逐跳验证，绝不向其他主机转发 token。原有精确版本、文件大小/格式/哈希、引用和范围校验保持。
- 登录后检查 DocMgmt `$metadata` 的 `Documents` entity set。页面提供登录、本地退出和明确错误，分别显示登录与 API 验证状态。
- 用户最初遇到登录后跳回首页被 `Cross-site requests are not allowed` 拒绝。已确认是 OAuth 返回导航被来源检查阻断，并仅放行聊天首页的顶层 document navigation；API、iframe、登录发起和退出仍保留来源限制，回归测试通过。

### 实测与证据边界

1. 用户重启后成功登录并返回聊天页，显示 `Windchill OAuth connected`。
2. 用户确认 ST1126-2 版本/状态查询及直接下游编号/版本清单均成功。
3. 用户执行 CC0302 显式刷新、重新下载和正文问答。
4. Agent 只读取本地持久化执行事实，不输出业务正文或凭证：最近会话的 `metadata`、`tree_list`、`document_qa` 均为 `complete`；文件证据为 CC0302 AE.4、`acquisition=downloaded`、1,811,685 字节、已保存文件库。因此“本次下载”不只是模型文字声明。

自动回归：158 项无 socket 用例中 157 项通过，1 项因沙箱拒绝临时文件原子替换而受阻；五项现有本地 HTTP/浏览器用例因 loopback socket 拒绝而未继续执行。后续 19 项回调/登录相关测试，以及首页返回修复的 4 项针对性测试均通过。编辑器对修改的 Python/JavaScript 文件无错误；依赖一致性检查通过。额外离线浏览器验证超时后已停止，不记为通过。

完整自动网络/文件系统回归仍需获准的沙箱策略或用户普通终端环境。真实样本链路已由用户操作及持久化事实验证；长期 token 续期、全部文档权限、多用户隔离及生产部署未在本轮实测，不据此宣称已完成。
