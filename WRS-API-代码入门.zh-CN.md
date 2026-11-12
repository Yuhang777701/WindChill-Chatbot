# Windchill API 取数代码入门：代码、逐段解释和完整例子

更新日期：2026-11-09。

这份说明直接把相关代码放进来，不要求你一边阅读、一边切换多个源文件。目标是让你能回答三个问题：

1. 程序怎样告诉 Windchill“我要什么数据”？
2. 谁真正发送请求，谁处理返回结果？
3. 上周取得 Document Tree 关系的 API，和当前 Demo 代码有什么区别？

**当前范围：**Demo 默认使用 `windchilldev`，通过 Structure API 查询任意可见文档的上下游，支持追问下一层。OAuth 仍然搁置，取数仍使用已登录浏览器会话。本文的离线示例不会联网；在线示例需要用户授权和有效登录。

前面的 `windchill13` 地址及两条记录用于展示数据结构，不代表默认服务器或当前在线版本；第十二节注明了上周记录与当前实现的区别。

代码块分三种：**项目原代码**、**为讲解截取的代码片段**、**独立教学示例**。只有明确写了运行方法的独立示例，才适合整段复制执行。

## 一、先理解“调用 API”是什么意思

你在 Windchill 页面上搜索文档，需要输入编号、点击查询，然后看结果。

程序也能提出类似的请求，只不过不一定需要点击网页，而是把查询条件写进一个地址：

```text
我要什么：编号为 ST1126-2 的文档记录

发给谁：Windchill 的文档 API

怎样表达条件：Number eq 'ST1126-2'

返回什么：文档编号、版本、对象 ID、生命周期状态等数据
```

API 可以先理解成“服务器专门给程序使用的数据入口”。

### 1.1 阅读后面代码所需的几个词

| 名词 | 简单解释 | 本项目里的例子 |
|---|---|---|
| URL | 请求地址 | Windchill 的服务地址加上文档查询路径 |
| GET | 一种 HTTP 请求方法，用于读取资源 | 查询文档元数据 |
| 参数 | 给请求附加的条件 | 查询哪个文档、返回哪些字段 |
| JSON | 用字段名组织起来的数据格式 | `{"Number": "ST1126-2", "Version": "AD.9"}` |
| XML | 另一种数据格式，使用标签组织数据 | 上周 Structure API 返回的关系数据 |
| 元数据 | 描述文档的数据，不是文档正文 | 编号、名称、版本、状态 |
| 认证 | 证明“谁在访问” | 当前已登录的公司浏览器会话 |
| 客户端 | 帮程序组织请求、处理结果的一组代码 | `WrsClient` |

**查到版本信息，不等于下载了 Word 文件；查到树关系，也不等于读取了全部下游正文。**它们是不同的操作。

### 1.2 当前认证方式与 API 能力分开看

| 事情 | 当前状态 |
|---|---|
| 通过已登录的浏览器读取文档 API 数据 | 当前 Demo 有对应代码 |
| 读取当前 Demo 的 Document Tree 关系 | 已改为 Structure API，不再读取网页树视图 |
| 通过 `ancestors` / `descendants` 读取结构关系 | 已接入，支持切换根文档和上下游方向，每次读取一层 |
| 本地后端通过 OAuth token 直接访问 Windchill | 尚未打通，本周先搁置 |

所以，“OAuth 卡住”不意味着“API 没有进展”。上周的 API 进展发生在**已认证的浏览器上下文**里。

## 二、先看整个取数过程

以“查询 ST1126-2 的版本记录”为例：

```text
聊天功能需要文档记录
    |
    v
documents("ST1126-2")
    组织带查询条件的 API 地址
    |
    v
collection(url)
    负责收集列表、处理分页
    |
    v
json(url)
    交给请求函数，并检查返回数据
    |
    v
BrowserBridge.request(url, False)
    把任务交给已连接的 Windchill 页面
    |
    v
浏览器里的 fetch(url)
    使用当前页面的登录会话发出 GET 请求
    |
    v
Windchill 返回 JSON
    |
    v
JSON 沿原路返回，最终得到 Python 文档列表
```

这里最重要的是：

> **Python 决定要查什么、如何处理结果；浏览器负责用现有登录会话发出请求。**

不是大模型直接访问 Windchill，也不是把公司账号密码传给 Python。

## 三、第一段代码：保存服务器地址和请求方法

来源：[wrs.py](./demo/wrs.py)，`WrsClient` 类的开头。下面是项目原代码。

```python
class WrsClient:
    def __init__(self, base: str, request: Callable[[str, bool], dict]):
        parsed = urlsplit(base)
        if (
            parsed.scheme != "https" or not parsed.hostname
            or not parsed.hostname.endswith(".seagate.com") or parsed.port not in {None, 443}
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path.rstrip("/") != "/Windchill"
        ):
            raise ChatError("Use an approved HTTPS *.seagate.com/Windchill server URL.", 400)
        self.base = base.rstrip("/")
        self.api = self.base + "/servlet/odata/v5/DocMgmt"
        self.request = request
```

### 3.1 不熟悉 Python 时，先这样读

| 代码写法 | 含义 |
|---|---|
| `class WrsClient` | 定义一个“Windchill API 客户端”的类型 |
| `def` | 定义一个函数；放在类里面时也叫方法 |
| `__init__` | 创建客户端对象时，自动执行的初始化方法 |
| `self` | 当前这个客户端对象 |
| `base: str` | `base` 是服务器地址，预期为字符串 |
| `Callable[[str, bool], dict]` | `request` 是一个函数，接收地址和布尔值，返回字典 |
| `raise ChatError(...)` | 明确报错，而不是继续使用错误输入 |

类型注解告诉读代码的人和检查工具“期望什么类型”，但它本身不是网络请求，也不会自动完成所有输入校验。

