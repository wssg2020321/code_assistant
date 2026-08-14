"""Code Assistant 统一启动入口。

调试时直接运行本文件（或 VS Code / PyCharm 启动 main.py）。
默认使用 MongoDB checkpointer；可用 --backend 切换。
"""

from __future__ import annotations

import argparse
import asyncio


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Code Assistant")
    parser.add_argument(
        "--backend",
        choices=("mongodb", "redis", "file"),
        default="mongodb",
        help="对话检查点后端（默认 mongodb）",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    from app.agent.entrypoints.chat import run_agent

    asyncio.run(run_agent(args.backend))


if __name__ == "__main__":
    main()
