# CampusMate 第一轮产品体验审查报告

> 审查日期：2026-11-27　|　审查方式：通读现有源码 + 读取真实数据库 + AppTest / 脚本实测
> **本轮只做分析，未修改任何代码，未改动数据库，未创建提交。**
>
> 审查基线：
> - `pytest -q` → 90 passed；`git status` 干净；HEAD = `92f92e8`
> - 主库真实数据：`tasks=2`、`courses=12`、`chat_messages=0`、`study_sessions=0`
> - 课程时间跨度 08:00–21:05，分布于周二至周五（周三 4 门）
> - 参考截图（STDNTS. 仪表盘）仅作视觉方向参考；其中的 GPA、学分、连续打卡、专注计时、学习材料等在当前数据模型中**没有对应字段**，照搬必然产生虚构数据，违反「不使用虚构数据」约束。

---

## 一、当前项目的整体架构分析

### 1.1 分层结构

```
streamlit_app.py                  入口：st.set_page_config + st.navigation（左侧 5 页）
        │
        ├── pages/                 表现层
        │     home.py / chat.py / schedule.py / tasks_center.py / report.py
        │     ui.py（共享 CSS、card、list_items、WEEKDAY_CN、PRIORITY_CN）
        │     placeholder.py（已无引用，文案过时）
        │
        ├── services/              统计与 AI 文本（无副作用）
        │     report.py（今日完成 / 本周完成率 / 每日学习 / 未完成 / 趋势 / snapshot）
        │     ai_review.py（AI 周总结，只读、不传工具、不写库）
        │
        ├── agent/                 AI 能力层
        │     llm.py（MockLLM / OpenAICompatibleLLM，Key 安全读取，错误脱敏）
        │     extract.py（EXTRACT_TASK_TOOL，自然语言 → 任务草稿）
        │     tools.py（6 个工具白名单 + service 层确定性逻辑 + call_tool 唯一入口）
        │     agent.py（单 Agent 六步循环 / need_confirm / fact_sheet 防虚构）
        │
        └── database/              持久层
              db.py（connect / init_db / 参数化 query-execute / 校验 / 白名单字段）
              schema.sql → campusmate.db（4 张表）
```

### 1.2 数据表

| 表 | 关键字段 | 说明 |
|---|---|---|
| `tasks` | `deadline`, `priority`, `status`, `created_at`, `completed_at` | 任务；完成是状态归档，不物理删除 |
| `courses` | `kind`, `weekday`(1–7), `start_time`, `end_time`, `location`, `note` | **课程与日程共表，每周循环，无具体日期/周次** |
| `chat_messages` | `role`, `content`, `kind`(text / task_draft), `intent` | 对话历史 |
| `study_sessions` | `minutes`, `studied_at`, `subject`, `note` | 学习时长，用户手动录入 |

### 1.3 三条彼此独立的 AI 通路（本轮最重要的架构发现）

| 通路 | 入口 | 能力 | 网页可用？ |
|---|---|---|---|
| A. 任务提取聊天 | `pages/chat.py` → `agent/extract.py` → `llm.py` | 只有 1 个工具 `extract_task_info`，产出**草稿，不写库** | ✅ |
| B. 单 Agent 六工具 | `agent/agent.py` + `agent/tools.py` | 查任务 / 建任务 / 改任务 / 查课表 / 算空闲 / 生成学习计划，写操作暂停确认 | ❌ **仅 `agent_demo.py` CLI 与 `test_agent.py` 使用** |
| C. AI 周总结 | `services/ai_review.py` | 只传统计快照，不传工具，只读 | ✅ |

**结论：项目定位中的「AI Agent」目前只在命令行里存在，网页上的 AI 助手实质是「任务信息提取器 + 普通聊天」。** 这是与产品定位差距最大的一处，也是本轮优化的核心。

### 1.4 已有且可靠的安全边界（优化时必须保留）