### 3.2 地址怎样变化

假设 `base` 为：

```text
https://windchill13.seagate.com/Windchill/
```

`base.rstrip("/")` 去掉末尾的 `/`，得到：

```text
https://windchill13.seagate.com/Windchill
```

然后拼上 API 路径，得到 `self.api`：

```text
https://windchill13.seagate.com/Windchill/servlet/odata/v5/DocMgmt
```

可以拆成：

| 地址部分 | 含义 |
|---|---|
| `https://windchill13.seagate.com` | 本例使用的服务器 |
| `/Windchill` | Windchill 应用入口 |
| `/servlet/odata` | OData API 路径 |
| `/v5` | 当前代码使用的 DocMgmt API 版本，不是 Windchill 产品版本 |
| `/DocMgmt` | 文档管理域 |

这段代码会检查 HTTPS、服务器域名和路径等基本约束；具体环境是否获准使用，仍需要公司的审批与配置，不能只靠域名检查判断。

### 3.3 `self.request = request` 为什么重要

它的意思是：“记住外部交给我的请求函数，以后需要取数时就调用它。”

项目在 [wrs_chat.py](./demo/wrs_chat.py) 中有这句原代码：

```python
return WrsClient(self.base, self.browser.request)
```

这里没有给出 `request(...)` 的括号，是在**把函数交给客户端**，不是当场执行请求。

因此，在当前 Demo 中，客户端里的 `self.request(...)` 实际会调用浏览器桥的 `request(...)`。

这也解释了为什么 [wrs.py](./demo/wrs.py) 里面没有直接用 Python 的 `requests.get()`。

## 四、第二段代码：按编号构造查询

来源：[wrs.py](./demo/wrs.py)，`documents()`。下面是项目原代码。

```python
def documents(self, number: str) -> list[dict]:
    checked_component(number, "Document number")
    query = quote(f"Number eq '{number}'", safe="")
    return self.collection(f"{self.api}/Documents?$filter={query}&$select={DOCUMENT_FIELDS}&$count=true")
```

### 4.1 第一行：检查编号

```python
checked_component(number, "Document number")
```

程序先检查编号是不是符合要求的字符串。当前检查允许 1–80 个字符，由字母、数字、点、下划线和连字符组成，且首字符必须是字母或数字。

`ST1126-2` 符合要求。检查失败时会报错，不会把任意内容直接拼进请求。

### 4.2 第二行：生成查询条件并编码

```python
query = quote(f"Number eq '{number}'", safe="")
```

分两步理解：

1. `f"..."` 是 Python 的格式化字符串，会把 `{number}` 替换成实际编号。
2. `quote(..., safe="")` 对字符串进行 URL 编码。

传入 `ST1126-2` 时，编码前的条件是：

```text
Number eq 'ST1126-2'
```

`eq` 是 OData 的“等于”，所以这句话意思是：

> 只返回 `Number` 字段等于 `ST1126-2` 的记录。

编码后：

```text
Number%20eq%20%27ST1126-2%27
```

`%20` 表示空格，`%27` 表示单引号。不是条件变了，而是换成了适合放进 URL 的写法。

### 4.3 决定要哪些字段

```python
DOCUMENT_FIELDS = "ID,VersionID,Number,Name,Revision,Version,State,MasterID,LastModified"
```

| 字段 | 用途 |
|---|---|
| `ID` | 标识一个具体文档对象，后续请求可以使用它 |
| `VersionID` | API 提供的 VR 版本引用，Structure 关系查询使用它，不能由 ID 猜出 |
| `Number` | 文档编号，如 ST1126-2 |
| `Name` | 文档名称 |
| `Revision` | 大版本标识，如 AC、AD |
| `Version` | 版本和迭代，如 AD.9 |
| `State` | 生命周期状态；可能是一个包含子字段的对象 |
| `MasterID` | 关联同一文档主身份，用于检查编号歧义等情况 |
| `LastModified` | 最后修改时间 |

### 4.4 最后一行：拼接完整地址

```python
return self.collection(f"{self.api}/Documents?$filter={query}&$select={DOCUMENT_FIELDS}&$count=true")
```

把前面两段拼在一起，请求地址是：

```text
https://windchill13.seagate.com/Windchill/servlet/odata/v5/DocMgmt/Documents?$filter=Number%20eq%20%27ST1126-2%27&$select=ID,VersionID,Number,Name,Revision,Version,State,MasterID,LastModified&$count=true
```

| 地址里的内容 | 含义 |
|---|---|
| `/Documents` | 查询文档集合 |
| `?` | 后面开始写查询参数 |
| `$filter=...` | 只取满足条件的记录 |
| `&` | 分隔多个查询参数 |
| `$select=...` | 指定希望返回的字段 |
| `$count=true` | 请求返回总记录数，帮助核对完整性 |

**这个请求没有指定 `Version eq 'AD.9'`，也没有只取 Released 状态。**所以不能把它理解成“直接查询最新已发布版本”。它先取得该编号的可见记录，指定版本或大版本选择另有代码处理。

## 五、第三段代码：请求 JSON 并检查结果

来源：[wrs.py](./demo/wrs.py)，`json()`。下面是项目原代码。

```python
def json(self, url: str) -> dict:
    if urlsplit(url).netloc != urlsplit(self.base).netloc or not url.startswith(self.api + "/"):
        raise ChatError("An API pagination URL left the configured DocMgmt service.", 502)
    result = self.request(url, False)
    if result.get("error"):
        raise ChatError(result["error"], 502)
    data = result.get("data")
    if not isinstance(data, dict):
        raise ChatError("Windchill returned an invalid JSON object.", 502)
    return data
```

逐句解释：

