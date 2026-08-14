"""Git 操作 MCP 工具（基于 git CLI）。

对本地 Git 仓库执行常用操作：
- git_status / git_log / git_diff / git_show      查询类
- git_add / git_commit / git_branch / git_checkout 变更类
- git_pull / git_push / git_remote / git_stash     同步与暂存类
- git_run                                         通用 git 子命令

实现通过 `git -C <repo> <args...>` 直接调用，不经 shell，避免注入；
禁用分页与交互式提示，避免 MCP 调用挂起等待输入。
破坏性 git 子命令（reset --hard / clean / branch -D / push --force 等）
在 git_run 中需要显式 confirm=True 才执行。

GitHub HTTPS：若环境变量 GITHUB_TOKEN / GH_TOKEN 存在，
git_pull / git_push / fetch 类命令会通过 http.extraHeader 注入 Bearer，
无需改写 remote URL。

依赖：git CLI 需在 PATH 中（git --version 已安装）。
"""

from __future__ import annotations

import base64
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Annotated

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from pydantic import Field

# 仓库根（app/agent/mcp/../../..）
_REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(_REPO_ROOT / ".env")
load_dotenv()

mcp = FastMCP("git_tools")

DEFAULT_REPO = r"d:\Jeluc\code_assistant"

# git 环境：禁用分页 / 交互式认证提示 / 编辑器，避免 MCP 调用挂起
_GIT_ENV = {
    "GIT_PAGER": "cat",
    "PAGER": "cat",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_EDITOR": "true",
}

# git_run 中需要 confirm=True 才允许的子命令（破坏性 / 危险）
_DESTRUCTIVE_SUB = {
    "reset",
    "clean",
    "rebase",
    "filter-branch",
    "update-ref",
    "gc",
    "prune",
    "submodule",
    "remote",  # remote remove / rm
}
# git_run 中出现即需要 confirm=True 的 flag（删分支 / 强推 / 硬重置等）
_DESTRUCTIVE_FLAGS = {
    "-f",
    "--force",
    "--hard",
    "-d",
    "-D",
    "--delete",
    "--prune",
    "--aggressive",
    "--remove",
    "--reset",
    "--deinit",
}

# 需要 GitHub token 注入的网络子命令
_AUTH_SUBCOMMANDS = {"pull", "push", "fetch", "ls-remote", "clone"}


def _git_bin() -> str:
    path = shutil.which("git") or shutil.which("git.exe")
    if not path:
        raise RuntimeError("未找到 git CLI。请安装 git（https://git-scm.com）并确保在 PATH 中。")
    return path