- `TOOL_REGISTRY` 静态白名单；`call_tool()` 校验未知工具与未知参数键；生产代码无 `eval` / `exec` / 动态导入 / 系统命令。
- 写工具（`add_task` / `update_task`）在 `Agent._loop()` 中返回 `need_confirm`，由 `build_confirmation_text()` 生成操作预览，确认后才执行；重复调用去重。
- `fact_sheet` + 最终回答防虚构校验；工具失败如实反馈。
- LLM Key 优先级：参数 > Streamlit secrets > 环境变量 > `.env`；`_sanitize_error_text()` 对 `sk-` / `Bearer` / `api_key` 脱敏。
- AI 周总结不传 `tools`、不 import 写接口。
- 任务删除、日程删除、清空对话历史均为两步确认（AppTest 验证通过）。
- 所有统计来自 SQLite，未使用示例数据；`db.init_db()` 幂等，测试用临时库。

### 1.5 视觉基线

`.streamlit/config.toml`：`base=light`、`primaryColor=#4F46E5`（靛紫）、`backgroundColor=#FFFFFF`。
`pages/ui.py::_CSS` 中 `.block-container { max-width: 1080px }`；`layout="wide"`；左侧 5 项导航。

---

## 二、五个页面分别存在的问题

### 2.1 首页 `pages/home.py`

1. **「本周学习时间」硬编码 `"0 分钟"`**，附注写「本版本尚未接入学习时长统计」——但 `study_sessions` 表与 `services/report.daily_study_minutes()` 早已可用，一旦录入学习记录，首页就会显示错误数字。（历史遗留观察项）
2. **页脚文案与真实数据矛盾**：「数据来自本地数据库 campusmate.db（当前为空）」，实际已有 12 门课、2 个任务。
3. 无今日任务概览（只列出全部 todo，不区分今天到期 / 逾期）；无「最近一项课程或待办」；无添加任务 / 添加日程 / 记录学习的快捷入口；无 AI 今日建议。
4. 今日课程只查 `kind="course"` 且仅按 `weekday` 过滤，`event` 类型日程被完全忽略。
5. 三张卡片为纯 HTML 拼接，不可交互；`.cm-card` 固定 `min-height:132px`，课程多时会溢出。
6. 截止时间直接显示 ISO 原文 `2026-11-28T20:00:00`，无「今天 / 明天 / 已逾期」等相对提示。

### 2.2 AI 助手 `pages/chat.py`（重点模块）

1. **空白页无任何引导**：当前 `chat_messages=0`，打开只有一个折叠的配置框，没有欢迎语、没有使用示例、没有能力说明。
2. **未接入 Agent 的 6 个工具**：不能查课程 / 查任务 / 查空闲时间 / 生成学习计划，也不能创建或修改数据。仅能调 `extract_task_info`。
3. **自然语言提取不完整**：`looks_like_task_request()` 靠关键词（任务/提醒/作业/ddl…）判断；Mock 模式下 `deadline` 永远为空、标题直接截断用户原话前 40 字；「周五」「晚上七点」等相对时间不解析（真实 API 模式则依赖模型自觉输出 ISO 时间）。
4. **连续多轮对话有上下文缺陷**：
   - 组装历史时用 `m["content"] != user_text` 来排除刚插入的那条消息，若用户重复发送相同内容，会把**历史中同文案的消息一并误删**；
   - `kind="task_draft"` 的消息 `content` 是 JSON 字符串，会被原样当作 assistant 消息回传给模型，污染上下文；
   - `fetch_chat_messages()` 默认上限 200 条，无裁剪提示；`Agent` 本身是「一次 run 对应一次需求」，`agent_demo.py` 每轮新建 Agent，不具备跨轮记忆。
5. **草稿无确认闭环**：只提示「你可以到任务中心手动录入」，用户需跨页面重填。用户要求的「新增/修改前展示预览并确认」目前只有预览、没有确认动作。
6. Mock 模式普通回复是「（模拟回复）我收到你的消息了：…」，不像助手，也没有基于真实数据的回答能力。
7. 消息展示为纯 `st.chat_message`，无时间戳、无加载状态（请求期间界面无反馈）、无重新生成；草稿卡片样式为内联 style，与其它页不统一。
8. 输入框只有一句 placeholder，没有可点击的示例指令。

### 2.3 日程管理 `pages/schedule.py`

> 以下 1–4 项已用当前库中 12 门课实测确认，不是推测。