1. **检查地址范围。**请求不能离开配置的服务器和 DocMgmt API 路径，分页地址也需要检查。
2. **`self.request(url, False)`。**真正交给请求函数取数。`False` 表示这次要 JSON 数据，不是二进制文件。
3. **`result.get("error")`。**检查浏览器桥是否报告错误；有错误就停止。
4. **`result.get("data")`。**取出真正的 API JSON。
5. **`isinstance(data, dict)`。**检查 Python 中解析后的数据是否为字典。
6. **`return data`。**把 API 数据返回给调用者。

### 5.1 两层数据，容易混淆

**服务器返回的 JSON**可能长这样。下面是教学数据，不是完整实测响应：

```json
{
  "@odata.count": 2,
  "value": [
    {"Number": "ST1126-2", "Version": "AC.4"},
    {"Number": "ST1126-2", "Version": "AD.9"}
  ]
}
```

**浏览器桥返回给 Python 的结果**则在外面又包了一层：

```json
{
  "status": 200,
  "data": {
    "@odata.count": 2,
    "value": [
      {"Number": "ST1126-2", "Version": "AC.4"},
      {"Number": "ST1126-2", "Version": "AD.9"}
    ]
  }
}
```

外层 `status` 和 `data` 是项目请求函数组织的结果；里面的 `@odata.count` 和 `value` 才是 OData 响应。

因此，`json()` 先取外层的 `data`，`collection()` 再取内层的 `value`。

这些 `200` 和 `2` 是解释数据结构的示例值，不是声称本次重新取得了 HTTP 200 或系统只有两个版本。

## 六、第四段代码：收集列表和处理分页

来源：[wrs.py](./demo/wrs.py)，`collection()`。下面是项目原代码。

```python
def collection(self, url: str) -> list[dict]:
    from urllib.parse import urljoin

    values: list[dict] = []
    seen: set[str] = set()
    expected = None
    for _ in range(10):
        if url in seen:
            raise ChatError("Windchill pagination repeated a page; no complete result is available.", 502)
        seen.add(url)
        body = self.json(url)
        if "@odata.count" in body and expected is None:
            expected = body["@odata.count"]
            if isinstance(expected, bool) or not isinstance(expected, int) or expected < 0:
                raise ChatError("Windchill returned an invalid collection count.", 502)
        rows = body.get("value")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ChatError("Windchill returned an invalid document collection.", 502)
        values.extend(rows)
        if len(values) > 200:
            raise ChatError("Document lookup exceeds the 200-record demo limit; results are incomplete.", 422)
        link = body.get("@odata.nextLink")
        if not link:
            if expected is not None and len(values) != expected:
                raise ChatError("Windchill returned an incomplete collection; no version was selected.", 422)
            return values
        if not isinstance(link, str):
            raise ChatError("Windchill returned an invalid pagination link.", 502)
        url = urljoin(url, link)
    raise ChatError("Document lookup exceeds the ten-page demo limit; results are incomplete.", 422)
```

这段比较长，但核心只有四件事：

| 代码 | 简单解释 |
|---|---|
| `values = []` | 准备一个空列表，用来装所有页的文档 |
| `body = self.json(url)` | 请求当前这一页 |
| `rows = body.get("value")`、`values.extend(rows)` | 取当前页列表，追加到总列表 |
| `body.get("@odata.nextLink")` | 看服务器是否给了下一页地址 |

如果总共有 19 条记录，服务器可能一次全返回，也可能第一页 10 条、第二页 9 条。程序不能只读第一页就声称“全部查完”。

具体保护包括：

- `seen` 记住已经请求过的地址，防止分页重复循环。
- `range(10)` 限制最多请求 10 页。
- 总记录超过 200 条时明确报错，不静默截断。
- 服务器提供 `@odata.count` 时，最终检查实际收集条数是否等于总数。
- 没有总数时不能做总数核对；但仍然会沿服务器提供的下一页链接继续读取。

`return values` 返回的是 Python 列表，而不是带 `value` 字段的整包 JSON。

## 七、第五段代码：Python 把请求交给浏览器

来源：[wrs_bridge.py](./demo/wrs_bridge.py)，`BrowserBridge.request()`。下面是项目原代码。

```python
def request(self, url: str, binary: bool) -> dict:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != urlsplit(self.base).netloc:
        raise ChatError("The source request left the configured Windchill origin.", 502)
    return self.call("fetch", url=url, binary=binary)
```

解释：

1. `urlsplit(url)` 把地址拆成协议、主机、路径等部分。
2. 先检查 HTTPS 和配置的服务器，防止请求被交给错误的来源。
3. `self.call("fetch", ...)` 创建一个“读取这个地址”的浏览器任务，然后等待结果。

任务大致长这样。下面是结构示意，`example-job-id` 不是实际任务 ID：

```json
{
  "id": "example-job-id",
  "operation": "fetch",
  "url": "https://windchill13.seagate.com/Windchill/servlet/odata/v5/DocMgmt/Documents?...",
  "binary": false
}
```

其中 `...` 只是为了不重复长地址；不能把这个示意地址拿去执行。

**创建任务不等于发出了公司 API 请求。**浏览器脚本会向本地服务轮询任务，执行后把结果交回；Python 最多等待 90 秒。没有页面连接、超时或者任务失败时会报错。

这里有两个不同方向的通信：

```text
本地 Python 服务 <--> Windchill 页面中的桥接脚本
                          |
                          v
                    Windchill 公司 API
```

本地桥接用的临时 capability token 只是控制谁能交接本地任务，不是 Windchill OAuth access token。

## 八、第六段代码：浏览器真正发送请求

### 8.1 浏览器收到 `fetch` 任务

来源：[wrs_bridge.js](./demo/wrs_bridge.js)。下面是 `execute(job)` 中的项目原代码片段，不是独立可运行脚本：

