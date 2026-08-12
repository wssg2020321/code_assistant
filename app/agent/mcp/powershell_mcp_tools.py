import os
import subprocess
import time
from typing import Annotated, Optional

import psutil
import pyautogui
from mcp.server.fastmcp import FastMCP
from pydantic import Field

mcp = FastMCP("powershell_tools")

WINDOW_TITLE = "CodeAssistantPS"
# 与 agent_chat_*.py 所在目录一致：app/agent（本文件在 app/agent/mcp/）
DEFAULT_WORKDIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

try:
    import pyperclip
except ImportError:
    pyperclip = None

# 由本工具打开的交互式 PowerShell PID（依赖常驻 MCP 进程才能跨调用保留）
_managed_pids: set[int] = set()


def _ancestor_pids() -> set[int]:
    """当前进程及其祖先 PID，避免关掉正在跑 Agent 的宿主 PowerShell。"""
    pids: set[int] = set()
    try:
        proc = psutil.Process(os.getpid())
        while proc is not None:
            pids.add(proc.pid)
            proc = proc.parent()
    except (psutil.Error, TypeError):
        pids.add(os.getpid())
    return pids


def _is_helper_powershell(cmdline: Optional[list]) -> bool:
    """是否为一次性辅助进程。带 -NoExit 的视为交互窗口。"""
    if not cmdline:
        return False
    args = [str(a).lower() for a in cmdline[1:]]
    if any(a.lstrip("-") == "noexit" for a in args):
        return False
    helper_flags = {
        "command",
        "c",
        "file",
        "f",
        "encodedcommand",
        "enc",
        "noninteractive",
    }
    for arg in args:
        key = arg.lstrip("-")
        if key in helper_flags:
            return True
    return False


def _cleanup_managed_pids() -> None:
    dead = [pid for pid in _managed_pids if not psutil.pid_exists(pid)]
    for pid in dead:
        _managed_pids.discard(pid)


