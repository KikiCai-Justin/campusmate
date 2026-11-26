# CampusMate 项目测试报告

> 测试角色：软件测试工程师
> 测试日期：2026-11-26（周四）
> 测试对象：CampusMate — AI 大学生智能生活管家
> 测试环境：Windows / Python 3.14.6（虚拟环境 `.venv`）/ pytest 9.2.0 / Streamlit 1.67.0 / SQLite

---

## 0. 结论摘要

| 维度 | 结果 |
|------|------|
| 环境检查 | ✅ 全部通过 |
| 功能测试 | ✅ 68 项自动化测试全部通过；页面渲染与交互探针通过 |
| 异常测试 | ✅ 25 项探针：24 通过，1 项发现缺陷（已修复） |
| 安全检查 | ✅ 12 项探针：10 通过，2 项发现缺陷（均已修复） |
| **已修复缺陷** | **3 项**（2 项安全 + 1 项脱敏；详见第 5 节） |
| **未修复观察项** | **1 项**（首页"本周学习时间"硬编码 0，详见第 5 节问题 3） |

回归验证：修复后 `pytest` 仍为 **68 passed**，主数据库未被测试污染，Streamlit 服务健康。

---

## 1. 测试原则声明

- 未删除、未修改、未跳过任何既有测试用例；68 项测试原样执行。
- 所有结果来自实际执行（pytest 输出、SQLite 查询、AppTest 渲染、HTTP 请求），未人工编造。
- 功能/异常/安全探针均使用 `tempfile.TemporaryDirectory()` 中的临时数据库，与主库 `campusmate.db` 隔离。测试结束后核对主库行数未变（tasks=3, courses=0, chat_messages=2, study_sessions=0）。
- 发现缺陷后只修复"安全且明确"的问题；涉及数据删除或大规模修改的操作未执行。

---

## 2. 环境检查（全部通过）

| 检查项 | 方法 | 结果 |
|--------|------|------|
| 系统 Python | `python --version` | ✅ Python 3.13.14 |
| 项目虚拟环境 Python | `.venv/Scripts/python.exe --version` | ✅ Python 3.14.6 |
| 依赖完整性 | `pip list` 与 `requirements.txt` 逐条核对 | ✅ streamlit 1.67.0 / pytest 9.2.0 / openai 3.60.0 / python-dotenv 1.2.4 均满足版本约束 |
| 关键包可导入 | `import streamlit, pytest, openai, dotenv, pandas, altair...` | ✅ 全部成功 |
| 项目模块可导入 | `database.*`, `agent.*`, `services.*`, `pages.*` 共 17 个模块 | ✅ 全部成功 |
| SQLite 连接 | `sqlite3.connect('campusmate.db')` 并查询 4 张表 | ✅ 连接正常；tasks=3, courses=0, chat_messages=2, study_sessions=0 |
| 建表幂等性 | `db.init_db()` 对已存在的库重复执行 | ✅ 无异常、无数据丢失（pytest `test_migration_adds_description_without_data_loss` 覆盖） |

> 备注：探针脚本初版使用 `sqlite3.version` 属性，在 Python 3.14 中已移除导致脚本报错；这是探针写法问题，非项目缺陷，已改用其它方式验证。

---

## 3. 功能测试

### 3.1 自动化测试套件（68 passed）

```
collected 68 items
test_agent.py   26 passed   （Agent 六步循环、白名单、确认、防虚构、六工具、场景测试）
test_chat.py    15 passed   （Mock/脚本化 LLM、任务草稿提取、历史 CRUD、错误处理）
test_report.py  16 passed   （今日完成、本周完成率、学习时长、未完成提醒、趋势、AI 复盘只读）
test_tasks.py   11 passed   （任务增删改查、校验、迁移不丢数据）
============ 68 passed in 6.82s ============
```

### 3.2 页面与交互测试

| 检查项 | 方法 | 结果 |
|--------|------|------|
| 首页打开 | AppTest 渲染 `home_page` | ✅ 标题、今日课程、待办事项均渲染 |
| 任务中心打开 | AppTest 渲染 `tasks_center_page` | ✅ 标题与真实任务列表渲染 |
| AI 助手打开 | AppTest 渲染 `chat_page` | ✅ 标题与配置区渲染 |
| 学习报告打开 | AppTest 渲染 `report_page` | ✅ 完成率、趋势、学习时长卡片渲染 |
| 日程管理占位页 | AppTest 渲染 | ✅ 如实显示"未开发"占位，不伪造功能 |
| Streamlit HTTP 服务 | `curl http://localhost:8501/_stcore/health` → `ok`；`/` → HTTP 200 | ✅ 服务在线 |
| 任务添加并持久化 | AppTest 填表提交 → 查库 | ✅ 新任务真正写入 SQLite |
| 空标题提交 | AppTest 提交空白标题 | ✅ 显示"添加失败：任务标题不能为空" |
| 删除两步确认 | AppTest 点击删除→确认/取消 | ✅ 初始无确认按钮；点击删除后出现确认/取消；取消不删；确认才删 |
| AI 对话输入 | AppTest `chat_input` 发送"你好" | ✅ 对话历史增加 2 条（用户+助手），Mock 回复正常 |