1. **课程块实测重叠遮挡**：周三 `08:00–09:40 程序设计` 与 `09:55–12:30 微积分A1` 在 30 分钟粒度下同落「09:30」格，CSS Grid 中两块占同一 `grid-column/grid-row`，后者会盖住前者（实测重叠格子 2 个）。
2. **时间轴留白严重**：从 08:00 连续铺到 21:05 共 26 行，其中 12:30–18:30 有 6.5 小时完全空白，页面被无意义拉长。
3. **文字拥挤 / 截断**：列宽约 86–90px，`《资治通鉴》导读`、`中国共产党历史`、`大学生心理健康` 等长名称在 `0.76rem` 下换行，而 `.cm-wg-item` 设了 `overflow:hidden`，名称与时间、地点挤在一小块内会被裁切。周三一天 4 门课，纵向也紧张。
4. **时间落位是近似**：09:55 的课落在 09:30 格，块内标注真实时间但格子位置提前 25 分钟；`span` 按 30 分钟向上取整，09:40 结束的课会占到 10:00 格。
5. **无周切换 / 返回本周，且存在数据模型限制**：`courses` 只有 `weekday`(1–7)，是「每周循环课表」，**没有具体日期或周次字段**。在不改表结构的前提下做「周切换」只能更换日期标签而数据不变，属于伪功能。此项需先与你确认口径（见第六节）。
6. 课程详情与编辑：编辑表单内联展开，8 个字段纵向很长；`note` 备注在课程表视图完全不显示；课程块本身不可点击，无详情弹窗 / 编辑入口，必须切回「列表」。
7. 课程 / 日程视觉区分已实现（蓝 `#EEF2FF` / 橙 `#FFF4E6`），但图例只在 caption 文字里，未做成视觉标签。
8. `pages/placeholder.py` 仍写着「AI 助手依赖 Agent 六步循环…未接入」，虽已无引用但会误导后续维护。

### 2.4 任务中心 `pages/tasks_center.py`

1. 无「待办 / 已完成 / 已逾期」分类，全部任务平铺。
2. 无优先级筛选；`db.fetch_tasks()` 已按 `deadline` 升序（NULL 最后），但页面没有排序切换，也未告知当前排序口径。
3. 日期显示 ISO 原文：`截止：2026-11-28T20:00:00　|　创建：2026-11-26T22:08:46`，可读性差。
4. 卡片信息密度低：标题、优先级、ID、状态、两个时间、描述全堆在一个 container；已完成 / 待办差异只有 `✅` / `⬜` 前缀。
5. 删除两步确认**已实现且正常**，但 `pending_delete` 是全局单值，同时对两个任务点删除会互相顶掉；确认态无自动取消。
6. 添加表单藏在折叠 expander 里，首页没有快捷入口。

### 2.5 学习报告 `pages/report.py`

1. **趋势图数据格式需修正**：`st.bar_chart({日期label: 数值})` 传入「字典 → 标量」，不是标准时序 DataFrame；横轴不保证按日期展开，无坐标轴 / 数值标签，0 值日不明显，两个图难以对照。AppTest 不暴露图表元素，需在浏览器最终确认，但写法本身应改为 `pd.DataFrame(index=日期, columns=[...])` 或 Altair。
2. 无科目学习时间分布：`study_sessions.subject` 字段已存在，但 `services/report.py` 没有按科目聚合，页面也没有。
3. **统计口径需澄清**：「今日完成任务」按 `completed_at` 落在今天；「本周完成率」按「本周创建的任务中已完成比例」（分母 = 本周新建，分子 = 其中已完成）。两者口径不同但各自自洽，页面没有解释，容易被误认为数据不一致。
4. 学习时长完全依赖手动录入，当前 0 条 → 报告页大部分为空状态；没有跨页「记录学习」快捷入口。
5. AI 周总结符合约束（只读快照、不传工具、不写库、失败如实），但结果只存 `st.session_state`，刷新即丢，且不入历史。
6. 页面用 5 个 `st.divider()` 分段，纵向留白偏多。

### 2.6 整体视觉与「右侧悬浮球」

