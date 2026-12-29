"""代码镜像（prog 快照）序列化往返与版本校验回归。

进程级脚本：编译一段内置源码 -> 打包/落盘/还原 -> 断言还原 prog 与
原 prog 一致且可执行；并校验 schema / 版本 / 缺字段 / 非法 JSON 四类坏镜像。
不依赖 .jig test 块，由 CI 单独执行。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from loader import load, LoadError  # noqa: E402
from check import check  # noqa: E402
from codegen import codegen  # noqa: E402
from vm import VM  # noqa: E402
import image  # noqa: E402

SRC = """
(enum Color (red) (green) (blue))

(fn double (x: int) -> int
  (* x 2))

(fn main () -> int
  (double 21))
"""

_PASS = 0
_FAIL = 0


def check_ok(cond: bool, label: str) -> None:
    global _PASS, _FAIL
    if cond:
        _PASS += 1
        print(f"  ok  {label}")
    else:
        _FAIL += 1
        print(f"  FAIL {label}")


def compile_prog() -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".jig", delete=False, encoding="utf-8") as f:
        f.write(SRC)
        path = f.name
    try:
        ast = load(path)
        facts = check(ast)
        assert not facts["diagnostics"], facts["diagnostics"]
        return codegen(ast)
    finally:
        os.unlink(path)


def _norm(v):
    """递归把 tuple 归一为 list（JSON 往返后字节码体由 tuple 变 list，结构等价）。"""
    if isinstance(v, tuple):
        return [_norm(x) for x in v]
    if isinstance(v, list):
        return [_norm(x) for x in v]
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items()}
    return v


def main() -> int:
    prog = compile_prog()

    with tempfile.TemporaryDirectory() as d:
        img = os.path.join(d, "app.jigimg")
        image.dump_image(prog, img, source="app.jig")

        restored = image.load_image(img)

        for key in ("functions", "structs", "enums", "exports", "entry"):
            check_ok(_norm(restored[key]) == _norm(prog.get(key)), f"还原字段一致: {key}")

        check_ok(restored["entry"] == "main", "入口函数保留为 main")
        check_ok("double" in restored["functions"], "函数体随镜像保留")

        # 还原后的 prog 可建 VM 并跑出结果
        result = VM(restored).run()
        check_ok(result == 42, f"镜像执行结果正确 (got {result})")

        # 坏镜像：版本不符
        bad = os.path.join(d, "bad-ver.jigimg")
        data = json.load(open(img, encoding="utf-8"))
        data["version"] = 999
        json.dump(data, open(bad, "w", encoding="utf-8"))
        try:
            image.load_image(bad)
            check_ok(False, "版本不符应抛 LoadError")
        except LoadError:
            check_ok(True, "版本不符抛 LoadError")

        # 坏镜像：schema 不符
        bad = os.path.join(d, "bad-schema.jigimg")
        data["schema"] = "jig/other"
        json.dump(data, open(bad, "w", encoding="utf-8"))
        try:
            image.load_image(bad)
            check_ok(False, "schema 不符应抛 LoadError")
        except LoadError:
            check_ok(True, "schema 不符抛 LoadError")

        # 坏镜像：缺 functions
        bad = os.path.join(d, "bad-fn.jigimg")
        data.pop("functions")
        json.dump(data, open(bad, "w", encoding="utf-8"))
        try:
            image.load_image(bad)
            check_ok(False, "缺 functions 应抛 LoadError")
        except LoadError:
            check_ok(True, "缺 functions 抛 LoadError")

        # 坏镜像：非法 JSON
        bad = os.path.join(d, "bad-json.jigimg")
        open(bad, "w", encoding="utf-8").write("not json{")
        try:
            image.load_image(bad)
            check_ok(False, "非法 JSON 应抛 LoadError")
        except LoadError:
            check_ok(True, "非法 JSON 抛 LoadError")

    print(f"\n镜像回归: {_PASS} 通过, {_FAIL} 失败")
    return 1 if _FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