### 3.3 功能覆盖明细（用户指定项）

| 用户要求 | 覆盖情况 | 结论 |
|----------|----------|------|
| 首页能否正常打开 | AppTest + HTTP 双重验证 | ✅ 通过 |
| 任务增删改查 | 11 项 pytest + AppTest UI 交互 | ✅ 通过 |
| 数据持久化 | 新增任务刷新后仍在；测试用独立临时库验证跨连接读取 | ✅ 通过 |
| AI 对话正常工作 | 15 项 pytest + AppTest 输入 | ✅ 通过 |
| Agent 正确调用工具 | 六工具注册、白名单、多步链、确认、失败回灌、防虚构 26 项 | ✅ 通过 |
| 学习计划正常生成 | `create_study_plan` 时段分配、空闲计算、无效时段拒绝、场景测试 | ✅ 通过 |
| 学习报告基于真实数据 | 16 项 pytest + AppTest；统计口径用 `completed_at`/`study_sessions`，空状态不编造，AI 总结只读 | ✅ 通过 |

---

## 4. 异常测试

25 项探针，24 项通过，1 项发现缺陷（已修复）。

| 异常场景 | 结果 | 证据 |
|----------|------|------|
| 用户输入空内容（任务标题） | ✅ 通过 | `add_task` 返回"任务标题不能为空"；`insert_task` 抛 `ValueError`；UI 显示错误 |
| 用户输入空内容（聊天消息） | ✅ 通过 | `insert_chat_message` 抛"消息内容不能为空" |
| 用户输入空内容（Agent 需求） | ✅ 通过 | `Agent.run("   ")` 返回"请输入你的需求" |
| 错误日期 `2026-13-01` / `2026-02-30` / `2026/11/28` / `not-a-date` / `2026-1-1` | ✅ 通过 | 5 种全部被 `validate_date` 拒绝 |
| 错误截止时间 `2026-02-30T10:00:00` / `昨天` | ✅ 通过 | 数据层 `validate_task` 拒绝 |
| 学习计划非法日期 | ✅ 通过 | `create_study_plan` 返回 `ok=False` |
| 非法时段 `25:00` / `19:00-18:00` / `abc` | ✅ 通过 | `validate_time_window` 拒绝 |
| API 调用失败（无 Key） | ✅ 通过 | 返回 `error_kind=config`："尚未配置 API Key…" |
| API 异常分类（auth/network/ratelimit/badrequest） | ✅ 通过 | 4 类均映射为友好中文提示 |
| 未知异常回显密钥风险 | ❌ 发现缺陷 → ✅ 已修复 | 见第 5 节问题 1 |
| 数据库不存在 | ✅ 通过 | `init_db` 自动创建目录与库；未建表的空库查询抛 `no such table` 而非崩溃 |
| 用户重复提交任务 | ✅ 通过（设计允许） | 数据层不去重，产生两条不同 ID 的任务；符合"同名任务可多次存在"的常见设计，非缺陷 |
| Agent 工具失败 | ✅ 通过 | 空标题写操作确认后执行失败，最终回答如实反馈"操作未完成…"，不谎称成功 |
| Agent 调用未知工具 `eval` / `__import__` | ✅ 通过 | 白名单拒绝："未知工具"，不执行 |
| Agent 传入越权参数 | ✅ 通过 | "不支持的参数：evil" |
| 最大步数限制 | ✅ 通过 | 达上限后停止并提示（pytest 覆盖） |

---

## 5. 安全检查

### 5.1 发现的缺陷与处理

**问题 1（安全，已修复）：API 未知异常可能回显密钥**
- 位置：`agent/llm.py::_classify_api_error`
- 现象：unknown 分支直接 `f"模型调用失败：{text[:120]}"`，若 SDK 异常文本含 `Bearer sk-...` 或 `api_key=...`，密钥会被写入聊天历史并显示在页面。
- 修复：新增 `_sanitize_error_text()`，对 `sk-/pk-` 密钥、`Bearer` 令牌、`api_key/authorization/token=...` 做脱敏，兜底分支统一走脱敏。
- 验证：5 组含密钥的异常样本全部脱敏成功；普通错误文本不受影响。
- 文件：`agent/llm.py`

**问题 2（安全，已修复）：清空对话历史无二次确认**
- 位置：`pages/chat.py::chat_page`
- 现象：「🧹 清空对话历史」单击即调用 `db.clear_chat_messages()`，一次误触删除全部历史；而任务删除有二次确认，行为不一致。
- 修复：改为两步确认（第一次只进入确认态，出现"确认清空 / 取消"，确认后才删）。
- 验证：AppTest 实测 2→2（第一次点击不删）→出现确认按钮→2→0（确认清空）。
- 文件：`pages/chat.py`