- 紫色主题与左侧导航一致，建议保留。
- 标题风格不统一：`AI 助手` / `任务中心` / `日程管理` / `📊 学习复盘` / `欢迎回到 CampusMate`，emoji 使用不一致。
- CSS 分散：`pages/ui.py::_CSS` 全局注入、`pages/report.py::_card` 重复实现卡片、`chat.py` / `schedule.py` 内联 style 硬编码色值；`inject_css()` 在入口和每个页面各调一次，重复注入 `<style>`。
- 宽屏：`max-width:1080px` 使 `layout="wide"` 形同虚设，两侧留白明显。
- 窄屏：**无任何媒体查询**。课程表 7 列 `minmax(76px,1fr)` 在手机上被压到极小、文字必然溢出；`st.columns(3)` 虽会堆叠，但卡片内 HTML 不自适应。
- **右侧悬浮球：项目中不存在**。已全量搜索 `floating` / `fab` / `ball` / `pomodoro` / `focus` 等关键词，生产代码零命中。参考图右上角的「Ask your study materials」和番茄钟属于该设计稿功能，本项目未实现；其依赖的 GPA、学分、连续打卡、专注计时、学习材料在现有 4 张表中均无字段，**不建议在无数据源时照搬**。你在页面看到的圆形元素更可能是 Streamlit 自带的右上角菜单，不是项目功能，因此「是否具有实际功能」的答案是：没有这个功能，无需修，也不建议本轮新增。

---

## 三、现有功能中已经实现且运行正常的部分

| 模块 | 已验证正常的能力 |
|---|---|
| 基础设施 | `db.init_db()` 幂等建表与迁移；参数化 SQL；字段白名单；`pytest -q` 90 passed；主库与测试库隔离 |
| 首页 | 中文日期、今日课程（按 weekday）、待办列表、真实空状态、不伪造数据 |
| AI 助手 | 对话历史持久化；任务草稿提取与展示；**草稿绝不写 tasks 表**；API 失败如实提示；未知工具忽略；清空历史两步确认；错误信息脱敏 |
| 日程管理 | 课程 / 日程完整 CRUD；类型与星期筛选；课程表 / 列表双视图；删除两步确认；文本 `html.escape()` 防注入；与 Agent 共享 `courses` 表 |
| 任务中心 | 增删改查、编辑表单、标记完成 / 重新打开、删除两步确认、`completed_at` 写入与清空 |
| 学习报告 | 今日完成数、本周完成率、每日学习时长、未完成提醒（逾期 / 今天 / 即将 / 无截止）、近 7 天趋势、学习时长录入、AI 周总结（只读、防虚构） |
| Agent（CLI） | 六步循环、6 工具白名单、只读自动执行、写操作 `need_confirm`、操作预览、防虚构三道闸、失败如实、未知工具拒绝 |
| 安全 | 无硬编码 Key、无 `eval/exec`、`.gitignore` 覆盖 `.env` / secrets / `*.db` / `.workbuddy`；AI 周总结不传工具 |

---

## 四、尚未实现或实现不完整的功能

| 功能 | 状态 | 备注 |
|---|---|---|
| 网页 AI 助手调用 6 个工具 | ❌ 未接入 | 仅在 CLI / 测试可用，是当前最大缺口 |
| 写操作「预览 → 确认 → 落库」闭环 | ⚠️ 半成品 | 草稿有预览、无确认；Agent 层有确认、网页未用 |
| 删除类工具 | ❌ 注册表无 | 6 个工具中不含删除，若新增须单独安全评审 |
| 连续多轮对话 | ⚠️ 有缺陷 | 重复文本误删历史、`task_draft` JSON 污染上下文、Agent 无跨轮记忆 |
| 相对日期 / 时段解析（Mock） | ❌ 未实现 | 「周五」「晚上 7 点后」无法解析；真实 API 依赖模型 |
| 空白聊天页欢迎语 / 示例 | ❌ 未实现 | |
| 首页今日任务概览 / 最近一项 / 快捷入口 / AI 今日建议 | ❌ 未实现 | 均可用现有 4 张表实现，**无需改表结构** |
| 首页本周学习时间 | ❌ 硬编码 0 | 复用 `services/report.py` 即可修复 |
| 日程周切换 / 返回本周 | ⚠️ 受数据模型限制 | `courses` 无日期 / 周次字段，真周切换需改表结构（违反约束 3，须单独确认） |
| 课程表防重叠 / 空白时段折叠 / 长名称处理 | ❌ 未实现 | 已实测出问题 |
| 课程详情弹窗 / 块上直接编辑 | ❌ 未实现 | |
| 任务分类 / 优先级筛选 / 排序切换 / 友好日期 | ❌ 未实现 | 数据层已具备 deadline / priority / status |
| 科目学习时间分布 | ❌ 未实现 | `study_sessions.subject` 已存在，加纯函数即可 |
| 趋势图标准时序 DataFrame | ⚠️ 写法待修 | |
| 窄屏适配 / 媒体查询 / 宽屏利用 | ❌ 未实现 | |
| 右侧悬浮球 / 专注计时 / GPA / 学分 / 打卡 | ❌ 不存在 | 无数据字段，不建议本轮实现 |
| 过时文案 | ⚠️ 待清理 | `home.py`「当前为空表」、`app.py`「其余模块为占位页」、`placeholder.py`「Agent 未接入」 |

