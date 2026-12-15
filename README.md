# 依格云公司知识库

基于原 `ai-knowledge` 的完整工作台独立开发。网页包含 WeKnora 对话、资料库和 Wiki，以及原有的 3D 知识图谱、持续学习、原文查证和人工复核。公司实例默认使用空资料库，上传的资料、原文版本、学习进度和会话保存在本项目的 `state/workbench/`。

## 打开工作台

双击 `start-workbench.cmd`，打开 [公司知识库](http://127.0.0.1:18965)。首次启动生成本地管理员账号，登录信息见 `state/workbench/local-login.txt`。双击 `打开知识大脑.cmd` 可打开同一个平台的 [3D 知识图谱](http://127.0.0.1:18965/platform/project/network)。关闭服务用 `stop-workbench.cmd`。

浏览器通过 `18965` 使用全部页面。`18966` 提供本机解析、模型网关和持续学习接口。两个服务均监听回环地址。

## 导入和学习

打开「持续学习」，点击「追加资料」，选择 PDF、Excel、图片、Markdown 或 TXT，也可以直接粘贴聊天文字。点击「仅扫描与同步」，随后可在「来源与版本」「3D 知识网络」「原文查证」核对资料。图片识别使用本机 OCR，内容待校对。

配置公司模型后，可生成归纳回答和待复核卡片，并可在服务运行期间按设定时间自动学习。将 `model.example.json` 复制到 `runtime/model.local.json`，填入公司选定的 OpenAI Responses 兼容地址及模型 ID，在启动终端设置 `YIGE_COMPANY_KNOWLEDGE_MODEL_KEY`。运行以下命令加载模型配置。后台进程从启动终端继承环境变量。

```powershell
.\.venv\Scripts\python.exe -B workbench.py stop
.\.venv\Scripts\python.exe -B workbench.py start
.\.venv\Scripts\python.exe -B workbench.py configure
```

模型提炼及归纳回答会把相关证据片段发送到配置的地址。原文查证在本地模型配置为空时提供关键词命中的原文和出处。

`sources.json` 可登记确需学习的代码来源。初始登记为空。公司资料可通过网页按需导入，原 4.0 知识成果可后续按范围迁移。

## 从源码构建

Windows x64 开发机需要 `uv`、Python 3.12、Node.js 22+ 和 Go 1.26。初次构建需要下载依赖。在项目根目录执行以下命令。

```powershell
.\setup-workbench.ps1
.\start-workbench.cmd
```

脚本使用固定版本的 WeKnora、Zig、DuckDB，应用本仓库的后端补丁及 Vue 前端，再构建本地服务。构建产物和日志位于 `state/workbench/`。重建原生服务前先用 `stop-workbench.cmd` 停止公司实例。

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -B workbench.py status
```

企业员工与部门权限将在公司版后续实现。当前公司实例使用本地管理员登录。
