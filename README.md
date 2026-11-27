# CampusMate

AI 大学生智能生活管家 —— 第一版项目骨架。

## 项目定位

把分散的课表、作业 DDL、日程收进一个入口，由单 Agent 自主选择工具完成任务：
既能查课表、查任务、算空闲时间，也能在用户确认后创建或修改任务。

设计依据见 [`docs/PROJECT_PLAN.md`](docs/PROJECT_PLAN.md)。

## 当前状态

已完成三个模块：

- **网页首页**：基于 Streamlit 的全中文界面，左侧 5 项导航，展示今日日期、今日课程、待办事项、本周学习时间。
- **任务中心**：任务的添加、查看、修改（内容/截止时间/优先级）、标记完成、删除（二次确认）。所有改动真实写入 SQLite，刷新页面不丢失。
- **AI 助手**：自然语言聊天，对话历史持久化到 SQLite；支持工具调用把需求提取成结构化任务草稿。**提取结果只展示、不自动写数据库**，需到任务中心手动录入。

- **Agent 核心**：单 Agent 六步循环（理解→选工具→规划→调用→再规划→输出），6 个注册工具，写操作确认机制，防虚构校验。命令行演示：`python agent_demo.py`。
- **学习复盘**：今日完成数、本周完成率、每日学习时长、未完成提醒、近 7 天趋势图、AI 周复盘总结。**所有数字来自 SQLite 真实数据，学习时长由用户手动录入，不自动伪造；AI 总结只读、不修改历史记录。**

其余 1 个导航项为占位页（日程管理），明确标注「该模块尚未开发」。Agent 目前通过 CLI 使用，尚未接入网页聊天页。

## 目录结构

```
CampusMate/
├── streamlit_app.py    # 网页入口（Streamlit）
├── app.py              # 命令行入口（数据库初始化、状态查看）
├── requirements.txt    # 依赖声明
├── .env.example        # 配置示例（无真实密钥）
├── .streamlit/
│   └── config.toml     # 浅色主题配置
├── database/           # 数据层：SQLite 建表、迁移、参数化 CRUD、输入验证
│   ├── schema.sql      # 建表语句（tasks / courses / chat_messages / study_sessions）
│   └── db.py           # 连接、init_db、增删改查、验证
├── services/           # 服务层：确定性统计与 AI 复盘组装（只读）
│   ├── report.py       # 今日完成/本周完成率/学习时长/趋势（基于真实数据）
│   └── ai_review.py    # AI 每周复盘（不传工具、不写任何表）
├── agent/              # AI 核心
│   ├── llm.py          # LLM 双模式（Mock / OpenAI 兼容 API）
│   ├── extract.py      # 自然语言 → 任务草稿（网页聊天页用）
│   ├── tools.py        # 6 个工具 + 白名单注册表 + service 层
│   └── agent.py        # 单 Agent 六步循环 + 确认 + 防虚构
├── pages/              # 界面层：Streamlit 页面模块
│   ├── ui.py           # 共享 UI（CSS、中文常量、卡片）
│   ├── home.py         # 首页
│   ├── tasks_center.py # 任务中心（增删改查）
│   ├── chat.py         # AI 助手聊天页
│   ├── report.py       # 学习复盘页（真实统计 + 趋势图 + AI 周总结）
│   ├── placeholder.py  # 未开发模块占位页
│   └── __init__.py
├── agent_demo.py       # Agent 命令行演示入口
├── test_tasks.py       # 任务管理自动化测试（14 个用例）
├── test_chat.py        # AI 对话自动化测试（14 个用例）
├── test_agent.py       # Agent 端到端测试（18 个用例）
├── test_report.py      # 学习复盘自动化测试（15 个用例）
└── docs/
    └── PROJECT_PLAN.md # 设计文档
```

## 任务表结构（tasks）