def _github_token() -> str:
    return (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip()


def _scrub_secrets(text: str) -> str:
    """避免把 token 打进工具返回 / 日志。"""
    if not text:
        return text
    token = _github_token()
    if token:
        text = text.replace(token, "***")
        basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode(
            "ascii"
        )
        text = text.replace(basic, "***")
    return text


def _resolve_repo(repo_path: str) -> Path:
    """解析仓库路径；允许传子目录，git -C 会自动向上定位 .git。"""
    raw = (repo_path or DEFAULT_REPO).strip() or DEFAULT_REPO
    p = Path(raw).expanduser()
    if not p.exists():
        raise RuntimeError(f"仓库路径不存在：{p}")
    return p


def _base_cmd(repo: Path, *, github_auth: bool = False) -> list[str]:
    cmd = [
        _git_bin(),
        "-c",
        "core.quotepath=false",  # 显示非 ASCII 文件名而非转义八进制
    ]
    if github_auth:
        token = _github_token()
        if token:
            # GitHub HTTPS：用 x-access-token + Basic，并禁用本次凭据助手，避免 GCM 抢认证
            basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode(
                "ascii"
            )
            cmd.extend(
                [
                    "-c",
                    "credential.helper=",
                    "-c",
                    f"http.extraHeader=AUTHORIZATION: basic {basic}",
                ]
            )
    cmd.extend(["-C", str(repo)])
    return cmd


def _run(
    repo: Path,
    *args: str,
    input_text: str | None = None,
    github_auth: bool = False,
) -> tuple[int, str, str]:
    env = os.environ.copy()
    env.update(_GIT_ENV)
    proc = subprocess.run(
        [*_base_cmd(repo, github_auth=github_auth), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        input=input_text,
        # MCP stdio 服务端的 stdin 是协议管道；子进程若继承会挂起等待输入
        stdin=subprocess.DEVNULL if input_text is None else None,
        timeout=300,
    )
    return (
        proc.returncode,
        _scrub_secrets((proc.stdout or "").strip()),
        _scrub_secrets((proc.stderr or "").strip()),
    )


def _git(repo: Path, *args: str, github_auth: bool = False) -> str:
    """执行 git 命令，失败抛异常。"""
    code, out, err = _run(repo, *args, github_auth=github_auth)
    if code != 0:
        detail = err or out or "无输出"
        raise RuntimeError(f"git {' '.join(args)} 失败 (exit={code})\n{detail}")
    return out


def _split_paths(paths: str) -> list[str]:
    """把逗号/空格/换行分隔的多个路径拆成列表。"""
    return [p for p in re.split(r"[\s,]+", (paths or "").strip()) if p]


def _git_run_needs_confirm(tokens: list[str]) -> bool:
    low = [t.lower() for t in tokens]
    if not low:
        return False
    sub = low[0]
    flags = {t.split("=")[0] for t in low if t.startswith("-")}
    if sub in _DESTRUCTIVE_SUB:
        return True
    return bool(flags & _DESTRUCTIVE_FLAGS)


# ---------------------------------------------------------------------------
# 查询类
# ---------------------------------------------------------------------------
@mcp.tool(
    name="git_status",
    description=(
        "显示指定 Git 仓库的工作区状态：当前分支、与远程的前进/落后、"
        "已暂存 / 未暂存 / 未跟踪文件（git status --short --branch）。"
    ),
)
def git_status(
    repo_path: Annotated[
        str,
        Field(
            description="本地 Git 仓库路径（可传子目录）",
            examples=[DEFAULT_REPO],
        ),
    ] = DEFAULT_REPO,
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        out = _git(repo, "status", "--short", "--branch")
        head = "（空）" if not out else out
        return f"仓库: {repo}\n{head}"
    except Exception as e:
        return f"git_status 失败：{e}"


@mcp.tool(
    name="git_log",
    description=(
        "查看提交历史。默认最近 20 条，单行格式 哈希|日期|作者|主题。"
        "可按 path 过滤指定文件/目录的提交，支持 --since/--until 时间过滤。"
    ),
)
def git_log(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    max_count: Annotated[
        int,
        Field(description="最多显示多少条提交", examples=[20]),
    ] = 20,
    path: Annotated[
        str,
        Field(
            description="可选：仅显示影响该路径的提交，如 'app/agent/mcp' 或具体文件",
            examples=["app/agent/mcp"],
        ),
    ] = "",
    since: Annotated[
        str,
        Field(
            description="可选：起始时间过滤，如 '2 weeks ago' / '2024-01-01'",
            examples=["2 weeks ago"],
        ),
    ] = "",
    until: Annotated[
        str,
        Field(description="可选：截止时间过滤，如 '2024-12-31'", examples=["2024-12-31"]),
    ] = "",
    all_branches: Annotated[
        bool,
        Field(description="是否包含所有分支（--all）", examples=[False]),
    ] = False,
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        n = max(1, min(int(max_count), 500))
        args = [
            "log",
            f"--max-count={n}",
            "--date=short",
            "--format=%h | %ad | %an | %s",
        ]
        if all_branches:
            args.append("--all")
        if since:
            args += ["--since", since]
        if until:
            args += ["--until", until]
        if path:
            args += ["--", path]
        out = _git(repo, *args)
        if not out:
            return "没有匹配的提交。"
        return f"仓库: {repo}\n最近 {n} 条提交:\n{out}"
    except Exception as e:
        return f"git_log 失败：{e}"


@mcp.tool(
    name="git_diff",
    description=(
        "查看代码差异。默认显示工作区相对暂存区的未暂存改动；"
        "staged=True 显示已暂存改动（--cached）；stat=True 只显示改动文件统计。"
    ),
)
def git_diff(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    staged: Annotated[
        bool,
        Field(description="True 显示已暂存（--cached）的差异", examples=[False]),
    ] = False,
    stat: Annotated[
        bool,
        Field(description="True 只显示改动文件统计（--stat）", examples=[False]),
    ] = False,
    path: Annotated[
        str,
        Field(
            description="可选：只显示该路径的差异",
            examples=["app/agent/mcp/git_mcp_tools.py"],
        ),
    ] = "",
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        args = ["diff", "--no-color"]
        if staged:
            args.append("--cached")
        if stat:
            args.append("--stat")
        if path:
            args += ["--", path]
        out = _git(repo, *args)
        if not out:
            kind = "已暂存" if staged else "未暂存"
            return f"没有{kind}差异。"
        return f"仓库: {repo}\n{out}"
    except Exception as e:
        return f"git_diff 失败：{e}"


@mcp.tool(
    name="git_show",
    description=(
        "查看某次提交的详情（作者/日期/说明/改动统计），"
        "或指定 ref 下某个文件的内容（path 参数），如 git_show(ref='HEAD', path='README.md')。"
    ),
)
def git_show(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    ref: Annotated[
        str,
        Field(
            description="提交哈希 / 分支名 / 标签 / HEAD 等", examples=["HEAD", "main"],
        ),
    ] = "HEAD",
    path: Annotated[
        str,
        Field(
            description="可选：查看该 ref 下此文件的内容，如 'README.md'",
            examples=["README.md"],
        ),
    ] = "",
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        if path:
            spec = f"{ref}:{path}"
            out = _git(repo, "show", spec)
            return f"仓库: {repo}\nref={ref} path={path}\n\n{out}"
        out = _git(
            repo,
            "show",
            "--stat",
            "--format=%H%n作者: %an <%ae>%n日期: %ad%n%n%s%n%n%b",
            "--date=iso",
            ref,
        )
        return f"仓库: {repo}\n提交 {ref}:\n{out}"
    except Exception as e:
        return f"git_show 失败：{e}"


# ---------------------------------------------------------------------------
# 变更类
# ---------------------------------------------------------------------------
@mcp.tool(
    name="git_add",
    description=(
        "把文件加入暂存区（git add）。paths 可为单个/多个路径，"
        "逗号或空格分隔；默认全部暂存（'.'）。dry_run=True 时只预览不真正暂存。"
    ),
)
def git_add(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    paths: Annotated[
        str,
        Field(
            description="要暂存的路径，多个用逗号或空格分隔；'.' 表示全部",
            examples=["app/agent/mcp/git_mcp_tools.py", ".", "a.py, b.py"],
        ),
    ] = ".",
    dry_run: Annotated[
        bool,
        Field(description="True 只预览（-n），不真正暂存", examples=[False]),
    ] = False,
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        plist = _split_paths(paths) or ["."]
        args = ["add"]
        if dry_run:
            args.append("-n")
        args += plist
        _git(repo, *args)
        staged = _git(repo, "diff", "--cached", "--name-only")
        lines = staged.splitlines() if staged else []
        prefix = "将暂存" if dry_run else "已暂存"
        if not lines:
            return f"{prefix}（无匹配文件或已被忽略）。"
        return f"{prefix} {len(lines)} 个文件:\n" + "\n".join(lines)
    except Exception as e:
        return f"git_add 失败：{e}"


@mcp.tool(
    name="git_commit",
    description=(
        "提交暂存区内容（git commit -m）。"
        "allow_empty=True 允许空提交；amend=True 修改上一次提交；"
        "no_verify=True 跳过 pre-commit 钩子。"
    ),
)
def git_commit(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    message: Annotated[
        str,
        Field(description="提交说明", examples=["feat: add git mcp tools"]),
    ] = "",
    allow_empty: Annotated[
        bool,
        Field(description="允许空提交（--allow-empty）", examples=[False]),
    ] = False,
    amend: Annotated[
        bool,
        Field(description="修改上一次提交（--amend）", examples=[False]),
    ] = False,
    no_verify: Annotated[
        bool,
        Field(description="跳过 pre-commit 钩子（--no-verify）", examples=[False]),
    ] = False,
) -> str:
    try:
        if not message.strip() and not amend:
            return "git_commit 需要提供 message（或 amend=True 复用上次说明）。"
        repo = _resolve_repo(repo_path)
        args = ["commit"]
        if not amend:
            args += ["-m", message]
        else:
            args += ["--amend"]
            if message.strip():
                args += ["-m", message]
        if allow_empty:
            args.append("--allow-empty")
        if no_verify:
            args.append("--no-verify")
        out = _git(repo, *args)
        return f"仓库: {repo}\n{out}"
    except Exception as e:
        return f"git_commit 失败：{e}"


@mcp.tool(
    name="git_branch",
    description=(
        "管理分支。不带 create/delete 时列出所有本地分支及当前分支；"
        "list_all=True 同时列出远程分支。create 新建分支；delete 删除分支（force=True 用 -D）。"
    ),
)
def git_branch(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    create: Annotated[
        str,
        Field(description="要新建的分支名；为空则不新建", examples=["feature/x"]),
    ] = "",
    delete: Annotated[
        str,
        Field(description="要删除的分支名；为空则不删除", examples=["old-branch"]),
    ] = "",
    force: Annotated[
        bool,
        Field(description="删除时用 -D 强制删除（不检查是否已合并）", examples=[False]),
    ] = False,
    list_all: Annotated[
        bool,
        Field(description="是否同时列出远程分支（-a）", examples=[False]),
    ] = False,
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        if delete.strip():
            flag = "-D" if force else "-d"
            out = _git(repo, "branch", flag, delete.strip())
            return f"仓库: {repo}\n{out}"
        if create.strip():
            out = _git(repo, "branch", create.strip())
            return f"仓库: {repo}\n已创建分支: {create.strip()}\n{out}"
        args = ["branch", "-vv"]
        if list_all:
            args.append("-a")
        out = _git(repo, *args)
        if not out:
            return "仓库还没有任何分支。"
        return f"仓库: {repo}\n分支列表:\n{out}"
    except Exception as e:
        return f"git_branch 失败：{e}"


@mcp.tool(
    name="git_checkout",
    description=(
        "切换分支 / 检出提交或标签。create_branch 传入新分支名则创建并切换到新分支"
        "（git checkout -b），可选 new_branch_from 指定从哪个 ref 分出（默认当前 HEAD）。"
    ),
)
def git_checkout(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    ref: Annotated[
        str,
        Field(
            description="要切换到的分支 / 提交哈希 / 标签；create_branch 为空时必填",
            examples=["main", "HEAD~2"],
        ),
    ] = "",
    create_branch: Annotated[
        str,
        Field(
            description="要创建并切换的新分支名；为空则直接切换到 ref",
            examples=["feature/x"],
        ),
    ] = "",
    new_branch_from: Annotated[
        str,
        Field(
            description="新分支的起点 ref（默认当前 HEAD）",
            examples=["main"],
        ),
    ] = "",
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        if create_branch.strip():
            args = ["checkout", "-b", create_branch.strip()]
            if new_branch_from.strip():
                args.append(new_branch_from.strip())
        else:
            if not ref.strip():
                return "git_checkout 需要提供 ref，或 create_branch 来新建并切换分支。"
            args = ["checkout", ref.strip()]
        out = _git(repo, *args)
        return f"仓库: {repo}\n{out}"
    except Exception as e:
        return f"git_checkout 失败：{e}"


# ---------------------------------------------------------------------------
# 同步与暂存类
# ---------------------------------------------------------------------------
@mcp.tool(
    name="git_pull",
    description=(
        "从远程拉取并合并/变基。默认拉取当前分支的 upstream；"
        "可指定 remote 与 branch；rebase=True 用 --rebase 代替 merge。"
        "若环境变量 GITHUB_TOKEN/GH_TOKEN 已设置，HTTPS GitHub 远程自动带 Bearer 认证。"
    ),
)
def git_pull(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    remote: Annotated[
        str,
        Field(description="远程名（默认使用 upstream）", examples=["origin"]),
    ] = "",
    branch: Annotated[
        str,
        Field(description="要拉取的分支名（默认当前分支）", examples=["main"]),
    ] = "",
    rebase: Annotated[
        bool,
        Field(description="用 --rebase 变基代替合并", examples=[False]),
    ] = False,
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        args = ["pull"]
        if rebase:
            args.append("--rebase")
        if remote.strip():
            args.append(remote.strip())
            if branch.strip():
                args.append(branch.strip())
        out = _git(repo, *args, github_auth=True)
        auth_note = "（已用 GITHUB_TOKEN）" if _github_token() else ""
        return f"仓库: {repo}{auth_note}\n{out or '(已是最新)'}"
    except Exception as e:
        return f"git_pull 失败：{_scrub_secrets(str(e))}"


@mcp.tool(
    name="git_push",
    description=(
        "推送本地提交到远程。默认 push 当前分支到 origin（或 upstream）。"
        "set_upstream=True 设置上游跟踪；force=True 强制推送（危险）。"
        "若环境变量 GITHUB_TOKEN/GH_TOKEN 已设置，HTTPS GitHub 远程自动带 Bearer 认证。"
    ),
)
def git_push(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    remote: Annotated[
        str,
        Field(description="远程名，默认 origin", examples=["origin"]),
    ] = "origin",
    branch: Annotated[
        str,
        Field(description="要推送的分支名（默认当前分支）", examples=["main"]),
    ] = "",
    set_upstream: Annotated[
        bool,
        Field(description="设置上游跟踪（-u）", examples=[False]),
    ] = False,
    force: Annotated[
        bool,
        Field(description="强制推送（--force，危险，会覆盖远端历史）", examples=[False]),
    ] = False,
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        args = ["push"]
        if force:
            args.append("--force")
        if set_upstream:
            args.append("--set-upstream")
        if remote.strip():
            args.append(remote.strip())
            if branch.strip():
                args.append(branch.strip())
        out = _git(repo, *args, github_auth=True)
        auth_note = "（已用 GITHUB_TOKEN）" if _github_token() else ""
        return f"仓库: {repo}{auth_note}\n{out or '(push 完成)'}"
    except Exception as e:
        return f"git_push 失败：{_scrub_secrets(str(e))}"


@mcp.tool(
    name="git_remote",
    description="列出仓库配置的远程（git remote -v）。",
)
def git_remote(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        out = _git(repo, "remote", "-v")
        if not out:
            return f"仓库 {repo} 没有配置远程。"
        return f"仓库: {repo}\n{out}"
    except Exception as e:
        return f"git_remote 失败：{e}"


@mcp.tool(
    name="git_stash",
    description=(
        "临时保存工作区改动（git stash）。action 可选："
        "list（列出）、push/save（暂存）、pop/apply（恢复）、drop（丢弃最近一次）。"
        "include_untracked=True 时把未跟踪文件也一并暂存。"
    ),
)
def git_stash(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    action: Annotated[
        str,
        Field(
            description="list / push / save / pop / apply / drop",
            examples=["list"],
        ),
    ] = "list",
    message: Annotated[
        str,
        Field(description="push/save 时的暂存说明", examples=["WIP: xxx"]),
    ] = "",
    include_untracked: Annotated[
        bool,
        Field(description="push 时是否包含未跟踪文件", examples=[False]),
    ] = False,
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        act = (action or "list").strip().lower()
        if act in ("list", "show"):
            out = _git(repo, "stash", "list")
            if not out:
                return "没有 stash 记录。"
            return f"仓库: {repo}\n{out}"
        if act in ("push", "save"):
            args = ["stash", "push"]
            if include_untracked:
                args.append("--include-untracked")
            if message.strip():
                args += ["-m", message.strip()]
            out = _git(repo, *args)
            return f"仓库: {repo}\n{out}"
        if act in ("pop", "apply", "drop"):
            out = _git(repo, "stash", act)
            return f"仓库: {repo}\n{out}"
        return f"未知 stash 动作: {act}（可选 list/push/save/pop/apply/drop）"
    except Exception as e:
        return f"git_stash 失败：{e}"


# ---------------------------------------------------------------------------
# 通用 git 子命令
# ---------------------------------------------------------------------------
@mcp.tool(
    name="git_run",
    description=(
        "通用 git 子命令入口。args 传入 git 子命令及其参数（不经 shell，支持引号），"
        "例如 args='log --oneline -5'、args='rebase -i HEAD~3'。"
        "破坏性命令（reset --hard / clean -f / branch -D / push --force / remote remove 等）"
        "需要显式 confirm=True 才会执行，否则返回拒绝提示。"
    ),
)
def git_run(
    repo_path: Annotated[
        str,
        Field(description="本地 Git 仓库路径（可传子目录）", examples=[DEFAULT_REPO]),
    ] = DEFAULT_REPO,
    args: Annotated[
        str,
        Field(
            description="git 子命令及参数，如 'log --oneline -5'",
            examples=["log --oneline -5"],
        ),
    ] = "",
    confirm: Annotated[
        bool,
        Field(
            description="破坏性命令需设为 True 才执行",
            examples=[False],
        ),
    ] = False,
) -> str:
    try:
        repo = _resolve_repo(repo_path)
        if not args.strip():
            return "请提供 git 子命令及参数，例如 git_run(args='log --oneline -5')"
        try:
            tokens = shlex.split(args.strip(), posix=False)
        except ValueError as e:
            return f"git_run 参数解析失败：{e}"
        if not tokens:
            return "没有可执行的 git 参数。"
        sub = tokens[0]
        if sub == "git":
            tokens = tokens[1:]
        if not tokens:
            return "没有可执行的 git 子命令。"
        if _git_run_needs_confirm(tokens) and not confirm:
            return (
                f"命令 `git {' '.join(tokens)}` 可能具有破坏性，已拒绝执行。\n"
                "如确认要执行，请传入 confirm=True。"
            )
        use_auth = tokens[0].lower() in _AUTH_SUBCOMMANDS
        code, out, err = _run(repo, *tokens, github_auth=use_auth)
        head = f"git {' '.join(tokens)}"
        if code != 0:
            return f"{head} 失败 (exit={code})\n{err or out or '无输出'}"
        body = out or "(无输出)"
        return f"仓库: {repo}\n{head}\n\n{body}"
    except Exception as e:
        return f"git_run 失败：{_scrub_secrets(str(e))}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