---

## 五、数据库与页面之间的联动情况

| 表 | 写入方 | 读取方 | 联动评价 |
|---|---|---|---|
| `tasks` | 任务中心表单 / `agent.tools.add_task` `update_task`（后者仅 CLI） | 首页待办卡片、任务中心、学习报告统计、Agent `get_tasks`、**AI 助手草稿不写入** | ✅ 三页共享同一份数据；⚠️ 首页与报告口径不同；❌ 网页 AI 无法创建任务 |
| `courses` | 日程管理页 / `db.insert_schedule` | 首页今日课程（仅 `kind=course`）、日程管理页（课程表 + 列表）、Agent `get_calendar` / `get_free_time` / `create_study_plan` | ✅ 新增课程自动被 AI 空闲计算使用；⚠️ 首页忽略 `event`；❌ 网页 AI 无法查询 |
| `chat_messages` | AI 助手页（`user` + `assistant`） | AI 助手页渲染历史、组装模型上下文 | ⚠️ 与 Agent 的 `fact_sheet` / trace 完全隔离，Agent 对话不入历史；⚠️ JSON 草稿污染上下文 |
| `study_sessions` | 学习报告页的录入表单 | 学习报告统计 / AI 周总结 / `services.report.daily_study_minutes()` | ❌ 首页未接入（硬编码 0）；❌ Agent 无学习记录工具 |

**联动总结**：`tasks` 与 `courses` 的跨模块联动是真实且有效的（同一张表、参数化读写）；但 **AI 助手页与其余四页之间存在断层**——它既不读任务 / 课程 / 学习记录，也不写任何业务表，只有一张孤立的 `chat_messages`。修复这一断层是本轮最高价值的工作。

---

## 六、建议的优化优先级

> 原则：先修正确性与数据一致性，再补 AI 能力，再做联动，最后做视觉。视觉改动一律不得影响已通过的 90 项测试。

| 优先级 | 任务 | 理由 | 风险 |
|---|---|---|---|
| **P0** | ① 首页「本周学习时间」改读真实数据 + 清理过时文案<br>② 课程表防重叠遮挡、折叠空白时段、长名称与 note 处理<br>③ 学习趋势图改标准时序数据<br>④ 多轮对话上下文修复（按 id 排除、草稿转人可读文本） | 显示错误数据 / 内容被遮挡属于功能缺陷；用户已录入 12 门课，①②是当下就会遇到的 | 低，纯页面层 |
| **P1** | ⑤ 网页 AI 助手接入 6 工具：只读自动执行、写操作预览 + 确认、删除明确确认<br>⑥ 任务草稿「确认写入」闭环<br>⑦ 欢迎语 / 使用示例 / 连续多轮 / 加载态 | 兑现「AI Agent」产品定位，是本次审查的核心差距 | 中，需要把 CLI Agent 映射到 Streamlit 会话状态，**建议单独成阶段并单独确认** |
| **P2** | ⑧ 首页今日任务概览、最近一项、三个快捷入口、AI 今日建议（基于真实数据）<br>⑨ 任务中心分类 / 筛选 / 排序 / 友好日期<br>⑩ 报告科目分布、统计口径说明、AI 总结持久化<br>⑪ 日程详情与编辑体验、课程/日程视觉标签 | 模块联动与使用效率 | 低～中，均可用现有表实现 |
| **P3** | ⑫ 标题 / 卡片 / 按钮样式统一，CSS 收敛到 `ui.py`<br>⑬ 宽屏利用 + 窄屏媒体查询<br>⑭ 清理过时文案 | 视觉一致性 | 低，但需回归 AppTest |
| **待决策** | ⑮ 日程「周切换 / 返回本周」 | 当前 `courses` 只有 `weekday`，无周次字段 | **需先定口径**：<br>A. 只做「本周日期标签 + 今天高亮」，数据仍是每周循环（推荐，不改表）<br>B. 新增 `schedule_instances` 表或给 `courses` 加 `week_start/date`（改表结构，违反约束 3，须单独确认）<br>不建议做「换了周但数据不变」的伪切换 |
| **不建议** | ⑯ 右侧悬浮球 / 番茄钟 / GPA / 学分 / 连续打卡 / 学习材料 | 无对应数据字段，照搬必然虚构统计 | 高（违反约束 4） |

