# xiaozhi-memory

把小智（xiaozhi.me）当作语音入口，把 GitHub 仓库的 `memories/` 目录当作外部记忆库。
V0.3 在原有语音记忆服务中加入媒体检索，并提供征辰 1.54 寸板的图片与音乐固件候选。AIHOT 新闻通过现有 MCP 桥查询。

- 所有者：Q-1844
- 仓库类型：**公开测试仓库**，只保存非隐私测试内容
- 桥接：复用小智官方 `mcp_pipe.py`（来自 `78/mcp-calculator`，固定 commit `c537f71d61fd73b47d6c8955b5df6d3721acf4e4`）
- MCP Server：本地 `memory_server.py`（Python FastMCP，stdio 传输）
- 存储：GitHub Contents API，写入 `memories/memory_XXX.md`

## 提供的 MCP 工具

| 工具 | 参数 | 作用 |
|---|---|---|
| `save_memory` | `title`, `content` | 在 `memories/` 下新建 `memory_XXX.md`，写入北京时间、标题、正文；**GitHub 确认提交成功后**才返回成功，并返回记录编号与路径 |
| `list_memories` | 无 | 返回记录编号、标题、创建时间（倒序，默认最多 20 条） |
| `read_memory` | `memory_id` | 读取指定编号的 Markdown 实际内容 |
| `find_media` | `query`, `kind`，均可省略 | 按别名、标题或 ID 查找媒体，返回设备参数及预览地址 |
| `find_ai_news` | `query`, `limit`, `window`, `kind`，均可省略 | 查最近 24 小时精选、最近 7 天的关键词新闻或全站热榜 |
| `read_ai_news` | `result_set_id`, `position` | 读取原列表指定编号的摘要、时间、来源和链接 |

设备端工具、格式、更新方式和构建见 [V0.3 媒体说明](docs/media-v0.3.md)。

## AIHOT 新闻

桥接在线时，直接对小智说「查一下最近的 AI 新闻」「讲讲刚才第 3 条」或「查一下 Claude 最近一周的消息」。指定热榜时按 AIHOT 的榜单顺序返回。精选不足指定条数时按实际条数回答，关键词默认查最近 7 天。

同一次查询的编号在当前桥接进程内保留 45 分钟。详情包含 AIHOT 摘要、可用的推荐理由和阅读链接，热点可查看事件摘要。查询使用 AIHOT 官方只读 API，无需额外密钥。新闻结果不写入仓库。 [AIHOT 接入说明](https://aihot.news/agent)

## 安全边界

- 只能读写 `memories/` 目录，文件名由服务端生成（`memory_XXX.md`），不接受任意路径
- 不提供删除、不修改工作流、不执行任意命令
- 内容命中凭据特征（PAT / token / 私钥 / JWT / 接入点 / password 等）时**拒绝写入**
- 公开仓库：不要保存个人信息、账号密码、API Key、MCP Token、未公开科研数据

## 本地运行（开发调试）

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

$env:GITHUB_TOKEN = "<仅本机环境变量，勿写入文件>"
$env:GITHUB_REPOSITORY = "Q-1844/xiaozhi-memory"
$env:MCP_ENDPOINT = "<小智控制台 MCP 接入点，仅本机环境变量>"

python mcp_pipe.py memory_server.py
```

运行后到小智控制台 → 智能体 → 配置 → 扩展能力 → MCP 接入点，点「刷新」查看工具是否注册。

## Actions 限时测试

1. 在仓库 Settings → Secrets and variables → Actions 添加 Secret：
   - `XIAOZHI_MCP_ENDPOINT` = 控制台里的完整接入点地址（**不要**写进代码或提交记录）
2. Actions → `Xiaozhi MCP Bridge (limited test)` → Run workflow
3. `minutes=60` 为设备兼容参数。桥默认连续 120 分钟无工具调用退出，最长运行 350 分钟，可以在运行页取消。
4. `GITHUB_TOKEN` 由 GitHub 自动提供，工作流已声明 `permissions: contents: write`

工作流不会定时启动，也不会循环续期。

## 测试

```powershell
python -m unittest discover -s tests -v
```

单元测试使用模拟数据，无需联网或凭据。GitHub CI 另行验证公开媒体下载以及 AIHOT 的实际查询和按序号读取详情。

## 目录结构

```
.github/workflows/mcp.yml   Actions 限时桥接测试
memories/                   记忆 Markdown 文件
mcp_pipe.py                 小智官方桥（固定版本）
memory_server.py            记忆 MCP Server（FastMCP, stdio）
requirements.txt            依赖
media/                     媒体目录及资源
tools/                     外部 MCP 工具实现
firmware/                  ESP32-S3 固件覆盖补丁与构建脚本
tests/                     离线单元测试与 MCP 协议测试
```
