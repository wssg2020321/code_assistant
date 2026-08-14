"""PowerShell 交互窗口 MCP 工具（基于 psutil + pyautogui + 少量 Win32 ctypes）。

窗口 ID 使用 Win32 HWND（十进制字符串）。执行结果通过临时文件回传；
窗口全文通过 AttachConsole + ReadConsoleOutputCharacter 读取。

依赖 Agent 侧 powershell_mcp_session() 保持 stdio session 常驻，
否则进程内 _managed 状态会随 MCP 重启丢失，已打开窗口也可能被 Job 杀掉。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import tempfile
import time
import uuid
from ctypes import wintypes
from typing import Annotated, Optional

import psutil
import pyautogui
from mcp.server.fastmcp import FastMCP
from pydantic import Field

try:
    import pygetwindow as gw
except ImportError:
    gw = None  # type: ignore

try:
    import pyperclip
except ImportError:
    pyperclip = None

mcp = FastMCP("powershell_tools")

WINDOW_TITLE_PREFIX = "CodeAssistantPS"
DEFAULT_WORKDIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# hwnd(str) -> pid
_managed: dict[str, int] = {}
# run_id -> {out, done, user_ps1, wrap_ps1, window_id, created_at}
_runs: dict[str, dict] = {}

# Win32
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

STD_OUTPUT_HANDLE = wintypes.DWORD(-11)
ATTACH_PARENT_PROCESS = wintypes.DWORD(0xFFFFFFFF)


class COORD(ctypes.Structure):
    _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]


class SMALL_RECT(ctypes.Structure):
    _fields_ = [
        ("Left", wintypes.SHORT),
        ("Top", wintypes.SHORT),
        ("Right", wintypes.SHORT),
        ("Bottom", wintypes.SHORT),
    ]


class CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", COORD),
        ("dwCursorPosition", COORD),
        ("wAttributes", wintypes.WORD),
        ("srWindow", SMALL_RECT),
        ("dwMaximumWindowSize", COORD),
    ]


kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
kernel32.GetStdHandle.restype = wintypes.HANDLE
kernel32.AttachConsole.argtypes = [wintypes.DWORD]
kernel32.AttachConsole.restype = wintypes.BOOL
kernel32.FreeConsole.argtypes = []
kernel32.FreeConsole.restype = wintypes.BOOL
kernel32.GetConsoleScreenBufferInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(CONSOLE_SCREEN_BUFFER_INFO),
]
kernel32.GetConsoleScreenBufferInfo.restype = wintypes.BOOL
kernel32.ReadConsoleOutputCharacterW.argtypes = [
    wintypes.HANDLE,
    wintypes.LPWSTR,
    wintypes.DWORD,
    COORD,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.ReadConsoleOutputCharacterW.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD


def _ancestor_pids() -> set[int]:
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
        if arg.lstrip("-") in helper_flags:
            return True
    return False


def _cleanup_managed() -> None:
    dead = [hid for hid, pid in _managed.items() if not psutil.pid_exists(pid)]
    for hid in dead:
        _managed.pop(hid, None)


def _hwnd_to_pid(hwnd: int) -> Optional[int]:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value) if pid.value else None


def _find_window_by_hwnd(hwnd: int):
    if gw is None:
        windows = []
        for title in (WINDOW_TITLE_PREFIX, "Windows PowerShell", "PowerShell", "pwsh"):
            windows.extend(pyautogui.getWindowsWithTitle(title))
    else:
        windows = list(gw.getAllWindows())
    for win in windows:
        try:
            if int(getattr(win, "_hWnd", 0)) == hwnd:
                return win
        except Exception:
            continue
    return None


def _find_hwnd_for_pid(pid: int, title_hint: str = WINDOW_TITLE_PREFIX) -> Optional[int]:
    """按唯一标题优先查找 HWND。

    注意：现代 Windows 上控制台 HWND 常属于 conhost.exe，不一定等于 powershell PID，
    因此不能只靠 GetWindowThreadProcessId == pid。
    """
    deadline = time.time() + 5.0
    while time.time() < deadline:
        # 1) 精确/前缀标题
        for title_key in ((title_hint,) if title_hint else ()) + (
            WINDOW_TITLE_PREFIX,
            "Windows PowerShell",
            "PowerShell",
            "pwsh",
        ):
            try:
                wins = pyautogui.getWindowsWithTitle(title_key)
            except Exception:
                wins = []
            for win in wins:
                try:
                    title = getattr(win, "title", None) or ""
                    if title_hint and title_hint not in title and title_key == WINDOW_TITLE_PREFIX:
                        # 通用前缀扫描时要求包含我们的前缀
                        if WINDOW_TITLE_PREFIX not in title:
                            continue
                    if title_hint and title_key == title_hint and title_hint not in title:
                        continue
                    hwnd = int(getattr(win, "_hWnd", 0))
                    if hwnd:
                        # 若标题唯一匹配 title_hint，直接采用
                        if title_hint and title_hint in title:
                            return hwnd
                except Exception:
                    continue
        time.sleep(0.2)
    return None


def _pid_for_display(hwnd: int) -> Optional[int]:
    """展示用 PID：优先托管表，否则窗口线程 PID。"""
    hid = str(hwnd)
    if hid in _managed:
        return _managed[hid]
    return _hwnd_to_pid(hwnd)


def _activate_hwnd(hwnd: int) -> bool:
    win = _find_window_by_hwnd(hwnd)
    if win is None:
        return False
    try:
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.05
        if getattr(win, "isMinimized", False):
            win.restore()
        win.activate()
        time.sleep(0.4)
        return True
    except Exception as e:
        print(f"激活窗口失败 hwnd={hwnd}: {e}")
        return False


def _type_text(text: str) -> None:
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


def _resolve_window_id(window_id: str) -> tuple[Optional[str], Optional[int], str]:
    """返回 (hwnd_str, pid, error)。window_id 为空时使用唯一托管窗口。"""
    _cleanup_managed()
    if window_id and window_id.strip():
        hid = window_id.strip()
        try:
            hwnd = int(hid)
        except ValueError:
            return None, None, f"无效 window_id: {window_id}"
        pid = _managed.get(hid) or _hwnd_to_pid(hwnd)
        if not pid or not psutil.pid_exists(pid):
            return None, None, f"窗口不存在或进程已退出: window_id={hid}"
        return hid, int(pid), ""
    if len(_managed) == 1:
        hid, pid = next(iter(_managed.items()))
        return hid, pid, ""
    if not _managed:
        return None, None, "没有托管的 PowerShell 窗口，请先 open_powershell 或传入 window_id"
    return None, None, f"存在多个托管窗口，请指定 window_id: {list(_managed.keys())}"


def _prepare_run_files(script: str) -> dict:
    run_id = uuid.uuid4().hex
    tmp = tempfile.gettempdir()
    user_ps1 = os.path.join(tmp, f"ca_ps_user_{run_id}.ps1")
    wrap_ps1 = os.path.join(tmp, f"ca_ps_wrap_{run_id}.ps1")
    out_file = os.path.join(tmp, f"ca_ps_out_{run_id}.txt")
    done_file = os.path.join(tmp, f"ca_ps_done_{run_id}.txt")

    with open(user_ps1, "w", encoding="utf-8") as f:
        f.write(script)

    def esc(path: str) -> str:
        return path.replace("'", "''")

    wrapper = f"""$ErrorActionPreference = 'Continue'