| 字段 | 类型 | 说明 |
|---|---|---|
| task_id | INTEGER PK | 任务 ID，自增 |
| title | TEXT NOT NULL | 任务标题（必填，≤100 字） |
| description | TEXT | 任务描述，可空 |
| deadline | TEXT | 截止时间，ISO8601 `YYYY-MM-DDTHH:MM:SS`，可空 |
| priority | TEXT | 优先级 low / medium / high，默认 medium |
| status | TEXT | 状态 todo / done，默认 todo |
| created_at | TEXT | 创建时间，自动写入本地时间 |
| completed_at | TEXT | 完成时间，标记完成时自动写入；重新打开则清空 |

**学习记录表（study_sessions）**：`id`、`minutes`（正整数分钟）、`studied_at`（YYYY-MM-DD）、`subject`、`note`、`created_at`。学习时长由用户在「学习复盘」页手动录入，系统不自动生成或编造。

旧版本数据库首次启动时会自动补上 `description`、`completed_at` 列，已有数据不会丢失。

## 学习复盘统计口径

- **今日完成任务**：`completed_at` 落在今天的任务数（标记完成时自动记录时间）。
- **本周完成率**：本周（周一 00:00 起）创建的任务中已完成的比例；本周无新建任务时显示"—"，不显示 0%。
- **每日学习时长**：`study_sessions` 按 `studied_at` 汇总的分钟数，近 7 天逐日展示；没有记录的天显示 0 并有空状态提示。
- **未完成提醒**：`status='todo'` 的任务，区分已逾期 / 今天到期 / 即将到来。
- **趋势图**：近 7 天每日学习分钟数与每日完成任务数，直接来自上述两张表。
- **AI 周复盘**：把上面这份真实统计快照交给模型总结（不传任何工具、不写任何表），Mock 模式下也会用真实快照拼文本；失败如实显示错误。

没有学习时长数据时，复盘页显示「暂无学习记录」并引导手动录入，绝不会编造学习时间。

## 启动网页

```bash
cd "D:/My Project/CampusMate"

# 首次运行：创建虚拟环境并安装依赖
py -3.14 -m venv .venv
source .venv/Scripts/activate
python -m pip install -r requirements.txt

# 启动网页
python -m streamlit run streamlit_app.py
```

浏览器打开 **http://localhost:8501**，按 `Ctrl+C` 停止服务。

Windows PowerShell 用户把激活命令换成：`.venv\Scripts\Activate.ps1`。

## 命令行工具（与网页互不干扰）

```bash
python app.py              # 查看项目状态
python app.py --init-db    # 初始化数据库（生成 campusmate.db）
```

## Agent 命令行演示

```bash
python agent_demo.py                       # 交互式
python agent_demo.py "帮我看看今天有什么安排"
```

注册的 6 个工具：

| 工具 | 作用 | 类型 |
|---|---|---|
| `get_tasks` | 查询任务（可按状态过滤） | 只读 |
| `add_task` | 创建任务 | 写（需确认） |
| `update_task` | 修改任务字段 | 写（需确认） |
| `get_calendar` | 查询课程表与日程 | 只读 |
| `get_free_time` | 计算指定日期在可用时段内的空闲时间（支持 `start`/`end`，如 `19:00`） | 只读 |
| `create_study_plan` | 基于真实空闲时段生成学习计划，阶段落在具体空档（支持 `start`/`end`） | 只读 |

**可用时段**：`get_free_time` / `create_study_plan` 都可传 `start`、`end`（`HH:MM`）。例如说"每天晚上 7 点之后有空"，模型会传 `start=19:00`，系统只在 19:00–24:00 内扣除真实课程、生成落在具体空档的计划（不再按全天 24 小时算）。不传则按全天。给模型的工具描述会自动附带"今天及未来 7 天各星期对应的绝对日期"，帮助它把"周五/周六"换算对。

安全机制：