---

## 七、每个优化任务涉及的文件

| 任务 | 主要文件 | 关联 / 需同步 | 改表结构？ |
|---|---|---|---|
| ① 首页真实学习时间 + 文案 | `pages/home.py` | `services/report.py`（复用 `daily_study_minutes`）、`test_home.py`（新建）或 `test_report.py` | 否 |
| ② 课程表防重叠 / 空白折叠 / 长名称 | `pages/schedule.py`、`pages/ui.py` | `test_schedule.py`（新增 12 门课分布断言） | 否 |
| ③ 趋势图标准时序 | `pages/report.py` | `services/report.py`、`test_report.py` | 否 |
| ④ 多轮对话上下文 | `pages/chat.py` | `database/db.py`（`fetch_chat_messages`）、`agent/extract.py`、`test_chat.py` | 否 |
| ⑤ AI 助手接入 6 工具 | `pages/chat.py`、**新建 `services/agent_bridge.py`** | `agent/agent.py`、`agent/tools.py`、`agent/llm.py`、`test_chat_agent.py`（新建）、`test_agent.py` | 否 |
| ⑥ 草稿确认写入 | `pages/chat.py` | `database/db.py`（`insert_task`）、`agent/extract.py`、新建测试 | 否 |
| ⑦ 欢迎语 / 示例 / 多轮 / 加载态 | `pages/chat.py`、`pages/ui.py` | `agent/llm.py`（Mock 规则）、`test_chat.py` | 否 |
| ⑧ 首页概览 / 最近一项 / 快捷入口 / 今日建议 | `pages/home.py` | `services/report.py`、**新建 `services/today_brief.py`**、`database/db.py`、`test_home.py` | 否 |
| ⑨ 任务分类 / 筛选 / 排序 / 日期格式 | `pages/tasks_center.py`、`pages/ui.py` | `database/db.py`（`fetch_tasks` 已排序）、`test_tasks.py` | 否 |
| ⑩ 报告科目分布 / 口径说明 / 总结持久化 | `pages/report.py` | `services/report.py`（新增 `subject_breakdown()`）、`services/ai_review.py`、`test_report.py` | 否 |
| ⑪ 日程详情与编辑体验 | `pages/schedule.py`、`pages/ui.py` | `test_schedule.py` | 否 |
| ⑫ 样式统一 / CSS 收敛 | `pages/ui.py`、`pages/report.py`（删本地 `_card`）、`pages/chat.py`、`pages/schedule.py` | 所有页面 AppTest 回归 | 否 |
| ⑬ 宽屏 / 窄屏适配 | `pages/ui.py`、`streamlit_app.py` | `.streamlit/config.toml`（只读核对） | 否 |
| ⑭ 过时文案清理 | `pages/home.py`、`app.py`、`pages/placeholder.py` | `README.md` | 否 |
| ⑮ 周切换（待决策） | `pages/schedule.py` | 若选 B 则 `database/schema.sql`、`database/db.py`（**需单独确认**） | A 否 / B 是 |

---

## 八、分阶段实施方案与测试方法

### 阶段 0：基线固化（本阶段，已完成）
- 记录：`pytest -q` = 90 passed；`git status` 干净；主库 `tasks=2 / courses=12 / chat=0 / study=0`。
- 产出：本报告 `docs/UX_REVIEW.md`。
- **不做任何代码修改，不做 Git 提交。**