```javascript
if (job.operation === "fetch") {
  const url = new URL(job.url);
  const documents = /^\/Windchill\/servlet\/odata\/v5\/DocMgmt\/Documents(?:\('[^']+'\))?(?:\/(?:Versions|PrimaryContent))?$/.test(url.pathname);
  const structure = /^\/Windchill\/servlet\/rest\/structure\/objects\/VR:wt\.doc\.WTDocument:\d+\/(?:ancestors|descendants)$/.test(url.pathname);
  if (url.origin !== location.origin || url.username || url.password ||
      !url.pathname.startsWith("/Windchill/") || (!job.binary && !documents && !structure)) {
    throw new Error("The job requested an unsupported read-only source path.");
  }
  return fetchWrs({url:url.href, binary:job.binary === true, limit:20 * 1024 * 1024});
}
```

| 代码 | 含义 |
|---|---|
| `job.operation === "fetch"` | 这是取数据任务 |
| `new URL(job.url)` | 把地址解析成可检查的 URL 对象 |
| `url.origin !== location.origin` | 不能请求与当前页面不同的服务器来源 |
| `url.pathname.startsWith(...)` | 检查路径是否在允许范围内 |
| `fetchWrs(...)` | 调用真正的 Windchill 请求函数 |
| `limit:20 * 1024 * 1024` | 二进制下载大小限制为 20 MiB |

**当前非二进制任务允许 DocMgmt v5 的指定 Documents 路径，以及经过约束的 Structure `ancestors` / `descendants` 路径。**不是任意 URL、任意 REST 操作都能交给桥接。

### 8.2 真正的 `fetch()` 在哪里

虽然下面是 JavaScript，它实际上保存在 [wrs.py](./demo/wrs.py) 的 `FETCH` 字符串里。[wrs_bridge.py](./demo/wrs_bridge.py) 的 `bridge_script()` 会把它填进浏览器脚本的 `__WRS_FETCH__` 位置。

以下是该字符串中与发请求相关的原代码片段；`xml` 用于区分 Structure XML 和普通 JSON 响应：

```javascript
const xml = new URL(url).pathname.startsWith("/Windchill/servlet/rest/structure/objects/");
let response;
try {
  response = await fetch(url, {
    headers: binary ? {} : {Accept: xml ? "application/xml" : "application/json"},
    credentials: "same-origin", mode: "same-origin",
    redirect: binary ? "follow" : "error",
    signal: AbortSignal.timeout(45000)
  });
} catch {
  return {error: "Network request failed or authentication redirected. Check the sign-in browser and retry."};
}
```

逐项解释：

| 写法 | 含义 |
|---|---|
| `fetch(url, {...})` | 浏览器发出 HTTP 请求 |
| 没写 `method` | 浏览器 `fetch` 默认使用 GET |
| `await` | 等待请求完成后再往下执行 |
| `Accept` | 元数据请求希望拿到 JSON；结构请求明确要求 XML |
| `binary ? ... : ...` | 根据“是不是文件请求”选择不同配置 |
| `credentials: "same-origin"` | 对同源请求使用浏览器现有凭证，例如当前会话 cookie |
| `mode: "same-origin"` | 要求请求保持同源，不作为跨域取数方案 |
| JSON 请求的 `redirect: "error"` | 遇到重定向就失败，不把认证跳转伪装成 API 数据 |
| `AbortSignal.timeout(45000)` | 45 秒后中止等待 |
| `catch` 返回 `error` | 明确告诉 Python 请求失败，不返回假的业务数据 |

这就是“复用已登录页面”的关键位置：**凭证由浏览器在同源请求中处理，不是代码把账号密码或 cookie 导出给 Python。**

### 8.3 怎么把服务器 JSON 交回 Python

下面截取的是 `FETCH` 中的 JSON 返回分支；在当前完整代码中，`if (!binary)` 内还会先处理 Structure XML 请求：

```javascript
if (!binary) {
  if (!/json/i.test(type)) return {error: "Expected API JSON, not a sign-in page.", status: response.status};
  return {status: response.status, data: await response.json()};
}
```

在到达这段代码前，原函数还会检查 HTTP 是否成功、返回内容类型等。

- `response.json()` 把服务器返回的 JSON 文本解析成 JavaScript 对象。
- `type` 是响应的 Content-Type，用于判断有没有错误地收到 HTML 登录页面。
- `{status: ..., data: ...}` 就是第五节所说的外层包装。
- 浏览器脚本通过本地结果接口把它交回 Python。

## 九、把这些函数串成一个实际取数例子

### 9.1 需求：读取 ST1126-2 的可见版本记录

在已经完成页面连接的 Demo 内部，可以这样理解调用。下面是上下文示意，**不是单独运行就能建立登录和桥接的脚本**：

```python
client = WrsClient(base, browser.request)
rows = client.documents("ST1126-2")
```

`base` 是配置的 Windchill 地址，`browser` 是已经连接并通过 WRS 检查的浏览器桥对象。普通终端里没有这些对象，复制这两行并不能直接取到公司数据。

执行顺序：

1. `documents()` 生成带编号筛选条件的地址。
2. `collection()` 请求一页或多页结果。
3. `json()` 通过 `browser.request()` 交接任务。
4. 页面里的 `fetch()` 使用已有登录会话发出 GET。
5. API 返回 JSON，浏览器桥包装结果并交回 Python。
6. `json()` 取出 `data`。
7. `collection()` 汇总 `value`，返回 `rows`。

### 9.2 返回数据如何变成 Python 对象

为方便看清楚，假设 API 只返回下面两条教学记录。它们省略了名称等字段，**不代表真实环境只返回两条或只包含这些字段**：

