"""编译产物镜像（prog 快照）序列化与加载。

把 codegen 产出的纯数据 prog 固化成 JSON 镜像文件；运行时跳过
parse / check / codegen，直接还原 prog 建 VM 执行。

限制：镜像只固化已编译代码与纯数据表，不含运行中途的活资源状态
（文件句柄 / 线程 / 通道 / 锁 / FFI / 缓冲 / 数据库连接）；这些跨进程
不可恢复，加载时由 VM 重建为空。
"""

from __future__ import annotations

import json
from typing import Any

from loader import LoadError

IMAGE_SCHEMA = "jig/image"
IMAGE_VERSION = 1

_PROG_KEYS = ("functions", "structs", "enums", "exports", "entry")


def pack(prog: dict[str, Any], source: str | None = None) -> dict[str, Any]:
    """把 prog 打包成可序列化的镜像结构（不带易变时间戳，保证可复现）。"""
    return {
        "schema": IMAGE_SCHEMA,
        "version": IMAGE_VERSION,
        "entry": prog.get("entry"),
        "functions": prog["functions"],
        "structs": prog.get("structs", {}),
        "enums": prog.get("enums", {}),
        "exports": prog.get("exports", []),
        "meta": {"source": source},
    }


def dump_image(prog: dict[str, Any], path: str, source: str | None = None) -> None:
    """把 prog 写入镜像文件。"""
    data = pack(prog, source)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=False)


def load_image(path: str) -> dict[str, Any]:
    """读取镜像并还原 prog；schema / 版本不符或缺键抛 LoadError。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise LoadError(f"无法读取镜像 {path}: {e}") from e

    if not isinstance(data, dict) or data.get("schema") != IMAGE_SCHEMA:
        raise LoadError(f"镜像 schema 不符: {data.get('schema') if isinstance(data, dict) else data!r}（期望 {IMAGE_SCHEMA}）")
    if data.get("version") != IMAGE_VERSION:
        raise LoadError(f"镜像版本不符: {data.get('version')!r}（期望 {IMAGE_VERSION}）")
    if "functions" not in data:
        raise LoadError("镜像缺字段: functions")

    return {k: data.get(k) for k in _PROG_KEYS}
