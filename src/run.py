"""执行入口：编译源文件并调用 main，接真实 stdout 与退出码。

用法：
    python3 run.py <源文件> [参数 ...]

- argv（不含程序名）通过内置原语 `(argv i)` 读取。
- `print` 逐行写入真实 stdout。
- main 返回 int 作为退出码；返回 unit/None 退出码为 0。
- 有签名诊断时不执行，诊断写 stderr，退出码 1；解析失败退出码 2。
"""

from __future__ import annotations

import sys

from loader import load, LoadError
from check import check
from codegen import codegen
from vm import VM, VMRuntimeError


def main(argv: list[str]) -> int:
    if len(argv) < 1:
        print("用法: python3 run.py <源文件> [参数 ...]", file=sys.stderr)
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
            print(f"{d['code']} {loc['start']}:{loc['end']} {d['message']}", file=sys.stderr)
        return 1

    prog = codegen(ast)
    vm = VM(prog, prog_argv)
    try:
        result = vm.run()
    except VMRuntimeError as e:
        print(f"运行时错误: {e}", file=sys.stderr)
        return 1

    for line in vm.output:
        print(line)

    if isinstance(result, int) and not isinstance(result, bool):
        return result
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
