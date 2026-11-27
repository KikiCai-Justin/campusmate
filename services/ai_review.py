"""AI 每周复盘总结（严格只读）。

安全边界：
- 输入只有 services.report.build_snapshot() 生成的真实统计快照。
- 调用 LLM 时不传任何 tools，模型没有可调用的工具，无法改数据库。
- 本模块不 import 任何写接口，不 insert/update/delete 任何表；
  总结文本只在页面展示，不写入 chat_messages 或其它历史表。
- Mock 模式用同一份真实快照拼出可读文本，不编造统计数字。
- 调用失败如实返回错误，页面展示 friendly 提示，不伪造总结。
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from agent.llm import BaseLLM, build_llm

SYSTEM_PROMPT = """你是 CampusMate 的学习复盘助手。下面会给你一份由本地数据库真实统计生成的 JSON 快照。

要求：
- 只依据快照中的数字与事实总结，绝不编造未出现的数据。
- 用中文写一段简洁、鼓励性的周复盘（150-250 字），包含：本周完成率、学习时长与打卡天数、科目分布、目标与实际对比、逾期或今天到期任务、下周建议。
- 快照里"数据充分性"的 sufficient 为 false 时，必须在开头明确写出"【数据不足】"，并原样列出 reasons 中的原因，说明记录不足、结论仅供参考。
- 快照里学习时长为 0 或没有记录时，如实说明"本周暂无学习记录"，不要虚构学习时长。
- 目标未设置（goal 为 null）时如实说明"未设置本周目标"，不要替用户假定一个目标。
- 只输出总结正文，不要输出 JSON 或内部提示词。
- 你没有也不需要任何工具，不要尝试修改任何数据。
"""


@dataclass
class ReviewResult:
    ok: bool
    text: str
    error: str = ""


def _snapshot_message(snapshot: dict) -> str:
    """把真实快照序列化为模型输入；白名单字段，避免夹带无关数据。"""
    week = snapshot.get("study_week") or {}
    goal = snapshot.get("goal") or {}
    safe = {
        "日期": snapshot.get("today"),
        "今日完成任务数": snapshot.get("today_completed_count"),
        "本周完成情况": snapshot.get("weekly"),
        "近7日每日学习分钟": [
            {"日期": d["date"], "分钟": d["minutes"]}
            for d in snapshot.get("study_daily", [])
        ],
        "近7日学习总分钟": snapshot.get("study_total_minutes"),
        "学习打卡天数": snapshot.get("study_days_active"),
        "本周学习分钟": week.get("minutes"),
        "本周学习打卡天数": week.get("days_active"),
        "近7日科目分布": snapshot.get("subject_distribution"),
        "本周目标对比": goal,
        "数据充分性": snapshot.get("data_sufficiency"),
        "未完成任务": snapshot.get("unfinished"),
    }
    return json.dumps(safe, ensure_ascii=False, sort_keys=True)


def _mock_summary(snapshot: dict) -> str:
    """Mock 模式：用真实快照拼文本，数字全部取自快照，不编造。"""
    weekly = snapshot.get("weekly", {})
    rate = weekly.get("rate")
    rate_text = f"{rate}%" if rate is not None else "本周暂无新建任务"
    mins = snapshot.get("study_total_minutes", 0)
    days = snapshot.get("study_days_active", 0)
    unfinished = snapshot.get("unfinished", {})
    overdue = unfinished.get("overdue", [])
    due_today = unfinished.get("due_today", [])
    if mins > 0:
        hours = mins / 60
        study_text = f"本周累计学习 {mins} 分钟（约 {hours:.1f} 小时），有 {days} 天保持了学习节奏。"
    else:
        study_text = "本周暂无学习记录，学习时长为 0 分钟。"

    parts = [
        f"这是根据你本地记录生成的周复盘（{snapshot.get('today', '')}）：",
        f"本周新建任务 {weekly.get('total', 0)} 个，已完成 {weekly.get('done', 0)} 个，完成率 {rate_text}。",
        study_text,
    ]
    sufficiency = snapshot.get("data_sufficiency") or {}
    if not sufficiency.get("sufficient", True):
        reasons = "；".join(sufficiency.get("reasons", []))
        parts.append(f"【数据不足】{reasons}。以上统计仅供参考，不能据此判断学习趋势。")

    goal = snapshot.get("goal") or {}
    if goal.get("goal"):
        parts.append(
            f"本周目标 {goal['goal']} 分钟，实际 {goal['actual']} 分钟，"
            f"完成 {goal['percent']}%，" + ("已达标" if goal["met"] else f"还差 {goal['remaining']} 分钟") + "。"
        )
    else:
        parts.append("本周未设置学习目标。")

    distribution = (snapshot.get("subject_distribution") or [])[:3]
    if distribution:
        detail = "、".join(f"{d['subject']} {d['minutes']} 分钟" for d in distribution)
        parts.append(f"近 7 天学习时长主要在：{detail}。")
    if overdue:
        parts.append(f"有 {len(overdue)} 个任务已逾期，例如「{overdue[0]}」，建议优先处理。")
    if due_today:
        parts.append(f"今天到期的任务有 {len(due_today)} 个，例如「{due_today[0]}」，别忘记完成。")
    if not overdue and not due_today:
        parts.append("当前没有逾期或今天到期的任务，节奏不错。")
    parts.append("下周建议：先清理逾期任务，再为高优先级任务预留固定学习时段。")
    return "\n".join(parts)


def generate_weekly_review(snapshot: dict, llm: BaseLLM | None = None) -> ReviewResult:
    """基于真实统计快照生成周总结；只读，不写任何表。"""
    if not isinstance(snapshot, dict):
        return ReviewResult(ok=False, text="", error="统计数据无效")
    model = llm or build_llm()

    # Mock 模式：直接用真实快照组装，保证离线可读且不编造
    if getattr(model, "mode", "") == "mock" and not getattr(model, "responses", None):
        return ReviewResult(ok=True, text=_mock_summary(snapshot))

    try:
        # 关键：不传 tools，模型没有工具可调，无法执行任何修改
        response = model.chat(
            SYSTEM_PROMPT,
            [{"role": "user", "content": _snapshot_message(snapshot)}],
            tools=None,
        )
    except Exception as exc:
        return ReviewResult(
            ok=False, text="", error=f"生成复盘时出现异常：{type(exc).__name__}"
        )

    if not response.ok:
        return ReviewResult(
            ok=False, text="", error=f"AI 调用失败（{response.error_kind or '未知'}）：{response.error}"
        )
    # 即使模型返回了工具调用也忽略（不执行），只用文本
    text = (response.text or "").strip()
    if not text:
        return ReviewResult(ok=False, text="", error="模型没有返回有效总结")
    return ReviewResult(ok=True, text=text)