- 工具通过白名单字典静态绑定，模型输出任何其它名字（如 `eval`、`delete_all_tasks`）都会被拒绝；全链路无 `eval/exec`。
- 查询自动执行；创建和修改前展示操作内容，回复「确认」才真正执行，其它输入一律视为取消。
- 第一版**不提供删除工具**，删除功能不存在自然无需确认。
- 工具失败如实反馈；最终回答经 fact_sheet 校验，不会虚构任务 ID 或声称未发生的成功。

## 配置 AI 助手（API Key）

**默认 Mock 模式**：不配置任何 Key 也能用，回复是本地模拟的，用于离线测试和演示。

要接真实大模型（需支持中文和工具调用）：

### 方式 A：环境变量文件 `.env`（本地开发推荐）

1. 复制 `.env.example` 为 `.env`：
   ```bash
   cp .env.example .env
   ```
2. 编辑 `.env`，填入三项：
   ```ini
   CAMPUSMATE_LLM=real
   CAMPUSMATE_API_KEY=你的真实密钥
   CAMPUSMATE_BASE_URL=https://api.openai.com/v1
   CAMPUSMATE_MODEL=gpt-4o-mini
   ```
3. 重启 Streamlit（改配置后必须重启）。

### 方式 B：Streamlit secrets（部署推荐）

在项目下新建 `.streamlit/secrets.toml`：

```toml
CAMPUSMATE_LLM = "real"
CAMPUSMATE_API_KEY = "你的真实密钥"
CAMPUSMATE_BASE_URL = "https://api.openai.com/v1"
CAMPUSMATE_MODEL = "gpt-4o-mini"
```

同样重启服务生效。secrets 优先级高于 `.env`。

### 支持的服务商

任何 OpenAI 兼容且支持工具调用（function calling）的接口都可以，例如：

| 服务商 | BASE_URL | MODEL |
|---|---|---|
| OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-plus` |
| 通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |

### 安全约定

- API Key **只**从环境变量、`.env`、Streamlit secrets 读取，**绝不写死在源代码**。
- `.env` 和 `.streamlit/secrets.toml` 都已在 `.gitignore` 中忽略，不会提交。
- 页面不会显示密钥内容；调用失败时只返回错误类别与中文提示。
- AI 提取的任务信息只是草稿展示，**不会自动写入数据库**，需手动到任务中心录入。

## 设计原则

- 确定性逻辑（时间计算、参数校验、落库、确认判定）由 Python 完成，模型只负责理解需求、选工具、抽参数、组织语言。
- 工具白名单机制：模型只能调用预先注册的工具，不执行任何生成的代码。
- 写操作（创建/修改）必须先向用户展示内容并确认；查询可直接执行。
- 数据保存在本地 SQLite 单文件，支持导出与备份。

## 数据迁移：本地 → 云端

本地数据库 `campusmate.db` 含真实任务与对话记录，已被 `.gitignore` 忽略，**不会**随代码推送到 GitHub；Streamlit Cloud 的数据库也是临时文件系统，重新部署/重启会清空。因此采用「导出压缩包 → 云端上传导入」的方式迁移：

1. 本地打开 http://localhost:8501 → 左侧「数据管理」→ 点击「下载数据压缩包（.zip）」。
2. 云端打开部署地址 → 左侧「数据管理」→ 上传该 .zip → 校验通过后选择导入方式：
   - **覆盖导入**：清空当前库再写入，推荐用于刚部署的云端空库。
   - **合并导入**：只补入不存在的记录，适合两边都有数据时补充。
3. 勾选确认后点击「确认导入」，页面会显示实际写入条数。

压缩包内含 `manifest.json`（校验信息）、`data.json`（明文业务数据）和说明文件，**不含 API Key、`.env`、`secrets.toml`**。导入前会校验结构与 SHA256，写入使用事务，失败会整体回滚。

注意：云端导入的数据只在当前运行环境有效，**重新部署或重启后仍会清空**。如需云端长期保存，需要接入外部数据库（如 Supabase / PostgreSQL）。