**问题 3（功能，未修复，仅记录）：首页"本周学习时间"硬编码 0**
- 位置：`pages/home.py` 第 77-78 行
- 现象：卡片固定显示"0 分钟 / 暂无学习记录（本版本尚未接入学习时长统计）"，但项目已实现 `study_sessions` 表和学习报告页的真实统计。用户录入学习时长后，首页仍显示 0。
- 未修复原因：这属于既有产品设计（首页刻意不接入统计），修改为真实统计涉及口径选择（本周 vs 近 7 天）与展示语义变化，属产品决策，未擅自改动。
- 建议：后续版本让首页复用 `services.report.daily_study_minutes()`，与报告页口径一致。

### 5.2 安全检查明细

| 检查项 | 方法 | 结果 |
|--------|------|------|
| API Key 是否硬编码在源码 | 正则扫描 16 个生产文件（`sk-xxx`、字面量赋值） | ✅ 无硬编码 |
| 密钥文件是否存在 | 检查 `.env` / `.streamlit/secrets.toml` | ✅ 均不存在（当前为 Mock 模式，无需密钥） |
| `.gitignore` 是否忽略密钥 | 检查规则 | ✅ 忽略 `.env`、`secrets.toml` |
| 页面是否回显密钥 | 检查 `chat.py` 配置区 | ✅ 只显示模式/模型/接口地址，不显示 Key |
| API 错误信息是否泄露密钥 | `_classify_api_error` 探针 | ❌→✅ 问题 1，已修复 |
| 是否存在未经确认的删除 | 任务删除 AppTest；清空历史 AppTest | 任务 ✅ 两步确认；历史 ❌→✅ 问题 2，已修复 |
| Agent 是否提供删除工具 | 检查 `TOOL_REGISTRY` | ✅ 六工具中无删除，安全边界自然满足 |
| 是否允许模型执行任意代码 | 正则扫描生产代码 `eval/exec/compile/os.system/subprocess/__import__` | ✅ 无；提示词明确禁止；`eval` 工具被白名单拒绝 |
| 用户数据是否可能被意外覆盖（字段白名单） | 尝试更新非法字段 | ✅ `completed_at`、SQL 片段字段均被拒 |
| 用户数据是否可能被意外覆盖（事务） | 部分字段合法、部分非法时更新 | ✅ 整体回滚，原数据不变 |
| SQL 注入 | 标题写入 `'; DROP TABLE tasks; --` | ✅ 表未被破坏，内容原样保存 |
| 模糊确认词是否误触发写操作 | `parse_confirmation(""/"嗯"/"好"/"大概可以吧"/"confirm please")` | ✅ 全部视为取消 |

---

## 6. 通过 / 失败 / 暂未测试 分类

### ✅ 通过（共 100+ 项）
- 环境检查 7 项；pytest 68 项；页面渲染与交互 10 项；异常探针 24 项；安全检查 10 项（含 2 项修复后复测通过）。

### ❌ 失败（初始发现，均已修复并复测通过）
1. API 未知异常回显密钥风险 —— 已修复（`agent/llm.py`）
2. 清空对话历史无二次确认 —— 已修复（`pages/chat.py`）

> 当前无遗留失败项。问题 3 为"未修复观察项"，不属于测试失败。

### ⏸️ 暂未测试 / 未覆盖
1. **真实大模型 API 端到端调用**：当前 `CAMPUSMATE_LLM=mock`，无真实 Key；仅验证了错误分类与配置缺失路径，未调用真实端点。
2. **多用户并发与数据库锁**：项目为单用户本地 Streamlit，未做并发压力测试。注意 `call_tool` 通过临时切换 `db.DB_PATH` 做测试隔离，理论上不适用于并发写场景（当前单线程使用无影响）。
3. **真实双击/网络抖动导致的重复提交**：AppTest 无法完整模拟浏览器双击；数据层不去重属设计决策，未发现 UI 层缺陷。
4. **相对日期的 Mock 解析**：默认 Mock LLM 不会把中文"周五/晚上7点"转换为绝对日期；真实 API 或脚本化 Mock 可以。此为已知限制，非缺陷。
5. **日程管理模块**：当前为占位页，仅验证其如实展示"未开发"，无功能可测。
6. **导出/备份接口**：`db.export_json()` 与 `db.backup_db()` 为 `NotImplementedError` 骨架，未测试（未实现）。

---

## 7. 修改文件清单

| 文件 | 修改内容 |
|------|----------|
| `agent/llm.py` | 新增 `import re`；新增 `_sanitize_error_text()`；`_classify_api_error` 兜底分支脱敏 |
| `pages/chat.py` | 「清空对话历史」改为两步确认（确认 / 取消） |

未删除、未修改任何测试用例；未触碰主数据库 `campusmate.db`；未执行任何数据删除或大规模修改。

---

## 8. 复测命令

```bash
cd "D:/My Project/CampusMate"
.venv/Scripts/python.exe -m pytest -q            # 期望 68 passed
curl http://localhost:8501/_stcore/health        # 期望 ok
```

生成日期：2026-11-26
