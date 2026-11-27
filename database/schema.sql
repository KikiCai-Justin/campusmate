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

-- 课程与日程共表：kind='course' 课程，kind='event' 日程。
CREATE TABLE IF NOT EXISTS courses (
    course_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL DEFAULT 'course'
               CHECK (kind IN ('course', 'event')),
    name       TEXT NOT NULL,
    weekday    INTEGER NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    start_time TEXT NOT NULL,   -- 'HH:MM'
    end_time   TEXT NOT NULL,   -- 'HH:MM'
    location   TEXT,
    note       TEXT,
    week_start TEXT                     -- 所属周星期一 'YYYY-MM-DD'；NULL 表示每周重复
);

-- 学习记录：真实学习时长由用户主动录入，不自动伪造。
-- minutes 必须是正整数；studied_at 为学习发生的日期 YYYY-MM-DD。
CREATE TABLE IF NOT EXISTS study_sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    minutes     INTEGER NOT NULL CHECK (minutes > 0),
    studied_at  TEXT NOT NULL,           -- 'YYYY-MM-DD'
    subject     TEXT,                    -- 科目/备注，可空
    note        TEXT,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_deadline ON tasks(deadline);
CREATE INDEX IF NOT EXISTS idx_courses_weekday ON courses(weekday);
-- week_start 索引在 db.init_db() 的补列迁移之后创建，避免旧库缺列时建索引失败
CREATE INDEX IF NOT EXISTS idx_sessions_studied ON study_sessions(studied_at);
