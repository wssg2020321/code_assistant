---
name: powershell-mcp-stdio
description: >-
  Fix and implement Windows PowerShell MCP tools over langchain-mcp-adapters
  stdio: flash-close loops, subprocess result capture, stdin inheritance hangs
  (e.g. python test.py stuck), Field(examples) schema 400s, and cwd alignment.
  Use when wiring powershell_mcp_tools / MultiServerMCPClient or debugging
  open_powershell / run_powershell_script.
---

# PowerShell MCP over stdio

## Project wiring

- Session helper: `app/agent/tools/powershell_tools.py` → `powershell_mcp_session`
- MCP server: `app/agent/mcp/powershell_mcp_tools.py`
- Agent entry: wrap the chat loop with `async with powershell_mcp_session()`

## Preferred: run commands via subprocess (return output)

`run_powershell_script` should **not** rely on pyautogui typing into a window
if the goal is to return stdout to the Agent. Use `subprocess.run` and return
captured output directly.

```python
completed = subprocess.run(
    [
        "powershell.exe",
        "-NoProfile",
        "-NoLogo",
        "-NonInteractive",
        "-Command",
        script,
    ],
    stdin=subprocess.DEVNULL,  # required — see below
    capture_output=True,
    text=True,
    encoding="utf-8",
    errors="replace",
    cwd=cwd or DEFAULT_WORKDIR,
    timeout=timeout_seconds,
)
# return stdout / stderr / returncode
```

Notes:
- No need to call `open_powershell` first for this path
- Each call is a fresh process (no lingering `cd` / variables)
- Default cwd: `app/agent` (`Path(__file__).resolve().parent.parent` from `mcp/`)

### Critical: disconnect stdin under MCP stdio

MCP server stdio is a pipe. Child processes inherit it. Commands like
`python test.py` may **block forever** reading stdin.

**Always** pass `stdin=subprocess.DEVNULL` when spawning from an MCP stdio server.

Symptom: tool call hangs; orphan `python.exe test.py` appears in process list;
killing the agent leaves those children behind. Checkpoint may later 400 with
incomplete `tool_calls` history — use a fresh `thread_id`.

## Persistent stdio session (still recommended)

`client.get_tools()` starts a **new MCP process per tool call**. That:

- Restarts MCP on every call (slower)
- Kills children of the MCP process when the call ends (breaks `open_powershell`)

Keep one session for the whole Agent run:

```python
@asynccontextmanager
async def powershell_mcp_session():
    client = MultiServerMCPClient(
        {
            "powershell_tools": {
                "transport": "stdio",
                "command": sys.executable,
                "args": [path_to_powershell_mcp_tools_py],
            }
        }
    )
    async with client.session("powershell_tools") as session:
        yield await load_mcp_tools(session)
```

Required for `open_powershell` / `_managed_pids`. Still useful even when only
using subprocess `run_powershell_script` (avoids process churn).

## Optional: interactive window (`open_powershell`)

```python
proc = subprocess.Popen(
    ["powershell.exe", "-NoExit", "-NoLogo", "-NoProfile", "-Command", title_cmd],
    cwd=cwd or DEFAULT_WORKDIR,
    creationflags=subprocess.CREATE_NEW_CONSOLE,
    # do NOT redirect stdin/stdout/stderr to DEVNULL — window will flash-exit
)
```

| Goal | Approach |
|------|----------|
| Return command output to Agent | `subprocess.run` + `stdin=DEVNULL` |
| Visible interactive console | `CREATE_NEW_CONSOLE` + `-NoExit`, no DEVNULL |
| Both | Separate tools; do not mix pyautogui capture as the primary path |

## Other root causes

1. **`Field(examples=...)` as a string** → must be a list (`examples=["Get-Location"]`) or API 400  
2. **Wrong default cwd** → align with Agent dir (`app/agent`), not repo root  
3. **Broken checkpoint** after a hung tool call → bump Mongo/Redis `thread_id`

## Debug checklist

- [ ] `run_powershell_script` uses `subprocess` + `stdin=DEVNULL` + `capture_output`
- [ ] Tools loaded via `client.session` + `load_mcp_tools(session)` for the Agent lifetime
- [ ] `open_powershell` uses `CREATE_NEW_CONSOLE` + `-NoExit` and **no** DEVNULL redirects
- [ ] `Field(examples=...)` values are lists
- [ ] Default cwd is `app/agent`
- [ ] Fresh `thread_id` if checkpoint has incomplete tool_call history

## Verify quickly

```text
1. Via MCP session: run_powershell_script("python test.py")
   → exits quickly, stdout contains expected print (e.g. hello powershell)
2. Without stdin=DEVNULL under MCP stdio → often hangs (regression)
3. open_powershell (optional) → PID stays alive across later tool calls
   only if powershell_mcp_session stays open
```
