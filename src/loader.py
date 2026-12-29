"""最小多文件链接：递归解析 import，合并为单模块 AST。

- 顶层 `(import "相对路径" [as 别名])`；路径相对当前文件所在目录。
- 带别名的模块：其顶层 fn/struct 重命名为 `别名.原名`，模块内对自身函数/结构的
  调用同步加前缀；调用点写 `别名.函数`。无别名模块保持扁平合并。
- 按绝对路径去重；循环导入报错。
- 合并顺序：依赖文件在前，主文件在后（主文件同名定义可覆盖库）。
"""

from __future__ import annotations

import os
from typing import Any

from parse import parse, ParseError


class LoadError(Exception):
    pass


def _rename_expr(expr: dict[str, Any], rmap: dict[str, str]) -> None:
    kind = expr["kind"]
    if kind == "call":
        if expr["callee"] in rmap:
            expr["callee"] = rmap[expr["callee"]]
        for a in expr["args"]:
            _rename_expr(a, rmap)
    elif kind == "let":
        _rename_expr(expr["value"], rmap)
    elif kind == "if":
        _rename_expr(expr["cond"], rmap)
        _rename_expr(expr["then"], rmap)
        _rename_expr(expr["else"], rmap)
    elif kind == "while":
        _rename_expr(expr["cond"], rmap)
        _rename_expr(expr["body"], rmap)
    elif kind == "block":
        for s in expr["stmts"]:
            _rename_expr(s, rmap)
    elif kind == "field-access":
        _rename_expr(expr["object"], rmap)
    elif kind == "match":
        _rename_expr(expr["expr"], rmap)
        for arm in expr["arms"]:
            _rename_expr(arm["body"], rmap)
    elif kind == "try":
        _rename_expr(expr["expr"], rmap)


def load(path: str) -> dict[str, Any]:
    abs_root = os.path.abspath(path)
    visited: set[str] = set()
    merged: list[dict[str, Any]] = []
    sources: list[str] = []

    def visit(abs_path: str, stack: list[str], alias: str | None) -> None:
        if abs_path in stack:
            cycle = " -> ".join(os.path.relpath(p) for p in stack + [abs_path])
            raise LoadError(f"循环导入: {cycle}")
        if abs_path in visited:
            return
        visited.add(abs_path)
        stack.append(abs_path)
        sources.append(abs_path)

        try:
            with open(abs_path, encoding="utf-8") as f:
                src = f.read()
        except OSError as e:
            raise LoadError(f"无法打开导入文件 {abs_path}: {e}") from e

        try:
            ast = parse(src)
        except ParseError as e:
            raise LoadError(f"{abs_path}: {e.message}") from e

        local: list[dict[str, Any]] = []
        for item in ast["items"]:
            if item["kind"] == "import":
                dep = os.path.normpath(
                    os.path.join(os.path.dirname(abs_path), item["path"]))
                visit(dep, stack, item.get("alias"))
            else:
                local.append(item)

        own = {it["name"] for it in local if it["kind"] in ("fn", "struct")}
        rmap = {n: f"{alias}.{n}" for n in own} if alias else {}
        source = os.path.basename(abs_path)
        for it in local:
            it["source"] = source
            if it["kind"] == "fn":
                if alias:
                    it["name"] = rmap[it["name"]]
                _rename_expr(it["body"], rmap)
            elif it["kind"] == "struct" and alias:
                it["name"] = rmap[it["name"]]

        merged.extend(local)
        stack.pop()

    visit(abs_root, [], None)
    return {"kind": "module", "items": merged, "sources": sources}