```json
{
  "@odata.count": 2,
  "value": [
    {
      "ID": "OR:wt.doc.WTDocument:1192616199",
      "Number": "ST1126-2",
      "Revision": "AC",
      "Version": "AC.4",
      "State": {"Display": "Released (Prod Rel)"}
    },
    {
      "ID": "OR:wt.doc.WTDocument:1192633403",
      "Number": "ST1126-2",
      "Revision": "AD",
      "Version": "AD.9",
      "State": {"Display": "Released (Inactive)"}
    }
  ]
}
```

经过 `collection()`，`rows` 就是 `value` 里面的列表。以下是读取它的教学代码：

```python
for row in rows:
    number = row["Number"]
    version = row["Version"]
    state = row["State"]["Display"]
    print(number, version, state)
```

逐行解释：

- `for row in rows`：依次取出列表里的每一条记录。
- `row["Number"]`：取这条记录的文档编号。
- `row["State"]["Display"]`：先取 `State` 对象，再取其中的 `Display`。
- `print(...)`：把结果显示出来。

基于上述教学记录，输出为：

```text
ST1126-2 AC.4 Released (Prod Rel)
ST1126-2 AD.9 Released (Inactive)
```

这段遍历假设所列字段存在。真实数据的字段缺失或结构不同需要显式检查，不能凭空补成成功结果。

### 9.3 如果只要 AD.9，程序怎样选

项目的 `resolve("ST1126-2", "AD.9")` 会先调用 `documents()`，再筛选精确版本。它的关键原代码片段如下：

```python
rows = self.documents(number)
exact = [row for row in rows if row.get("Number") == number and row.get("Version") == version]
```

第二行是“列表推导式”，意思是：

> 把 `rows` 中同时满足“编号相同”和“版本相同”的记录留下来。

`resolve()` 的完整实现还会在必要时查询 `/Versions` 历史记录，并检查最终对象是否唯一。它不是“随便选一条”，也不会把 AD.8 悄悄当成 AD.9。

### 9.4 查到元数据以后，怎样下载 Word

项目的 `download()` 会先查询主文件信息，再下载文件。以下是讲解用的关键语句摘录，**不含完整错误检查，不能作为完整下载脚本**：

```python
metadata = self.json(self.document_url(document) + "/PrimaryContent")
content = metadata.get("Content")
url = content.get("URL") if isinstance(content, dict) else None
result = self.request(url, True)
```

`/PrimaryContent` 返回主文件元数据，其中可能包含下载 URL、文件名和大小；`True` 表示随后要读取二进制文件。

项目原函数在发出下载前还会检查地址、文件类型、大小等，保存时会校验文件字节、DOC/DOCX 格式并记录哈希。因此，**读取 JSON 和下载正文是两个请求阶段，不是查到编号就拿到了正文。**

## 十、可以自己运行的 Python 示例：不联网演示同一条取数链

为了先理解 Python 数据流，这个例子使用真实的 `WrsClient`，但把浏览器请求函数换成一个“模拟返回数据”的函数。

它会实际执行 `documents()`、`collection()`、`json()` 和 `resolve()`，**不会访问 Windchill，不会登录，不会发送文档给模型**。模拟数据不是最新在线数据，也不能用于业务判断。

### 10.1 完整教学代码

在项目根目录打开普通终端，使用已安装 Demo 依赖的 Python 环境。下面是独立教学示例，和前面的原代码片段不同：

```python
from copy import deepcopy
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path.cwd() / "demo"))
from wrs import WrsClient

sample_body = {
    "@odata.count": 2,
    "value": [
        {
            "ID": "OR:wt.doc.WTDocument:1192616199",
            "Number": "ST1126-2",
            "Revision": "AC",
            "Version": "AC.4",
            "State": {"Display": "Released (Prod Rel)"},
        },
        {
            "ID": "OR:wt.doc.WTDocument:1192633403",
            "Number": "ST1126-2",
            "Revision": "AD",
            "Version": "AD.9",
            "State": {"Display": "Released (Inactive)"},
        },
    ],
}


def fake_request(url: str, binary: bool) -> dict:
    parsed = urlsplit(url)
    params = parse_qs(parsed.query)
    if (
        binary
        or parsed.scheme != "https"
        or parsed.netloc != "windchill13.seagate.com"
        or parsed.path != "/Windchill/servlet/odata/v5/DocMgmt/Documents"
        or params.get("$filter") != ["Number eq 'ST1126-2'"]
        or params.get("$count") != ["true"]
        or params.get("$select") != [
            "ID,VersionID,Number,Name,Revision,Version,State,MasterID,LastModified"
        ]
    ):
        raise ValueError("This example only supports the expected ST1126-2 metadata query.")
    print("URL:", url)
    print("binary:", binary)
    return {"status": 200, "data": deepcopy(sample_body)}


client = WrsClient(
    "https://windchill13.seagate.com/Windchill/",
    fake_request,
)
rows = client.documents("ST1126-2")
print("records:", len(rows))
for row in rows:
    print(row["Number"], row["Version"], row["State"]["Display"])

selected = client.resolve("ST1126-2", "AD.9")
print("selected:", selected["Number"], selected["Version"])
```

### 10.2 怎么运行

最容易避免缩进和粘贴问题的方式是先保存成一个临时 Python 文件：

1. 在 VS Code 按 **Ctrl+N** 新建空白文件。
2. 粘贴第 10.1 节代码块里面的完整代码，不要把 Markdown 的三个反引号一起复制。
3. 按 **Ctrl+Shift+S**，将它保存到项目根目录，命名为 `api_learning_example.py`。
4. 从 VS Code 菜单选择“终端 → 新建终端”，确认当前目录为项目根目录。
5. 使用已经安装 Demo 依赖的 Python 环境执行：

```powershell
python .\api_learning_example.py
```

`api_learning_example.py` 是你自行保存教学代码时可用的文件名，**不是本次已经创建的项目文件**。示例依赖现有 Demo 模块及其依赖；遇到导入错误，先确认当前目录和所使用的 Python 环境，不要把导入失败理解成 API 认证失败。