$outFile = '{esc(out_file)}'
$doneFile = '{esc(done_file)}'
$userScript = '{esc(user_ps1)}'
try {{
    $width = 120
    try {{
        $width = [Math]::Max(80, $Host.UI.RawUI.BufferSize.Width - 1)
    }} catch {{ }}
    $result = & {{ . $userScript }} *>&1 | Out-String -Width $width
}} catch {{
    $result = $_ | Out-String -Width 120
}}
if ([string]::IsNullOrEmpty($result)) {{
    $result = '(命令已执行，无文本输出)'
}} else {{
    # 去掉行尾空白，避免宽格式在控制台换行后出现大片空行
    $result = (($result -split \"`r?`n\") | ForEach-Object {{ $_.TrimEnd() }}) -join [Environment]::NewLine
    $result = $result.Trim()
}}
# 同步打印到交互窗口，同时写入结果文件供 get_script_result 读取
Write-Host $result
[System.IO.File]::WriteAllText($outFile, $result, [System.Text.UTF8Encoding]::new($false))
[System.IO.File]::WriteAllText($doneFile, 'done', [System.Text.UTF8Encoding]::new($false))
"""
    with open(wrap_ps1, "w", encoding="utf-8") as f:
        f.write(wrapper)

    return {
        "run_id": run_id,
        "user_ps1": user_ps1,
        "wrap_ps1": wrap_ps1,
        "out": out_file,
        "done": done_file,
        "created_at": time.time(),
    }


def _cleanup_run_files(meta: dict) -> None:
    for key in ("user_ps1", "wrap_ps1", "out", "done"):
        path = meta.get(key)
        if not path:
            continue
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


def _read_console_by_pid(pid: int) -> str:
    """附着到目标控制台并读取屏缓冲文本。"""
    # 先脱离当前控制台（若有）
    kernel32.FreeConsole()
    if not kernel32.AttachConsole(wintypes.DWORD(pid)):
        err = ctypes.get_last_error()
        return f"AttachConsole 失败 (pid={pid}, winerr={err})。目标可能不是控制台进程或权限不足。"

    try:
        h_out = kernel32.GetStdHandle(STD_OUTPUT_HANDLE)
        if not h_out or h_out == wintypes.HANDLE(-1).value:
            return "GetStdHandle(STD_OUTPUT_HANDLE) 失败"

        info = CONSOLE_SCREEN_BUFFER_INFO()
        if not kernel32.GetConsoleScreenBufferInfo(h_out, ctypes.byref(info)):
            err = ctypes.get_last_error()
            return f"GetConsoleScreenBufferInfo 失败 (winerr={err})"

        cols = int(info.dwSize.X)
        rows = int(info.dwSize.Y)
        # 限制读取量，避免超大缓冲
        max_chars = min(cols * rows, cols * 200)
        if max_chars <= 0:
            return "(空控制台缓冲)"

        buf = ctypes.create_unicode_buffer(max_chars + 1)
        read_count = wintypes.DWORD(0)
        origin = COORD(0, 0)
        if not kernel32.ReadConsoleOutputCharacterW(
            h_out, buf, max_chars, origin, ctypes.byref(read_count)
        ):
            err = ctypes.get_last_error()
            return f"ReadConsoleOutputCharacterW 失败 (winerr={err})"

        raw = buf.value[: int(read_count.value)]
        lines = []
        for i in range(0, len(raw), cols):
            lines.append(raw[i : i + cols].rstrip())
        # 去掉尾部空行
        while lines and not lines[-1].strip():
            lines.pop()
        text = "\n".join(lines).strip()
        return text or "(控制台无明显文本)"
    finally:
        kernel32.FreeConsole()


@mcp.tool(
    name="list_powershell_windows",
    description=(
        "列出当前可见的交互式 PowerShell/pwsh 窗口。"
        "返回每行: window_id(HWND), pid, title, managed。"
        "不含宿主 Agent 祖先进程、也不含 -Command/-File 一次性辅助进程。"
    ),
)
def list_powershell_windows() -> str:
    """列出交互式 PowerShell 窗口（HWND / PID / 标题）。"""
    try:
        _cleanup_managed()
        ancestors = _ancestor_pids()
        lines = ["PowerShell 窗口列表:"]
        found = False

        windows = []
        if gw is not None:
            windows = list(gw.getAllWindows())
        else:
            for title in (WINDOW_TITLE_PREFIX, "Windows PowerShell", "PowerShell", "pwsh"):
                windows.extend(pyautogui.getWindowsWithTitle(title))

        seen_hwnd: set[int] = set()
        for win in windows:
            try:
                title = (getattr(win, "title", None) or "").strip()
                if not title:
                    continue
                low = title.lower()
                is_ours = WINDOW_TITLE_PREFIX.lower() in low
                is_console = (
                    low.startswith("windows powershell")
                    or low.startswith("administrator: windows powershell")
                    or low.startswith("powershell")
                    or low.startswith("pwsh")
                    or "powershell" == low
                )
                if not is_ours and not is_console:
                    continue
                hwnd = int(getattr(win, "_hWnd", 0))
                if not hwnd or hwnd in seen_hwnd:
                    continue
                seen_hwnd.add(hwnd)
                pid = _pid_for_display(hwnd)
                if pid and pid in ancestors:
                    continue
                # 若能拿到进程命令行，过滤一次性 -Command 辅助进程（非 -NoExit）
                if pid:
                    try:
                        proc = psutil.Process(pid)
                        pname = (proc.name() or "").lower()
                        if "conhost" not in pname and "powershell" not in pname and pname not in {
                            "pwsh.exe",
                            "pwsh",
                        }:
                            # 窗口 PID 既不是 PS 也不是 conhost，跳过
                            if not is_ours:
                                continue
                        if "powershell" in pname or pname in {"pwsh.exe", "pwsh"}:
                            if _is_helper_powershell(proc.cmdline()):
                                continue
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                hid = str(hwnd)
                tag = " [managed]" if hid in _managed else ""
                lines.append(
                    f"window_id={hid}, pid={pid if pid else '?'}, title={title}{tag}"
                )
                found = True
            except Exception:
                continue

        if not found:
            return "当前没有发现交互式 PowerShell 窗口"
        return "\n".join(lines)
    except Exception as e:
        return f"列出 PowerShell 窗口失败: {e}"


@mcp.tool(
    name="open_powershell",
    description=(
        "打开一个独立的交互式 PowerShell 控制台窗口（CREATE_NEW_CONSOLE + -NoExit）。"
        f"默认工作目录为 {DEFAULT_WORKDIR}。"
        "返回 window_id(HWND)、pid、cwd。后续发脚本请使用该 window_id。"
    ),
)
def open_powershell(
    working_directory: Annotated[
        str,
        Field(
            description=f"可选工作目录；为空则使用 {DEFAULT_WORKDIR}",
            examples=[DEFAULT_WORKDIR],
        ),
    ] = "",
) -> str:
    """打开 PowerShell 窗口并返回 window_id / pid。"""
    try:
        _cleanup_managed()
        cwd = (
            os.path.abspath(working_directory)
            if working_directory and os.path.isdir(working_directory)
            else DEFAULT_WORKDIR
        )
        title = f"{WINDOW_TITLE_PREFIX}-{uuid.uuid4().hex[:8]}"
        title_cmd = f"$Host.UI.RawUI.WindowTitle = '{title}'"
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
        time.sleep(1.0)
        if proc.poll() is not None:
            return f"打开 PowerShell 失败: 进程已退出 (code={proc.returncode})"

        hwnd = _find_hwnd_for_pid(proc.pid, title_hint=title)
        if hwnd is None:
            # 仍记录 pid，便于 close；window_id 暂用 pid 占位不理想，再扫一次通用标题
            hwnd = _find_hwnd_for_pid(proc.pid, title_hint=WINDOW_TITLE_PREFIX)
        if hwnd is None:
            _managed[f"pid:{proc.pid}"] = proc.pid
            return (
                f"PowerShell 已打开但未解析到 HWND (pid={proc.pid}, cwd={cwd})。"
                "请调用 list_powershell_windows 获取 window_id。"
            )

        hid = str(hwnd)
        _managed[hid] = proc.pid
        return (
            f"PowerShell 已打开。\n"
            f"window_id={hid}\n"
            f"pid={proc.pid}\n"
            f"cwd={cwd}\n"
            f"title={title}"
        )
    except Exception as e:
        return f"打开 PowerShell 失败: {e}"


@mcp.tool(
    name="close_powershell",
    description=(
        "关闭 PowerShell 窗口。传入 window_id(HWND) 关闭指定窗口；"
        "为空则关闭本工具托管的全部窗口。不会关闭 Agent 宿主终端。"
    ),
)
def close_powershell(
    window_id: Annotated[
        str,
        Field(
            description="要关闭的窗口 HWND；为空则关闭全部托管窗口",
            examples=["123456"],
        ),
    ] = "",
) -> str:
    """按 window_id 或批量关闭托管 PowerShell。"""
    try:
        _cleanup_managed()
        ancestors = _ancestor_pids()
        targets: list[tuple[str, int]] = []

        if window_id and window_id.strip():
            hid, pid, err = _resolve_window_id(window_id)
            if err:
                return err
            assert hid is not None and pid is not None
            targets.append((hid, pid))
        else:
            if not _managed:
                return "没有需要关闭的托管 PowerShell 窗口"
            targets = list(_managed.items())

        closed = 0
        for hid, pid in targets:
            if pid in ancestors:
                continue
            try:
                psutil.Process(pid).terminate()
                closed += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            _managed.pop(hid, None)
            # 兼容 pid: 占位
            _managed.pop(f"pid:{pid}", None)

        return f"已关闭 {closed} 个 PowerShell 窗口"
    except Exception as e:
        return f"关闭 PowerShell 失败: {e}"


@mcp.tool(
    name="run_powershell_script",
    description=(
        "向指定 PowerShell 窗口发送脚本并回车执行（不在此等待输出）。"
        "脚本经包装后写入临时结果文件；请用返回的 run_id 调用 get_script_result 取结果。"
        "window_id 为空且仅有一个托管窗口时自动使用该窗口。"
    ),
)
def run_powershell_script(
    script: Annotated[
        str,
        Field(
            description="要在窗口中执行的 PowerShell 脚本",
            examples=["Get-Location"],
        ),
    ],
    window_id: Annotated[
        str,
        Field(
            description="目标窗口 HWND；为空则使用唯一托管窗口",
            examples=["123456"],
        ),
    ] = "",
) -> str:
    """向窗口发送包装脚本并返回 run_id。"""
    try:
        hid, pid, err = _resolve_window_id(window_id)
        if err:
            return err
        assert hid is not None and pid is not None

        try:
            hwnd_int = int(hid)
        except ValueError:
            return f"无效 window_id: {hid}"

        if not _activate_hwnd(hwnd_int):
            return f"无法激活窗口 window_id={hid}，请确认窗口仍打开"

        meta = _prepare_run_files(script)
        meta["window_id"] = hid
        meta["pid"] = pid
        _runs[meta["run_id"]] = meta

        pyautogui.press("escape")
        time.sleep(0.1)
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.05)
        pyautogui.press("backspace")
        time.sleep(0.1)

        invoke = f"& '{meta['wrap_ps1']}'"
        _type_text(invoke)
        time.sleep(0.2)
        pyautogui.press("enter")

        return (
            f"脚本已发送到窗口。\n"
            f"run_id={meta['run_id']}\n"
            f"window_id={hid}\n"
            f"pid={pid}\n"
            f"请调用 get_script_result 并传入该 run_id 获取输出。"
        )
    except Exception as e:
        return f"发送脚本失败: {e}"


@mcp.tool(
    name="get_script_result",
    description=(
        "根据 run_id 读取 run_powershell_script 产生的执行结果。"
        "会等待 done 标记文件出现（最长 timeout_seconds），成功后清理临时文件。"
    ),
)
def get_script_result(
    run_id: Annotated[
        str,
        Field(
            description="run_powershell_script 返回的 run_id",
            examples=["a1b2c3d4e5f6"],
        ),
    ],
    timeout_seconds: Annotated[
        float,
        Field(
            description="等待结果的最长时间（秒）",
            examples=[60],
        ),
    ] = 60.0,
) -> str:
    """轮询并返回指定 run_id 的脚本输出。"""
    try:
        meta = _runs.get(run_id)
        if not meta:
            # 尝试从约定路径恢复（进程内字典丢失时）
            tmp = tempfile.gettempdir()
            out_file = os.path.join(tmp, f"ca_ps_out_{run_id}.txt")
            done_file = os.path.join(tmp, f"ca_ps_done_{run_id}.txt")
            meta = {
                "run_id": run_id,
                "out": out_file,
                "done": done_file,
                "user_ps1": os.path.join(tmp, f"ca_ps_user_{run_id}.ps1"),
                "wrap_ps1": os.path.join(tmp, f"ca_ps_wrap_{run_id}.ps1"),
            }

        out_file = meta["out"]
        done_file = meta["done"]
        deadline = time.time() + float(timeout_seconds)
        while time.time() < deadline:
            if os.path.exists(done_file) and os.path.exists(out_file):
                time.sleep(0.05)
                with open(out_file, "r", encoding="utf-8", errors="replace") as f:
                    output = f.read().strip()
                _cleanup_run_files(meta)
                _runs.pop(run_id, None)
                return f"run_id={run_id}\n\n执行结果:\n{output}"
            time.sleep(0.2)

        partial = ""
        if os.path.exists(out_file):
            with open(out_file, "r", encoding="utf-8", errors="replace") as f:
                partial = f.read().strip()
        if partial:
            return (
                f"run_id={run_id}\n等待超时 ({timeout_seconds:.0f}s)，以下为已捕获输出:\n"
                f"{partial}"
            )
        return f"run_id={run_id}\n等待超时 ({timeout_seconds:.0f}s)，未捕获到输出"
    except Exception as e:
        return f"获取脚本结果失败: {e}"


@mcp.tool(
    name="get_powershell_window_content",
    description=(
        "根据 window_id(HWND) 读取该 PowerShell 控制台屏缓冲中的文本内容。"
        "实现：AttachConsole(pid) + ReadConsoleOutputCharacterW。"
        "window_id 为空且仅有一个托管窗口时自动使用该窗口。"
    ),
)
def get_powershell_window_content(
    window_id: Annotated[
        str,
        Field(
            description="目标窗口 HWND；为空则使用唯一托管窗口",
            examples=["123456"],
        ),
    ] = "",
) -> str:
    """读取指定窗口的控制台缓冲文本。"""
    try:
        hid, pid, err = _resolve_window_id(window_id)
        if err:
            return err
        assert hid is not None and pid is not None
        text = _read_console_by_pid(pid)
        return f"window_id={hid}\npid={pid}\n\n窗口内容:\n{text}"
    except Exception as e:
        return f"读取窗口内容失败: {e}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
