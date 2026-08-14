---
name: powershell-mcp-stdio
description: >-
  Windows PowerShell MCP tools over langchain-mcp-adapters stdio: HWND window
  control (psutil/pyautogui), run_id result files with console Write-Host,
  AttachConsole screen read, flash-close / Job issues, Field(examples) schema.
  Use when wiring or debugging powershell_mcp_tools / powershell_mcp_session.
---

# PowerShell MCP over stdio

## Project wiring

- Session helper: `app/agent/tools/powershell_tools.py` → `powershell_mcp_session`
- MCP server: `app/agent/mcp/powershell_mcp_tools.py`
- Graph factory: `app/agent/graph.py` → `build_code_assistant_graph(tools=..., checkpointer=...)`
- Chat entry: root `main.py` → `app/agent/entrypoints/chat_mongodb.py`（`--backend redis|file` 可切换）
- Agent entry: wrap the chat loop with `async with powershell_mcp_session()`

## Tool surface (window-based)

| Tool | Behavior |
|------|----------|
| `list_powershell_windows` | List `window_id`(HWND) / pid / title; prefer `CodeAssistantPS*` titles |
| `open_powershell` | `CREATE_NEW_CONSOLE` + `-NoExit`; returns `window_id`, `pid`, `cwd` |
| `close_powershell` | Terminate by HWND / all managed; skip ancestor PIDs |
| `run_powershell_script` | Activate HWND, paste wrapped script, return `run_id` (do not wait) |
| `get_script_result` | Poll temp `done`/`out` by `run_id`, then cleanup |
| `get_powershell_window_content` | `AttachConsole(pid)` + `ReadConsoleOutputCharacterW` |

Default cwd: `app/agent` (parent of `mcp/`). Window title prefix: `CodeAssistantPS`.

## Persistent stdio session (required)

`client.get_tools()` starts a **new MCP process per tool call**. That drops
in-memory `_managed` / `_runs` and can kill console children via the Job object.

```python
async with powershell_mcp_session() as powershell_tools:
    agent = build_code_assistant_graph(
        tools=file_tools + powershell_tools,
        checkpointer=memory,
    )
```

## Opening an interactive window

```python
proc = subprocess.Popen(
    ["powershell.exe", "-NoExit", "-NoLogo", "-NoProfile", "-Command", title_cmd],
    cwd=DEFAULT_WORKDIR,
    creationflags=subprocess.CREATE_NEW_CONSOLE,
    # do NOT redirect stdin/stdout/stderr to DEVNULL — window will flash-exit
)
```

Resolve HWND by **unique window title** (not `GetWindowThreadProcessId == pid`).
On modern Windows the visible console HWND often belongs to `conhost.exe`.

## Script send + result capture

pyautogui cannot read stdout. Flow:

1. Write user script + wrapper `.ps1`
2. Paste `& 'wrap.ps1'` into the window and press Enter
3. Wrapper captures output, **prints it to the console**, writes `out` + `done`
4. Agent calls `get_script_result(run_id)` to read the file

### Wrapper must both display and capture

```powershell
$width = [Math]::Max(80, $Host.UI.RawUI.BufferSize.Width - 1)
$result = & { . $userScript } *>&1 | Out-String -Width $width
# Trim trailing spaces per line — Out-String with huge Width pads lines and
# causes the console to wrap into many apparent blank lines
$result = (($result -split "`r?`n") | ForEach-Object { $_.TrimEnd() }) -join [Environment]::NewLine
Write-Host $result   # show in the interactive window
# then WriteAllText out/done for get_script_result
```

Do **not** use `Out-String -Width 4096` (or similarly huge widths).

## Reading window content

ctypes: `FreeConsole` → `AttachConsole(managed_powershell_pid)` →
`GetConsoleScreenBufferInfo` → `ReadConsoleOutputCharacterW` → `FreeConsole`.

Use the **PowerShell process PID** stored in `_managed`, not conhost’s PID.

## Schema

```python
# BAD
Field(description="...", examples="Get-Location")

# GOOD
Field(description="...", examples=["Get-Location"])
```

## Pitfalls checklist

- [ ] Session kept open via `powershell_mcp_session()` for the whole Agent run
- [ ] Open: `CREATE_NEW_CONSOLE` + `-NoExit`, no DEVNULL redirects
- [ ] HWND looked up by title; list filters avoid matching unrelated apps
- [ ] `run_powershell_script` returns `run_id`; output via `get_script_result`
- [ ] Wrapper uses `Write-Host` so the window shows results
- [ ] Wrapper uses console-width `Out-String` + `TrimEnd` (no blank-line spam)
- [ ] `Field(examples=...)` is always a list
- [ ] Fresh Mongo/Redis `thread_id` after hung/incomplete tool_call checkpoints

## Verify quickly

```text
1. open_powershell → window_id + pid
2. run_powershell_script("Get-ChildItem | Format-Table Name -AutoSize") → run_id
3. Window shows compact listing (no huge blank gaps between rows)
4. get_script_result(run_id) → same listing text
5. get_powershell_window_content(window_id) → includes that listing
6. close_powershell(window_id)
```
