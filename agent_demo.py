"""CampusMate 单 Agent 命令行演示。

用法：
    python agent_demo.py                    # 交互模式
    python agent_demo.py "帮我安排周五学习"  # 单次需求

演示会把六步执行过程逐条打印，写操作会暂停等待用户确认。
默认 Mock 模式（无需 API Key）；配置 .env 后可切真实大模型。
"""

from __future__ import annotations

import sys

from agent.agent import Agent
from agent.llm import build_llm


def _print_trace(trace: list[dict]) -> None:
    for item in trace:
        phase = item.get("phase")
        if phase == "plan":
            print(f"  [计划] {item['thought']}")
        elif phase == "call":
            result = item.get("result") or {}
            flag = "成功" if result.get("ok") else "失败"
            print(f"  [调用] {item['tool']} {item.get('args', {})} → {flag}：{result.get('message') or result.get('error', '')}")
        elif phase == "confirm_pending":
            print(f"  [待确认] {item['tool']} {item.get('args', {})}")
        elif phase == "final":
            print("  [输出] 生成最终回答")


def _run_once(agent: Agent, text: str) -> None:
    print("=" * 60)
    print("需求：", text)
    print("=" * 60)
    result = agent.run(text)
    print("\n--- 六步执行轨迹 ---")
    _print_trace(result.trace)

    # 写操作确认循环
    shown = len(result.trace)
    while result.status == "need_confirm":
        print("\n" + "-" * 60)
        print("⚠ 写操作需要确认")
        print(result.confirm_text)
        reply = input("请输入（确认 / 取消）：").strip()
        result = agent.resume(reply)
        # 只打印本次新增的轨迹，避免重复
        if len(result.trace) > shown:
            print("\n--- 继续执行轨迹 ---")
            _print_trace(result.trace[shown:])
            shown = len(result.trace)

    print("\n--- 最终回答 ---")
    print(result.answer)
    print()


def main() -> None:
    llm = build_llm()
    mode = getattr(llm, "mode", "base")
    print("CampusMate Agent 演示（模式：" + ("Mock 离线" if mode == "mock" else "真实 API") + "）")
    print("输入 'quit' 退出。\n")

    agent = Agent(llm=llm)
    if len(sys.argv) > 1:
        _run_once(agent, " ".join(sys.argv[1:]))
        return

    while True:
        try:
            text = input("请输入需求：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见！")
            break
        if text.lower() in ("quit", "exit", "q"):
            print("再见！")
            break
        if not text:
            continue
        # 每轮新建 Agent，避免上下文串台
        agent = Agent(llm=llm)
        _run_once(agent, text)


if __name__ == "__main__":
    main()
