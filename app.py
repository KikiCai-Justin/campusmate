"""CampusMate 命令行入口（数据库初始化与状态查看）。

用法：
    python app.py              # 显示项目状态
    python app.py --init-db    # 初始化 SQLite 数据库
    python app.py --help       # 显示帮助

网页入口是项目根目录的 streamlit_app.py：python -m streamlit run streamlit_app.py
本文件不含任何 Streamlit 代码，CLI 与网页互不干扰。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 保证从任意目录运行时都能导入项目内的包
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database import db  # noqa: E402


def show_status() -> None:
    print("CampusMate 项目骨架 v0.1")
    print("-" * 40)
    print("ok  database/   数据层目录（schema.sql + db.py）")
    print("ok  agent/      单 Agent 核心目录（tools / llm / agent）")
    print("ok  pages/      界面层（Streamlit 页面模块）")
    print("ok  docs/       设计文档目录")
    print("-" * 40)
    print("网页入口：python -m streamlit run streamlit_app.py")
    print("当前阶段：首页可运行，其余模块为占位页；Agent 核心仍为骨架。")
    print("数据库：", "已初始化" if db.DB_PATH.exists() else "未初始化（运行 python app.py --init-db）")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CampusMate - AI 大学生智能生活管家（骨架版）"
    )
    parser.add_argument(
        "--init-db", action="store_true", help="初始化 SQLite 数据库（生成 campusmate.db）"
    )
    args = parser.parse_args()

    if args.init_db:
        path = db.init_db()
        print(f"数据库已初始化：{path}")
        return

    show_status()


if __name__ == "__main__":
    main()
