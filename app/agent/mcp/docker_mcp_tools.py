"""Nginx 容器文件 MCP 工具（Docker CLI）。

对当前 Docker 守护进程操作：本机 Desktop，或 DOCKER_HOST / docker context 指向的云端引擎。
不引入 Docker Python SDK。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath
from typing import Annotated, Optional

from mcp.server.fastmcp import FastMCP
from pydantic import Field

mcp = FastMCP("docker_tools")

_DEFAULT_HTML = "/usr/share/nginx/html"
_ALLOWED_PREFIXES = ("/usr/share/nginx/html", "/etc/nginx")
_MODE_RE = re.compile(r"^0?[0-7]{3,4}$")


def _docker_bin() -> str:
    path = shutil.which("docker") or shutil.which("docker.exe")
    if not path:
        raise RuntimeError(
            "未找到 docker CLI。请安装 Docker Desktop / docker 并保证在 PATH 中。"
        )
    return path


def _docker(
    args: list[str],
    *,
    context: Optional[str] = None,
    docker_host: Optional[str] = None,
) -> subprocess.CompletedProcess[str]:
    cmd = [_docker_bin()]
    if context:
        cmd.extend(["--context", context])
    cmd.extend(args)
    env = os.environ.copy()
    if docker_host:
        env["DOCKER_HOST"] = docker_host
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env=env,
        encoding="utf-8",
        errors="replace",
    )


def _format_docker_error(proc: subprocess.CompletedProcess[str], action: str) -> str:
    err = (proc.stderr or proc.stdout or "").strip()
    low = err.lower()
    if proc.returncode == 0:
        return ""
    if (
        "cannot connect" in low
        or "is the docker daemon running" in low
        or "error during connect" in low
    ):
        return f"{action}失败：连不上 Docker 守护进程（本机或 DOCKER_HOST/context 指向的云端）。{err}"
    if "context" in low and ("not found" in low or "does not exist" in low):
        return f"{action}失败：Docker context 不存在。{err}"
    return f"{action}失败（exit={proc.returncode}）：{err or '无输出'}"


def _find_nginx_container(
    *,
    container: Optional[str] = None,
    context: Optional[str] = None,
    docker_host: Optional[str] = None,
) -> str:
    if container and container.strip():
        return container.strip()

    proc = _docker(
        ["ps", "--format", "{{.ID}}\t{{.Names}}\t{{.Image}}"],
        context=context,
        docker_host=docker_host,
    )
    if proc.returncode != 0:
        raise RuntimeError(_format_docker_error(proc, "列出容器"))

    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    for line in lines:
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        cid, name, image = parts[0], parts[1], parts[2]
        if "nginx" in image.lower() or "nginx" in name.lower():
            return name or cid
    raise RuntimeError("当前 Docker 守护进程上没有正在运行、镜像/名称含 nginx 的容器。")


def _posix_dest(dest: str) -> str:
    dest = dest.replace("\\", "/").strip() or _DEFAULT_HTML
    if not dest.startswith("/"):
        dest = "/" + dest
    path = PurePosixPath(dest)
    if ".." in path.parts:
        raise ValueError(f"非法路径（含 ..）：{dest}")
    normalized = path.as_posix()
    if not any(
        normalized == prefix or normalized.startswith(prefix + "/")
        for prefix in _ALLOWED_PREFIXES
    ):
        allowed = "、".join(_ALLOWED_PREFIXES)
        raise ValueError(f"目标路径必须在 {allowed} 下，收到：{dest}")
    return normalized


def _is_dir_dest(dest: str) -> bool:
    if dest.endswith("/"):
        return True
    last = PurePosixPath(dest).name
    return "." not in last


def _container_spec(container: str, dest: str) -> str:
    return f"{container}:{dest}"


@mcp.tool(
    name="copy_file_to_nginx",
    description=(
        "把本机文件 docker cp 到当前 Docker 守护进程上的 nginx 容器。"
        "默认目标 /usr/share/nginx/html。可通过 container / context / docker_host 指定云端引擎。"
    ),
)
def copy_file_to_nginx(
    src: Annotated[
        str,
        Field(
            description="本机源文件路径", examples=["D:/Jeluc/nginx/html/index.html"]
        ),
    ],
    dest: Annotated[
        str,
        Field(
            description="容器内目标路径；目录则放到该目录下",
            examples=["/usr/share/nginx/html"],
        ),
    ] = _DEFAULT_HTML,
    container: Annotated[
        Optional[str],
        Field(
            description="容器名或 ID；省略则自动找正在运行的 nginx", examples=["nginx"]
        ),
    ] = None,
    context: Annotated[
        Optional[str],
        Field(description="docker --context 名称", examples=["production"]),
    ] = None,
    docker_host: Annotated[
        Optional[str],
        Field(description="本次调用的 DOCKER_HOST", examples=["ssh://user@1.2.3.4"]),
    ] = None,
) -> str:
    try:
        src_path = Path(src).expanduser().resolve()
        if not src_path.is_file():
            return f"本机源文件不存在或不是文件：{src_path}"
        dest_norm = _posix_dest(dest)
        if _is_dir_dest(dest_norm):
            dest_norm = f"{dest_norm.rstrip('/')}/{src_path.name}"
        name = _find_nginx_container(
            container=container, context=context, docker_host=docker_host
        )
        spec = _container_spec(name, dest_norm)
        proc = _docker(
            ["cp", str(src_path), spec],
            context=context,
            docker_host=docker_host,
        )
        if proc.returncode != 0:
            return _format_docker_error(proc, "拷贝文件")
        return f"已拷贝 {src_path} → {spec}（容器 {name}）"
    except Exception as exc:
        return f"拷贝文件失败：{exc}"


@mcp.tool(
    name="copy_dir_to_nginx",
    description=(
        "把本机整个文件夹 docker cp 到 nginx 容器，并保留目录名。"
        "例如拷贝 a/ 到默认 html，结果为 /usr/share/nginx/html/a/。"
    ),
)
def copy_dir_to_nginx(
    src: Annotated[
        str, Field(description="本机源目录", examples=["D:/Jeluc/nginx/html/a"])
    ],
    dest: Annotated[
        str,
        Field(
            description="容器内父目录，文件夹会作为子目录放在其下",
            examples=["/usr/share/nginx/html"],
        ),
    ] = _DEFAULT_HTML,
    container: Annotated[
        Optional[str],
        Field(description="容器名或 ID；省略则自动找 nginx", examples=["nginx"]),
    ] = None,
    context: Annotated[
        Optional[str],
        Field(description="docker --context 名称", examples=["production"]),
    ] = None,
    docker_host: Annotated[
        Optional[str],
        Field(description="本次调用的 DOCKER_HOST", examples=["ssh://user@1.2.3.4"]),
    ] = None,
) -> str:
    try:
        src_path = Path(src).expanduser().resolve()
        if not src_path.is_dir():
            return f"本机源目录不存在或不是目录：{src_path}"
        dest_norm = _posix_dest(dest).rstrip("/") + "/"
        name = _find_nginx_container(
            container=container, context=context, docker_host=docker_host
        )
        spec = _container_spec(name, dest_norm)
        proc = _docker(
            ["cp", str(src_path), spec],
            context=context,
            docker_host=docker_host,
        )
        if proc.returncode != 0:
            return _format_docker_error(proc, "拷贝目录")
        final = f"{dest_norm}{src_path.name}/"
        return f"已拷贝目录 {src_path} → {name}:{final}"
    except Exception as exc:
        return f"拷贝目录失败：{exc}"


@mcp.tool(
    name="chmod_nginx_web_files",
    description=(
        "在 nginx 容器内 chmod 站点/配置文件权限。"
        "默认对 /usr/share/nginx/html 递归 644。"
    ),
)
def chmod_nginx_web_files(
    path: Annotated[
        str,
        Field(description="容器内路径", examples=["/usr/share/nginx/html"]),
    ] = _DEFAULT_HTML,
    mode: Annotated[
        str,
        Field(description="八进制权限", examples=["644"]),
    ] = "644",
    recursive: Annotated[
        bool,
        Field(description="是否递归 chmod -R"),
    ] = True,
    container: Annotated[
        Optional[str],
        Field(description="容器名或 ID；省略则自动找 nginx", examples=["nginx"]),
    ] = None,
    context: Annotated[
        Optional[str],
        Field(description="docker --context 名称", examples=["production"]),
    ] = None,
    docker_host: Annotated[
        Optional[str],
        Field(description="本次调用的 DOCKER_HOST", examples=["ssh://user@1.2.3.4"]),
    ] = None,
) -> str:
    try:
        if not _MODE_RE.match(mode.strip()):
            return f"非法 mode（需要八进制如 644）：{mode}"
        dest_norm = _posix_dest(path)
        name = _find_nginx_container(
            container=container, context=context, docker_host=docker_host
        )
        chmod_args = ["chmod"]
        if recursive:
            chmod_args.append("-R")
        chmod_args.extend([mode.strip(), dest_norm])
        proc = _docker(
            ["exec", name, *chmod_args],
            context=context,
            docker_host=docker_host,
        )
        if proc.returncode != 0:
            return _format_docker_error(proc, "chmod")
        flag = "-R " if recursive else ""
        return f"已在容器 {name} 执行 chmod {flag}{mode.strip()} {dest_norm}"
    except Exception as exc:
        return f"修改权限失败：{exc}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