当前项目有本地 `.venv`，本次离线校验使用的就是它。如果终端中的 `python` 指向了别的环境，可以明确使用：

```powershell
.\.venv\Scripts\python.exe .\api_learning_example.py
```

学习结束后，这个临时教学文件可以自行删除，不需要把它作为正式功能代码提交。

### 10.3 为什么模拟函数也能被使用

创建客户端时：

```python
client = WrsClient(
    "https://windchill13.seagate.com/Windchill/",
    fake_request,
)
```

这次把 `fake_request` 交给了客户端，而不是 `browser.request`。

因此：

```text
真实 Demo：self.request(...) -> 浏览器桥 -> Windchill

教学示例：self.request(...) -> fake_request(...) -> 内存中的教学数据
```

`fake_request()` 会检查实际请求的地址、编号筛选、字段和总数参数是否符合示例要求；收到其他请求就报错，不假装所有请求都成功。

`deepcopy()` 返回一份数据副本，避免调用者修改教学数据后影响下一次模拟请求。

### 10.4 预期输出

长 URL 会显示两次：一次由 `documents()` 发起，一次由 `resolve()` 内部再次调用 `documents()` 发起。去掉长 URL 行后，输出主要是：

```text
binary: False
records: 2
ST1126-2 AC.4 Released (Prod Rel)
ST1126-2 AD.9 Released (Inactive)
binary: False
selected: ST1126-2 AD.9
```

看到这些结果，只能证明本地模拟数据流能走通，**不是证明在线 API 或 OAuth 已成功**。

**本次已执行这段离线示例并核对结果：**真实 `WrsClient` 返回了两条教学记录，并准确选中了 AD.9；文中摘录的查询、JSON、分页和桥接请求方法也与当前源代码一致。校验没有发出网络请求。

## 十一、一个直接请求公司 API 的浏览器教学例子

上一个例子不联网。下面展示“真正发出 GET 请求”的写法，帮助你把 `fetch()` 和前面 Python 代码联系起来。

**运行条件：**你已获准在该环境读取样本文档，并在同一个浏览器标签页登录了 Windchill。只在公司政策允许使用开发者工具时执行；不需要导出 cookie、输入 Secret 或关闭安全限制。

这是独立教学脚本，不接入本地桥、不需要模型，也不改变 OAuth 配置。它读取的是文档元数据，不下载 Word、不修改 Windchill。**本次没有替你执行在线请求，在线结果待实际验证。**

在已登录的 Windchill 页面按 F12，打开 Console，整段执行：

```javascript
(async () => {
  const allowedOrigins = [
    "https://windchill13.seagate.com",
    "https://windchilldev.seagate.com"
  ];
  if (!allowedOrigins.includes(location.origin) ||
      !location.pathname.startsWith("/Windchill/")) {
    throw new Error("Run this example only on the authorized, signed-in Windchill page.");
  }

  const url = new URL(
    "/Windchill/servlet/odata/v5/DocMgmt/Documents",
    location.origin
  );
  url.searchParams.set("$filter", "Number eq 'ST1126-2'");
  url.searchParams.set("$select", "ID,VersionID,Number,Revision,Version,State");
  url.searchParams.set("$count", "true");
  url.searchParams.set("$format", "json");

  const response = await fetch(url.href, {
    method: "GET",
    headers: {Accept: "application/json"},
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    signal: AbortSignal.timeout(45000)
  });
  if (!response.ok) {
    throw new Error("Windchill API HTTP " + response.status);
  }
  const contentType = response.headers.get("content-type") || "";
  if (!/json/i.test(contentType)) {
    throw new Error("Expected API JSON; received a different content type.");
  }
  const body = await response.json();
  if (body === null || typeof body !== "object" || !Array.isArray(body.value)) {
    throw new Error("Invalid OData document collection.");
  }
  for (const row of body.value) {
    if (row === null || typeof row !== "object" ||
        row.Number !== "ST1126-2" || typeof row.ID !== "string" ||
        typeof row.VersionID !== "string" || typeof row.Revision !== "string" ||
        typeof row.Version !== "string" ||
        !row.State || typeof row.State.Display !== "string") {
      throw new Error("A returned document is missing the expected identity or metadata.");
    }
  }
  if ("@odata.count" in body &&
      (!Number.isSafeInteger(body["@odata.count"]) || body["@odata.count"] < 0)) {
    throw new Error("Invalid OData total count.");
  }
  const nextLink = body["@odata.nextLink"];
  if (nextLink != null && typeof nextLink !== "string") {
    throw new Error("Invalid OData pagination link.");
  }
  if (nextLink) {
    throw new Error("More pages are available; this one-page example does not return a complete result.");
  }
  if ("@odata.count" in body && body.value.length !== body["@odata.count"]) {
    throw new Error("The returned record count is incomplete.");
  }

  console.table(body.value.map(row => ({
    number: row.Number,
    revision: row.Revision,
    version: row.Version,
    state: row.State.Display,
    id: row.ID,
    versionId: row.VersionID
  })));
  console.info("Records returned:", body.value.length);
})().catch(error => {
  console.error("Windchill metadata example failed:", error.message);
});
```

### 11.1 按执行顺序理解这段代码

1. **检查当前页面来源。**示例只针对记录过的两个环境；允许列表不是公司授权的替代品。
2. **`new URL(...)` 生成地址。**使用当前页面服务器，不跨环境搬运对象 ID。
3. **`url.searchParams.set(...)` 写入参数。**浏览器会自动完成 URL 编码，不需要手写 `%20`。
4. **`fetch()` 发出 GET。**凭证使用当前同源页面会话，没有手工填写 OAuth token。
5. **检查 HTTP 和 Content-Type。**即使服务器返回 HTTP 200，内容也可能是 HTML，不能只凭状态码判定 API 成功。
6. **`response.json()` 解析数据。**检查是否真的拿到了列表及所需字段。
7. **检查分页和总数。**这个教学例子只读一页，遇到下一页明确报错；不像项目的 `collection()` 那样继续翻页。
8. **`console.table(...)` 展示记录。**每一行是一条文档版本记录，不是一份下游文件。

