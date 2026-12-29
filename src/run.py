"""执行入口：编译源文件并调用 main，接真实 stdout 与退出码。

用法：
    python3 run.py <源文件> [参数 ...]
    python3 run.py --test <源文件>      # 跑全部 (test ...) 块
    python3 run.py build <源文件> [-o 镜像.jigimg]   # 编译导出镜像
    python3 run.py [--image] <镜像.jigimg> [参数 ...] # 载入镜像执行

- argv（不含程序名）通过内置原语 `(argv i)` 读取。
- `print` 逐行写入真实 stdout。
- main 返回 int 作为退出码；返回 unit/None 退出码为 0。
- 有签名诊断时不执行，诊断写 stderr，退出码 1；解析失败退出码 2。
"""

from __future__ import annotations

import json
import os
import sys

from loader import load, LoadError
from check import check
from codegen import codegen
from vm import VM, VMRuntimeError
from fsbackend import MemFS
from image import dump_image, load_image


def _run_tests(ast: dict, prog: dict) -> int:
    """逐条跑 $test_* 块，每个用例独立 VM（隔离状态/步数），输出结构化结果。"""
    test_names = [it["name"] for it in ast["items"] if it["kind"] == "test"]
    if not test_names:
        print("没有 (test ...) 用例", file=sys.stderr)
        return 0
    results: list[dict] = []
    failed = 0
    for name in test_names:
        fn = "$test_" + name
        # 每个用例独立 VM：固定随机种子 + 独立步数/帧 + 独立内存 FS，
        # 保证测试可复现、互不污染、不碰宿主磁盘。
        vm = VM(prog, seed=0, fs=MemFS())
        try:
            vm.call(fn, [])
            asserts = [{"ok": a["ok"]} for a in vm.asserts]
            ok = all(a["ok"] for a in vm.asserts)
            results.append({"name": name, "ok": ok, "asserts": asserts})
            if not ok:
                failed += 1
        except VMRuntimeError as e:
            results.append({"name": name, "ok": False, "error": e.to_dict()})
            failed += 1
    print(json.dumps({"schema": "jig/test-results", "version": 1,
                      "total": len(test_names), "failed": failed,
                      "results": results}, ensure_ascii=False, indent=2))
    return 1 if failed else 0


def _print_diagnostics(diags: list[dict]) -> None:
    for d in diags:
        loc = d["loc"]
        extra = f" | {d['suggestion']}" if d.get("suggestion") else ""
        print(f"{d['code']} {loc['start']}:{loc['end']} {d['message']}{extra}",
              file=sys.stderr)


def cmd_build(argv: list[str]) -> int:
    """编译源文件并导出镜像（有诊断不生成镜像）。"""
    if not argv:
        print("用法: run.py build <源文件> [-o 镜像.jigimg]", file=sys.stderr)
        return 2
    src = argv[0]
    out: str | None = None
    i = 1
    while i < len(argv):
        if argv[i] == "-o" and i + 1 < len(argv):
            out = argv[i + 1]
            i += 2
        else:
            print("用法: run.py build <源文件> [-o 镜像.jigimg]", file=sys.stderr)
            return 2

    if out is None:
        base = os.path.splitext(os.path.basename(src))[0]
        out = os.path.join(os.path.dirname(os.path.abspath(src)), base + ".jigimg")

    try:
        ast = load(src)
    except LoadError as e:
        print(f"E_LOAD {e}", file=sys.stderr)
        return 2

    facts = check(ast)
    diags = facts["diagnostics"]
    if diags:
        _print_diagnostics(diags)
        return 1

    prog = codegen(ast)
    dump_image(prog, out, source=os.path.basename(src))
    print(out)
    return 0


def run_image(argv: list[str]) -> int:
    """载入镜像并执行入口函数，跳过 parse/check/codegen。"""
    if not argv:
        print("用法: run.py [--image] <镜像.jigimg> [参数 ...]", file=sys.stderr)
        return 2
    img, rest = argv[0], argv[1:]
    try:
        prog = load_image(img)
    except LoadError as e:
        print(f"E_LOAD {e}", file=sys.stderr)
        return 2

    vm = VM(prog, rest)
    try:
        result = vm.run()
    except VMRuntimeError as e:
        print(json.dumps({"schema": "jig/runtime-error", **e.to_dict()},
                         ensure_ascii=False), file=sys.stderr)
        return 1

    for line in vm.output:
        print(line)
    if isinstance(result, int) and not isinstance(result, bool):
        return result
    return 0


def main(argv: list[str]) -> int:
    if argv and argv[0] == "build":
        return cmd_build(argv[1:])

    if argv and argv[0] == "--image":
        return run_image(argv[1:])

    if argv and argv[0].endswith(".jigimg"):
        return run_image(argv)

    run_tests = False
    if argv and argv[0] == "--test":
        argv = argv[1:]
        run_tests = True

    if len(argv) < 1:
        print("用法: python3 run.py [--test|build] [--image] <源文件|镜像.jig> [参数 ...]",
              file=sys.stderr)
        return 2
    src_path, prog_argv = argv[0], argv[1:]

    try:
        ast = load(src_path)
    except LoadError as e:
        print(f"E_LOAD {e}", file=sys.stderr)
        return 2

    facts = check(ast)
    diags = facts["diagnostics"]
    if diags:
        _print_diagnostics(diags)
        return 1

    prog = codegen(ast)
    if run_tests:
        return _run_tests(ast, prog)

    vm = VM(prog, prog_argv)
    try:
        result = vm.run()
    except VMRuntimeError as e:
        # 结构化运行时错误：code/message/detail 便于 AI 程序化解析并自动重试修复
        print(json.dumps({"schema": "jig/runtime-error", **e.to_dict()},
                         ensure_ascii=False), file=sys.stderr)
        return 1

    for line in vm.output:
        print(line)

    if isinstance(result, int) and not isinstance(result, bool):
        return result
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