### 阶段 1：P0 正确性修复（建议先做）
实施：① 首页学习时间接 `daily_study_minutes()` 并改文案；② 课程表同格冲突改为并排/合并提示、空白时段折叠、名称 `title` 悬浮 + 合理换行、`note` 可见；③ 趋势图改 `pd.DataFrame(index=日期)`；④ 历史组装改为按消息 `id` 排除、`task_draft` 转人可读文本入上下文。
测试：
- 新建 / 扩展 `test_home.py`、`test_schedule.py`、`test_chat.py`、`test_report.py`，**不删任何既有用例**。
- 关键断言：插入 `study_sessions` 后首页数字随之变化；12 门课真实分布下无 `grid-column/grid-row` 冲突；重复文本多轮不丢历史；草稿消息不以 JSON 进入模型上下文；趋势序列长度为 7 且含 0 值日。
- `pytest -q` 全绿（基线 90 → 只增不减）；AppTest 五页渲染无异常；浏览器实测课程表与报告页；主库行数前后一致。

### 阶段 2：P1 网页 Agent 接入（本轮最大改动，建议单独确认后启动）
实施：新建 `services/agent_bridge.py` 承担 `Agent.run()` / `resume()` 与 `st.session_state` 的映射；`pages/chat.py` 接 6 工具；**只读工具自动执行，写工具先展示 `build_confirmation_text()` 预览 + 「确认 / 取消」，确认后才落库**；删除类能力本阶段不新增（如确需新增，单独安全评审）；`Agent` 增加跨轮历史复用；Mock 规则增强（相对日期、时段）。
安全红线：不执行模型生成的代码；工具白名单不变；确认词严格解析（`parse_confirmation` 已存在）；失败如实、不虚构成功；Key 不落日志。
测试：
- 新建 `test_chat_agent.py`：只读自动执行、写操作返回 `need_confirm`、取消不落库、确认后真实写入 `tasks`、重复提交不产生双份、未知工具被拒、API 失败如实、防虚构断言。
- `test_agent.py` 全量回归；AppTest 模拟「输入 → 预览 → 确认」完整交互；主库隔离（临时库）。
- 人工验证：Mock 与（可选）真实 API 两种模式各跑一遍。

### 阶段 3：P2 模块联动
实施：⑧ 首页概览 / 最近一项 / 快捷入口 / 今日建议（新建 `services/today_brief.py`，只读真实数据，空态友好）；⑨ 任务分类筛选排序与友好日期；⑩ 科目分布（新增纯函数 `subject_breakdown()`）、口径说明、AI 总结持久化到 `st.session_state` 或只读展示；⑪ 日程详情与编辑体验。
测试：各模块新增用例；`pytest -q` 全绿；AppTest 交互（分类切换、筛选、快捷入口跳转）；浏览器逐页点验；主库行数不变。

### 阶段 4：P3 视觉统一
实施：样式统一到 `pages/ui.py`，删除 `report.py` 本地 `_card` 与各页内联色值；标题规范统一；增加窄屏媒体查询、放宽宽屏 `max-width`；清理过时文案。
测试：AppTest 只断言「无异常 + 关键文案存在」；浏览器分别在宽屏 / 窄屏检查 5 页与课程表；`pytest -q` 全绿；**不做像素级自动化**。

### 每阶段通用验收
1. `pytest -q` 全绿，用例数只增不减，不通过删用例换绿灯。
2. 主库 `campusmate.db` 行数与内容前后一致；测试一律用临时库。
3. 不新增虚构数据、不改表结构（⑮ 选 B 除外）、不换技术栈、不写 Key 入源码。
4. 按项目 Git 约定：先展示 `git diff` / `git status`，**经你确认后**才提交，一个阶段一次提交。
5. 提交前扫描无 `sk-` / `Bearer` 真实密钥，无 `.db` / `.env` / `.workbuddy` 入库。

---

## 待你确认的三个决策点

1. **是否按「阶段 1 → 2 → 3 → 4」推进？**（建议先做阶段 1，风险最低、收益最直接）
2. **日程「周切换」选 A（本周日期标签 + 今天高亮，不改表）还是 B（改表结构，需单独确认）？** 建议 A。
3. **AI 助手是否本轮就接入 6 工具（阶段 2）？** 这是让项目真正成为 Agent 的关键一步，但改动面最大，建议作为独立阶段单独确认。

> 在收到你的确认前，我不会修改任何代码。