这里使用 **DocMgmt v5**，与当前 Demo 的 `WrsClient` 以及上周记录的查询版本一致。这不意味着所有 Windchill 环境都支持相同版本、字段或认证方式。

### 11.2 成功以后应该看到什么

应该看到一张包含编号、大版本、精确版本、状态、ID 和 VersionID 的表格。

上周记录中，两环境按编号查询各返回过 19 条版本记录，但**本次运行应该以实际响应为准，不要硬编码为 19 条，也不要假设未来仍然一样**。

- `windchill13` 当时记录的是 AC.4、AD.9 等。
- `windchilldev` 当时记录的是 AC.3、AD.8 等。
- 返回记录表示当前用户可见数据，不自动等于“全系统全部记录”或“全部最新已发布版本”。

### 11.3 报错时怎么理解

| 报错或现象 | 应该怎样理解 |
|---|---|
| 当前页面不是允许的 Windchill 来源 | 页面或环境不对，不要删除来源检查来强行执行 |
| HTTP 401 / 403 | 需要登录或没有访问权限；不要尝试绕过 |
| 网络失败或认证重定向 | 可能是会话、网络或服务问题；不能只凭这一错误确定根因 |
| 返回 HTML 而不是 JSON | 很可能拿到页面而不是 API 数据，需要核对认证和地址 |
| 缺失字段或字段结构不同 | 本例预期与实际响应不一致，应查看脱敏结构并确认接口，不补造字段 |
| 有下一页或条数不符 | 不能把一页数据说成完整结果，需要实现受控分页 |

不要分享完整认证跳转、cookie、token 或 Secret；排查时只提供必要的脱敏错误信息。

## 十二、上周获得 Document Tree 关系的 API，到底怎么请求

