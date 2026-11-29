-- CampusMate 数据表定义（第一版骨架）
-- 时间统一 TEXT + ISO8601（YYYY-MM-DDTHH:MM:SS），便于字符串排序。
-- 设计原则：无 users 表、无 user_id、无密码字段、无装饰性字段。
PRAGMA foreign_keys = ON;

-- 任务表：status='done' 表示归档，不物理删除。
CREATE TABLE IF NOT EXISTS tasks (
    task_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    description TEXT,                    -- 任务描述，可空
    deadline   TEXT,                     -- ISO8601 'YYYY-MM-DDTHH:MM:SS'，可空
    priority   TEXT NOT NULL DEFAULT 'medium'
               CHECK (priority IN ('low', 'medium', 'high')),
    status     TEXT NOT NULL DEFAULT 'todo'
               CHECK (status IN ('todo', 'done')),
    created_at TEXT NOT NULL,
    completed_at TEXT                    -- 标记完成时写入 ISO8601 时间；重新打开则清空
);

-- 对话历史：kind='text' 普通消息，'task_draft' AI 提取的任务草稿（仅展示，未落 tasks 表）。
CREATE TABLE IF NOT EXISTS chat_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    role       TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content    TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'text'
               CHECK (kind IN ('text', 'task_draft')),
    intent     TEXT,
    created_at TEXT NOT NULL
);

-- 课程、日程与考试共表：kind='course' 课程，'event' 日程，'exam' 考试。
-- week_parity：'all' 每周，'odd' 单周，'even' 双周；基准周存 app_settings.semester_start。
CREATE TABLE IF NOT EXISTS courses (
    course_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL DEFAULT 'course'
               CHECK (kind IN ('course', 'event', 'exam')),
    name       TEXT NOT NULL,
    weekday    INTEGER NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    start_time TEXT NOT NULL,   -- 'HH:MM'
    end_time   TEXT NOT NULL,   -- 'HH:MM'
    location   TEXT,
    note       TEXT,
    week_start TEXT,                    -- 所属周星期一 'YYYY-MM-DD'；NULL 表示每周重复
    week_parity TEXT NOT NULL DEFAULT 'all'
               CHECK (week_parity IN ('all', 'odd', 'even'))
);

-- 学习记录：真实学习时长由用户主动录入或计时器结束生成，不自动伪造。
-- minutes 必须是正整数；studied_at 为学习发生的日期 YYYY-MM-DD。
-- task_id / course_id 用于关联具体任务或课程；NULL 表示不关联。
CREATE TABLE IF NOT EXISTS study_sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    minutes     INTEGER NOT NULL CHECK (minutes > 0),
    studied_at  TEXT NOT NULL,           -- 'YYYY-MM-DD'
    subject     TEXT,                    -- 科目/备注，可空
    note        TEXT,
    created_at  TEXT NOT NULL,
    task_id     INTEGER,                 -- 关联 tasks.task_id，旧库迁移补列
    course_id   INTEGER                  -- 关联 courses.course_id，旧库迁移补列
);

-- 学习计时器：单条状态记录（id=1），跨页面刷新仍保留，不伪造时长。
-- status: idle / running / paused；accumulated_seconds 只累计已确认的时段。
CREATE TABLE IF NOT EXISTS study_timer (
    id                  INTEGER PRIMARY KEY CHECK (id = 1),
    status              TEXT NOT NULL CHECK (status IN ('idle', 'running', 'paused')),
    started_at          TEXT,            -- 当前 running 段起点，ISO8601
    accumulated_seconds INTEGER NOT NULL DEFAULT 0,
    task_id             INTEGER,
    course_id           INTEGER,
    subject             TEXT,
    note                TEXT,
    updated_at          TEXT NOT NULL
);

-- 用户设置：单用户本地目标值，键值白名单由数据层控制。
CREATE TABLE IF NOT EXISTS app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_deadline ON tasks(deadline);
CREATE INDEX IF NOT EXISTS idx_courses_weekday ON courses(weekday);
-- week_start / task_id / course_id 索引在 db.init_db() 补列迁移之后创建，
-- 避免旧库缺列时 executescript 里的索引创建失败。
CREATE INDEX IF NOT EXISTS idx_sessions_studied ON study_sessions(studied_at);
