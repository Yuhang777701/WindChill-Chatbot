# WindChill Chatbot

Windchill 文档变更影响分析 Demo：比较父文档 AC / AD，检索已确认下游文档中的相关条款，通过公司 GenAI 网关生成带原文引用的英文分析，供业务人员复核。

## 项目说明

- [中文架构与实现说明](./demo/ARCHITECTURE.zh-CN.md)
- [英文使用与配置说明](./demo/README.md)
- [场景及输入文件清单](./demo/scenario.json)
- [Windchill WRS API 接入参考](./WINDCHILL-WRS-API.md)

当前实现保留确定性父文档 diff，并使用词法 + 语义混合检索：文档问答独立于变更影响分析；影响分析按父文档变化分别检索下游证据，再由模型解释并给出可追溯引用。向量缓存在本地 `demo/state/embeddings`，不提交到 Git。

界面以对话为中心：无需选择 Task 或 Document，模型根据问题及近期对话识别任务和版本范围，后端验证后检索；仅在确实不明确时追问。版本差异直接展示在聊天中，侧栏保留 Chat、Sources 和会话历史，不再显示 Review coverage。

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