第 12.1–12.4 节保留[会议纪要第 8 节](./api_meeting/MEETING-NOTES.zh-CN.md#8-2026-11-06-后续只读实测反向结构入口)的历史样本，不把旧环境 ID 视为新环境 ID。第 12.5 节说明已经接入 Demo 的实现。

### 12.1 先查文档，再拿它的对象标识

文档编号 `ST1126-2` 是人容易理解的编号；结构请求通常需要更具体的对象标识。

上周 `windchill13` 的 AD.9 样本：

```text
Number:    ST1126-2
Version:   AD.9
ID:        OR:wt.doc.WTDocument:1192633403
VersionID: VR:wt.doc.WTDocument:1192633402
```

其中：

- `ID` 和 `VersionID` 不是同一个值。
- `OR` 是对象引用，`VR` 是版本引用；不同接口接受哪一种需要分别确认。
- 本次结构样本使用响应里的 `VersionID`，不能通过猜测数字或修改前缀来生成它。
- 当前 Demo 的 `documents()` 已在 `$select` 里选择 `VersionID`，与第十一节的教学查询一致。

下面地址中的 VR 是 **windchill13 样本**，不要直接拿去请求 `windchilldev`。开发环境当时 AD.8 的 VersionID 为 `VR:wt.doc.WTDocument:797785684`，仍需在使用时重新核对。

### 12.2 `ancestors`：从目标文档出发取得反向结构对象

上周的请求是：

```http
GET https://windchill13.seagate.com/Windchill/servlet/rest/structure/objects/VR:wt.doc.WTDocument:1192633402/ancestors?$select=Number,Name,Version
```

| 请求部分 | 含义 |
|---|---|
| `/servlet/rest/structure/objects/` | Structure REST 对象入口，不是 DocMgmt OData 路径 |
| `VR:wt.doc.WTDocument:1192633402` | 本次选中的 AD.9 版本引用 |
| `/ancestors` | 查询该接口定义的反向结构方向 |
| `$select=Number,Name,Version` | 请求这些字段；不保证服务器实际返回所有字段 |

实际返回的是 **XML**。虽然选择了 `Version`，响应没有提供可直接核对的版本属性。因此不能看到 XML 对象就说“版本也验证完了”。

而且响应根元素名仍为 `descendantList`，不能因为这个标签名称就把请求方向解释成 `descendants`。

### 12.3 再通过对象 ID 查询精确版本

上周不是先把已知七个文档编号送进去查询，而是：

```text
ST1126-2 的 VR
    |
    v
ancestors 请求
    |
    v
XML 返回七个关联对象的精确 ID
    |
    v
把这七个 ID 组成 WRS 的筛选条件
    |
    v
WRS JSON 返回对应编号、版本、状态
    |
    v
与以前记录的 Document Tree 七项逐一核对
```

为了看懂第二次查询，下面只用返回的一个 ID 展示**查询形状**，不冒充上周完整七项批量请求：

```http
GET https://windchill13.seagate.com/Windchill/servlet/odata/v5/DocMgmt/Documents?$filter=ID%20eq%20%27OR%3Awt.doc.WTDocument%3A1192624196%27&$select=ID,VersionID,Number,Version,State&$count=true&$format=json
```

把编码后的 `$filter` 还原，条件是：

```text
ID eq 'OR:wt.doc.WTDocument:1192624196'
```

查询多个返回 ID 时，用 `or` 连接多个 `ID eq '...'` 条件，并进行 URL 编码。输入应该来自结构响应，不应该用文件名或猜测出来的对象 ID 替代。

上周七项核对记录为：

| 编号 | 版本 | 当时记录的状态 |
|---|---|---|
| 10404100 | V.4 | Released (Prod Rel) |
| CC0302 | AE.4 | Released (Prod Rel) |
| D0000153955 | AH.3 | Released (Prod Rel) |
| FMITW015 | D.6 | Released (Prod Rel) |
| RPSGL001 | AC.3 | In Work (Prod Rel) |
| QPR00029 | M.9 | Released (Inactive) |
| RQIDC001 | AV.4 | Released (Prod Rel) |

这说明**指定样本已经能从目标文档出发，通过 API 得到与之前树清单相符的七个对象及版本**。不是全库扫描，也不是所有文档、深度、分页和版本配置都已经验证。

### 12.4 `descendants` 和 `DocUsageLinks/DocUses` 返回了什么

同一 AD.9 样本，DocMgmt v5 请求：

```http
GET https://windchill13.seagate.com/Windchill/servlet/odata/v5/DocMgmt/Documents('VR:wt.doc.WTDocument:1192633402')/DocUsageLinks?$count=true&$expand=DocUses($select=ID,VersionID,Number,Name,Version,State)&$format=json
```

- `DocUsageLinks`：查询文档使用关系。
- `$expand=DocUses(...)`：展开关系指向的文档，顺便读取其指定字段。
- 该样本实际返回一条关系，目标为 ST1126 U.7，不是上面七项。

Structure `descendants` 的历史请求返回 XML，也包含同一个 ST1126 U.7 对象。会议中的原始参数写法比较特殊，未独立验证每个查询参数如何被服务器解释，因此本文不把它改写成“已验证的标准通用查询模板”。

**两个结构方向都取得过数据，但 API 的方向名称不直接等于本项目业务里的上游/下游。**在这个样本里，业务称为“下游”的实施文档由 `ancestors` 返回，不能据此全局反转所有关系的含义。

### 12.5 当前 Demo 怎样通过 API 读取关系

现在已经删除页面树的点击和 `TREE_READ` 脚本。关系查询由 [wrs.py](./demo/wrs.py) 的 `WrsClient.tree()` 处理，关键原代码片段是：

```python
api_direction = RELATION_ENDPOINTS[direction]
url = f"{self.base}/servlet/rest/structure/objects/{version_id}/{api_direction}?$select=Number,Name,Version"
response = self.request(url, False)
```

`direction` 为 `downstream` 或 `upstream`；当前产品里的下游指 where-used / `ancestors`，上游指 used documents / `descendants`。这是明确的结构方向，不是对所有业务影响方向作结论。

结构响应不是 JSON。浏览器使用 `Accept: application/xml` 读取后，把 XML 文本交给 Python：

```text
浏览器取 XML 文本
    ↓
Python 的 structure_nodes() 解析 XML
    ↓
检查根对象、直接路径、关系 ID、权限缺口
    ↓
documents_by_ids() 用返回的精确 ID 查 WRS JSON
    ↓
返回编号、精确版本、状态和结构来源
```

完整实现还有错误检查、200 条关系上限、分批元数据查询和分页检查。每次只读当前根的一层，不会把任意深度的节点混算成直接子项。

追问下一层时，程序改变根文档，再做同样的请求：

```text
ST1126-2 -> 返回 QPR00029 等七个节点

追问 QPR00029 的子文件 -> 用 QPR00029 的 VersionID 再请求 ancestors
```

任何可见文档都可作根，下载不限制为九个样本；没有主文件时下载明确失败，但元数据和关系仍然可以查询。默认服务器为 `windchilldev`，来源不同的旧会话和缓存不会静默复用。

## 十三、最后用几句话回顾

1. **`documents()`**：把“查 ST1126-2”变成 API 查询地址。
2. **`json()`**：调用请求函数，取出真正的 JSON，错误时停止。
3. **`collection()`**：从 JSON 里取列表，处理分页和数量检查。
4. **`BrowserBridge.request()`**：把 Python 请求交给已连接的浏览器。
5. **浏览器 `fetch()`**：使用已有会话发送 GET，取回服务器数据。
6. **`resolve()`**：从记录中找到指定精确版本，不随意替换版本。
7. **已接入的树 API**：先读结构 XML，再通过返回的精确 ID 查版本；支持任意可见根文档、切换方向和逐层追问。

阅读时先把“请求地址”“服务器 JSON”“桥接结果包装”“Python 列表”这四种东西区分开。它们不是四份不同的业务数据，而是同一次取数在不同阶段的形态。

## 附：想回到源文件时怎么找

| 要看什么 | 文件 | 在 VS Code 中搜索 |
|---|---|---|
| API 地址初始化 | [wrs.py](./demo/wrs.py) | `class WrsClient` |
| 按编号查询 | [wrs.py](./demo/wrs.py) | `def documents` |
| JSON 和分页处理 | [wrs.py](./demo/wrs.py) | `def json`、`def collection` |
| 精确版本和下载 | [wrs.py](./demo/wrs.py) | `def resolve`、`def download` |
| 把浏览器函数交给客户端 | [wrs_chat.py](./demo/wrs_chat.py) | `def _connect` |
| Python 请求交接 | [wrs_bridge.py](./demo/wrs_bridge.py) | `def request`、`def call` |
| 浏览器执行任务 | [wrs_bridge.js](./demo/wrs_bridge.js) | `async function execute` |
| 真正的浏览器请求代码 | [wrs.py](./demo/wrs.py) | `FETCH =` |
| 当前 API 树读取 | [wrs.py](./demo/wrs.py) | `def tree`、`def structure_nodes` |
| 上周结构 API 验证记录 | [会议纪要](./api_meeting/MEETING-NOTES.zh-CN.md) | `8.3 反向` |

按 **Ctrl+P** 打开文件，按 **Ctrl+F** 搜索上面的名称。看本文时不需要先熟悉所有源文件。
