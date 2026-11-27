"""CampusMate 网页入口（Streamlit）。

启动：
    python -m streamlit run streamlit_app.py

该文件刻意不含 argparse：Streamlit 会接管 sys.argv，避免与命令行入口 app.py 冲突。
CLI（--init-db）仍由 app.py 负责，两者互不干扰。
"""

from __future__ import annotations

import streamlit as st

from database import db
from pages import chat, data_center, home, report, schedule, tasks_center
from pages.ui import inject_css

st.set_page_config(
    page_title="CampusMate",
    page_icon="🎓",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_resource
def _ensure_db() -> None:
    """幂等建表：数据库文件缺失或新克隆仓库时防止 no such table。"""
    db.init_db()


_ensure_db()
# 每轮 script run 自增，供 inject_css() 做 run 级幂等（避免重复注入同一份 <style>）
st.session_state["_cm_run_seq"] = st.session_state.get("_cm_run_seq", 0) + 1
inject_css()

# 6 项左侧导航；未开发的模块用占位页如实呈现。
pg = st.navigation(
    [
        st.Page(home.home_page, title="首页", icon=":material/home:", url_path="home", default=True),
        st.Page(chat.chat_page, title="AI 助手", icon=":material/smart_toy:", url_path="assistant"),
        st.Page(schedule.schedule_page, title="日程管理", icon=":material/calendar_month:", url_path="schedule"),
        st.Page(tasks_center.tasks_center_page, title="任务中心", icon=":material/task_alt:", url_path="tasks"),
        st.Page(report.report_page, title="学习报告", icon=":material/bar_chart:", url_path="report"),
        st.Page(data_center.data_center_page, title="数据管理", icon=":material/backup:", url_path="data"),
    ],
    position="sidebar",
)
pg.run()