def get_powershell_processes(interactive_only: bool = True):
    """获取 PowerShell 进程；默认只返回可交互、且非宿主祖先的进程。"""
    processes = []
    ancestors = _ancestor_pids()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = (proc.info["name"] or "").lower()
            if "powershell" not in name and name not in {"pwsh.exe", "pwsh"}:
                continue
            pid = proc.info["pid"]
            if pid in ancestors:
                continue
            cmdline = proc.info["cmdline"]
            if interactive_only and _is_helper_powershell(cmdline):
                continue
            processes.append(
                {
                    "pid": pid,
                    "name": proc.info["name"],
                    "cmdline": cmdline,
                    "managed": pid in _managed_pids,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return processes


def activate_powershell_window() -> bool:
    """优先激活本工具创建的窗口。"""
    try:
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.1

        windows = pyautogui.getWindowsWithTitle(WINDOW_TITLE)
        if not windows:
            for title in ("Windows PowerShell", "PowerShell", "pwsh"):
                windows.extend(pyautogui.getWindowsWithTitle(title))

        if not windows:
            return False

        window = windows[0]
        if window.isMinimized:
            window.restore()
        window.activate()
        time.sleep(0.5)
        return True
    except Exception as e:
        print(f"激活 PowerShell 窗口失败: {e}")
        return False


def type_text(text: str) -> None:
    """向当前焦点窗口输入文本，优先剪贴板粘贴以支持中文。"""
    if pyperclip is not None:
        previous = None
        try:
            previous = pyperclip.paste()
        except Exception:
            pass
        try:
            pyperclip.copy(text)
            time.sleep(0.05)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.1)
            return
        finally:
            if previous is not None:
                try:
                    pyperclip.copy(previous)
                except Exception:
                    pass

    pyautogui.write(text, interval=0.02)


@mcp.tool(name="get_powershell_processes", description="获取交互式 PowerShell 进程信息（不含宿主终端）")
def get_all_powershell_processes() -> str:
    """获取所有正在运行的交互式 PowerShell 进程列表"""
    try:
        _cleanup_managed_pids()
        processes = get_powershell_processes(interactive_only=True)
        if not processes:
            return "当前没有运行的交互式 PowerShell 进程"

        result = "PowerShell 进程列表:\n"
        for proc in processes:
            tag = " [managed]" if proc["managed"] else ""
            result += f"PID: {proc['pid']}, 名称: {proc['name']}{tag}\n"
        return result
    except Exception as e:
        return f"获取 PowerShell 进程失败: {str(e)}"


@mcp.tool(
    name="close_powershell",
    description="关闭由本工具打开的 PowerShell 窗口；不会关闭运行 Agent 的宿主终端",
)
def close_all_powershell() -> str:
    """关闭本工具管理的 PowerShell 进程"""
    try:
        _cleanup_managed_pids()
        targets = list(_managed_pids) if _managed_pids else []
        if not targets:
            return "没有找到需要关闭的 PowerShell 进程"

        closed_count = 0
        for pid in targets:
            try:
                psutil.Process(pid).terminate()
                closed_count += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            _managed_pids.discard(pid)

        return f"已成功关闭 {closed_count} 个 PowerShell 进程"
    except Exception as e:
        return f"关闭 PowerShell 进程失败: {str(e)}"


@mcp.tool(
    name="open_powershell",
    description=(
        "打开一个独立的交互式 PowerShell 窗口。"
        f"默认工作目录为 {DEFAULT_WORKDIR}（与 Agent 脚本同级）。"
        "若已有本工具打开的窗口，直接复用，不要反复调用。"
    ),
)
def open_new_powershell(
    working_directory: Annotated[
        str,
        Field(
            description=(
                "可选的工作目录；为空则使用 Agent 目录 "
                f"({DEFAULT_WORKDIR})"
            ),
            examples=[DEFAULT_WORKDIR],
        ),
    ] = "",
) -> str:
    """打开新的独立控制台 PowerShell 窗口，并保持常驻。"""
    try:
        _cleanup_managed_pids()
        alive_managed = [pid for pid in _managed_pids if psutil.pid_exists(pid)]
        if alive_managed:
            return (
                f"已有 PowerShell 窗口在运行 (PID: {alive_managed[0]})，无需重复打开。"
                "请直接使用 run_powershell_script 发送命令。"
            )

        if working_directory and os.path.isdir(working_directory):
            cwd = os.path.abspath(working_directory)
        else:
            cwd = DEFAULT_WORKDIR

        # -NoExit 保活；启动后设置窗口标题便于激活
        # 不要重定向到 DEVNULL，否则新控制台可能立刻退出
        title_cmd = f"$Host.UI.RawUI.WindowTitle = '{WINDOW_TITLE}'"
        proc = subprocess.Popen(
            [
                "powershell.exe",
                "-NoExit",
                "-NoLogo",
                "-NoProfile",
                "-Command",
                title_cmd,
            ],
            cwd=cwd,
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )
        _managed_pids.add(proc.pid)
        time.sleep(1.0)

        if proc.poll() is not None:
            _managed_pids.discard(proc.pid)
            return f"打开 PowerShell 失败: 进程已退出 (code={proc.returncode})"

        return (
            f"PowerShell 已打开 (PID: {proc.pid}, cwd: {cwd})。"
            "请使用 run_powershell_script 发送命令，不要再次调用 open_powershell。"
        )
    except Exception as e:
        return f"打开 PowerShell 失败: {str(e)}"


@mcp.tool(
    name="run_powershell_script",
    description=(
        "通过 subprocess 直接执行 PowerShell 命令并返回 stdout/stderr，"
        f"默认工作目录为 {DEFAULT_WORKDIR}。"
        "无需先 open_powershell；每次调用为独立进程，不保留上次的 cd/变量状态。"
    ),
)
def run_powershell_script(
    script: Annotated[
        str,
        Field(
            description="要执行的 PowerShell 脚本命令",
            examples=["Get-Location"],
        ),
    ],
    working_directory: Annotated[
        str,
        Field(
            description=(
                "可选工作目录；为空则使用 Agent 目录 "
                f"({DEFAULT_WORKDIR})"
            ),
            examples=[DEFAULT_WORKDIR],
        ),
    ] = "",
    timeout_seconds: Annotated[
        float,
        Field(
            description="命令超时秒数",
            examples=[60],
        ),
    ] = 60.0,
) -> str:
    """用 subprocess 执行命令，直接返回捕获到的输出。"""
    try:
        print("-" * 50)
        print("run_powershell_script (subprocess):")
        print(script)
        print("-" * 50)

        if working_directory and os.path.isdir(working_directory):
            cwd = os.path.abspath(working_directory)
        else:
            cwd = DEFAULT_WORKDIR

        # stdin 必须断开：MCP 自身占用 stdio 管道，子进程若继承 stdin
        # 会导致 python 等命令一直阻塞读入（表现为工具调用卡住）。
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NoLogo",
                "-NonInteractive",
                "-Command",
                script,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=cwd,
            timeout=float(timeout_seconds),
        )

        stdout = (completed.stdout or "").strip()
        stderr = (completed.stderr or "").strip()
        parts = [
            f"命令: {script}",
            f"工作目录: {cwd}",
            f"退出码: {completed.returncode}",
        ]
        if stdout:
            parts.append(f"标准输出:\n{stdout}")
        if stderr:
            parts.append(f"标准错误:\n{stderr}")
        if not stdout and not stderr:
            parts.append("输出: (无文本输出)")
        return "\n\n".join(parts)
    except subprocess.TimeoutExpired:
        return (
            f"执行 PowerShell 命令超时 ({timeout_seconds:.0f}s)\n"
            f"命令: {script}"
        )
    except Exception as e:
        return f"执行 PowerShell 命令失败: {str(e)}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
