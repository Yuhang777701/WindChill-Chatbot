# WindChill Chatbot

Windchill 文档聊天 PoC：通过受控只读工具查询 WRS、读取文档证据，并由公司 GenAI 网关组织自然语言回答。

## 项目说明

- [中文架构与实现说明](./demo/ARCHITECTURE.zh-CN.md)
- [英文使用与配置说明](./demo/README.md)
- [场景及输入文件清单](./demo/scenario.json)
- [Windchill WRS API 接入参考](./WINDCHILL-WRS-API.md)
- [Windchill WRS 后端认证问题（供管理员确认）](./WINDCHILL-WRS-SERVER-AUTH-QUESTIONS.zh-CN.md)

现有本地文件模式保留确定性父文档 diff 和词法/语义混合检索。WRS 聊天采用模型路由：可直接聊天，或请求受限的元数据、Document Tree、指定文档正文、版本比较和影响分析操作；Python 校验并执行，答案再经来源校验。模型不能构造任意 API 请求。运行数据保存在本地忽略目录；当前没有数据库。

API 聊天 PoC 复用原界面，支持自然提问、普通对话和连续追问。使用 `python .\demo\app.py --wrs-chat --port 8767`。模型选择受限操作，程序负责计数、版本选择、树范围和来源；问题按需读取元数据、树或正文。版本比较仍只取最新两个不同字母大版本；下游读取 Windchill **Document Tree / Latest** 的直接子节点，不冒充递归全库查询。

当前 demo 需要先向**已登录的 Windchill 页面**附加临时连接器（本次由开发助手完成），随后只需聊天；不会新开 Edge 或复制浏览器凭证。关闭/刷新该页面或重启服务后需要重新连接，尚非独立部署的浏览器集成。分析调用公司模型网关，网关不可用时明确报错，不生成替代答案。操作和验证边界见[WRS 聊天说明](./demo/README.md#wrs-chat-connected-browser-poc)。

界面以对话为中心：无需预选 Task 或 Document，模型结合近期对话理解问题并提出工具计划，后端对文档范围和参数做白名单验证；只有真正歧义时才追问。普通聊天不访问 Windchill；工具回答经同一模型组织后返回。文档问题提供来源引用，版本差异继续显示旧/新对照。

版本比较使用独立回答结构：主要正文变化按主题展示旧/新对照，程序根据变化编号绑定两侧来源；审批、编辑及未分类差异仍完整保留，默认分层展示，不再把全部原始差异平铺成主结论。

## 仓库范围与凭证安全

仓库只保存代码、文档、场景配置和不含真实 key 的配置模板。

以下内容不提交：

- 真实模型 token、`.env` 和 SSH 私钥；
- 原始 Word、项目参考附件和截图；
- 含提取原文的生成快照；
- 对话 JSON、人工复核导出及其他运行数据；
- 本机专用的编辑器设置。

即使仓库为 private，也不要提交真实凭证或未获授权的业务数据。

## 克隆后的本地准备

原始业务文件需要通过已授权渠道单独获取。把文件放在仓库根目录下的 `parent_document` 和 `child_document` 文件夹；准确文件名见[场景配置](./demo/scenario.json)。这些目录被 Git 忽略。

从仓库根目录执行：

```powershell
python -m pip install -r .\demo\requirements.txt --index-url https://pypi.tuna.tsinghua.edu.cn/simple

# 仅在本地配置不存在时复制，避免覆盖已有 token。
if (-not (Test-Path .\demo\.env)) {
    Copy-Item .\demo\.env.example .\demo\.env
}

# 自行在本机配置模型 token 后启动。
python .\demo\app.py
```

打开 <http://127.0.0.1:8765/>。原始文件不齐时不能生成完整案例；没有模型 key 时仍可在输入文件齐全的前提下查看本地原文。确定性差异仍在本地计算，但聊天内的差异展示需要成功完成模型问答。

生成的原文快照和运行数据会留在本地，不会因启动应用而自动加入 Git。随附的 VS Code 任务使用开发机器的 Python 路径，在另一台电脑上运行时需要按本机环境调整。

## 本地验证

准备好全部场景文件后：

```powershell
python .\demo\app.py --build-only
python -m unittest discover -s .\demo -p 'test*.py' -v
```

单元测试使用合成凭证和模拟模型传输，不会使用真实 token 发起模型请求。真实模型连通性测试需要另行显式运行，并遵守当前公司使用规定。
