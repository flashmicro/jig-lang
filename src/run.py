"""执行入口：编译源文件并调用 main，接真实 stdout 与退出码。

用法：
    python3 run.py <源文件> [参数 ...]
    python3 run.py --test <源文件>   # 跑全部 (test ...) 块，逐条隔离并报告

- argv（不含程序名）通过内置原语 `(argv i)` 读取。
- `print` 逐行写入真实 stdout。
- main 返回 int 作为退出码；返回 unit/None 退出码为 0。
- 有签名诊断时不执行，诊断写 stderr，退出码 1；解析失败退出码 2。
"""

from __future__ import annotations

import json
import sys

from loader import load, LoadError
from check import check
from codegen import codegen
from vm import VM, VMRuntimeError
from fsbackend import MemFS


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


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--test":
        argv = argv[1:]
        run_tests = True
    else:
        run_tests = False
    if len(argv) < 1:
        print("用法: python3 run.py [--test] <源文件> [参数 ...]", file=sys.stderr)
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
        for d in diags:
            loc = d["loc"]
            extra = f" | {d['suggestion']}" if d.get("suggestion") else ""
            print(f"{d['code']} {loc['start']}:{loc['end']} {d['message']}{extra}",
                  file=sys.stderr)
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
