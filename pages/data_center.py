"""数据管理中心：导出/导入数据压缩包，实现本地 ↔ 云端迁移。

数据读写全部经 services.data_transfer 白名单处理，不触碰密钥配置。
云端数据库的临时性会在页面上明确告知，不做「永久保存」的虚假承诺。
"""

from __future__ import annotations

import hashlib

import streamlit as st

from pages.ui import inject_css, notify_error, notify_success
from services import cloud_auth as ca
from services import cloud_sync as cs
from services import data_transfer as dt

TABLE_CN = {
    "tasks": "任务",
    "courses": "课程与日程",
    "chat_messages": "对话消息",
    "study_sessions": "学习记录",
    "study_timer": "学习计时器",
    "app_settings": "偏好设置",
}

MODE_CN = {
    "replace": "覆盖导入（推荐用于云端空库）",
    "merge": "合并导入（只补充不存在的记录）",
}


def _count_text(counts: dict) -> str:
    return " · ".join(f"{TABLE_CN[name]} {counts[name]}" for name in dt.TABLES)


def _render_export() -> None:
    st.subheader("导出数据压缩包")
    st.caption("从当前数据库读取全部业务数据，生成可审查、可校验的 .zip 文件。")
    try:
        snapshot = dt.build_snapshot()
    except Exception as exc:
        notify_error("读取数据", str(exc))
        return

    counts = {name: len(snapshot["tables"][name]) for name in dt.TABLES}
    st.markdown(f"当前数据：{_count_text(counts)}")
    raw, filename = dt.create_bundle_bytes(snapshot=snapshot)
    st.download_button(
        "下载数据压缩包（.zip）",
        data=raw,
        file_name=filename,
        mime="application/zip",
        use_container_width=True,
        key="dc_download",
    )
    st.caption("包内 data.json 为明文，可在导入前自行查看；不含 API Key 等密钥。")


def _render_import() -> None:
    st.subheader("导入数据压缩包")
    st.caption("上传本地导出的 .zip，校验通过后写入当前数据库。")
    uploaded = st.file_uploader("选择 CampusMate 数据备份包", type=["zip"], key="dc_upload")
    if uploaded is None:
        return

    raw = uploaded.getvalue()
    file_id = hashlib.sha256(raw).hexdigest()[:12]
    # widget 对应的 session_state 只能在它实例化之前修改，否则 Streamlit 会抛
    # StreamlitWidgetAlreadyInstantiatedError。导入成功后的重置用普通标记，
    # 在下一轮 rerun 的这里（checkbox 尚未实例化）统一处理。
    if st.session_state.pop("dc_reset_confirm", False):
        st.session_state["dc_confirm"] = False
    # 换了备份包就撤销上一次勾选，避免误把新数据写入当前库。
    if st.session_state.get("dc_last_file") != file_id:
        st.session_state["dc_last_file"] = file_id
        st.session_state["dc_confirm"] = False

    try:
        preview = dt.preview_bundle(raw)
    except ValueError as exc:
        notify_error("读取压缩包", str(exc))
        return

    st.success(f"校验通过：{preview['exported_at']} 导出")
    st.markdown(f"包内数据：{_count_text(preview['tables'])} · 共 {preview['total']} 条")
    mode_label = st.radio("导入方式", list(MODE_CN.values()), key="dc_mode")
    mode = next(key for key, label in MODE_CN.items() if label == mode_label)
    if mode == "replace":
        st.warning("覆盖导入会清空当前数据库的全部业务数据，再写入包内数据。")
    else:
        st.info("合并导入只补入当前不存在的记录，已有记录不会被修改。")

    st.checkbox("我确认将备份数据写入当前数据库", key="dc_confirm")
    if st.button("确认导入", type="primary", key="dc_import"):
        if not st.session_state.get("dc_confirm"):
            st.warning("请先勾选确认，再执行导入。")
            return
        try:
            result = dt.import_bundle(raw, mode=mode)
        except Exception as exc:
            notify_error("导入", str(exc))
            return
        # 不能直接改 dc_confirm：本轮 checkbox 已实例化，赋值会触发 Streamlit 错误。
        st.session_state["dc_reset_confirm"] = True
        notify_success("导入", f"新增 {result['total_inserted']} 条记录（{MODE_CN[mode]}）")
        st.rerun()


def data_center_page() -> None:
    inject_css()  # 单页直跑（AppTest）也能拿到全局样式
    st.title("数据管理")
    st.caption("把本地真实数据导出为压缩包，再到云端上传导入。")

    if ca.detect_mode() == "cloud":
        st.success("云端账号模式：数据会自动保存到你的 GitHub 私有仓库，重新部署后登录即可恢复。")
        if st.button("立即同步到云端", key="dc_sync_now", use_container_width=True):
            try:
                changed = cs.push_now()
                if changed:
                    notify_success("同步", "数据已保存到云端")
                else:
                    st.info("数据没有变化，无需同步。")
            except cs.SyncError as exc:
                notify_error("同步", str(exc))
    else:
        st.info(
            "本地模式：数据保存在本机 SQLite 文件。云端版本请登录账号后使用，"
            "数据会自动保存到你的 GitHub 私有仓库。"
        )
    _render_export()
    st.divider()
    _render_import()
    st.divider()
    with st.expander("隐私与安全说明"):
        st.markdown(
            "- 备份包只含任务、课程/日程、对话、学习记录、计时器和偏好设置。\n"
            "- 不包含 API Key、`.env`、`secrets.toml` 或任何密钥文件。\n"
            "- 对话记录属于个人隐私，请勿公开发布备份包。\n"
            "- 导入前会校验文件结构与 SHA256；校验失败时不会写入任何数据。\n"
            "- 写入使用事务，中途失败会整体回滚，不会留下半截数据。"
        )
