"""命令行入口：解析 → 签名检查 → 输出 facts JSON。

用法：
    python3 cli.py <源文件>
"""

from __future__ import annotations

import sys

from loader import load, LoadError
from check import check
from dump import to_json


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("用法: python3 cli.py <源文件>", file=sys.stderr)
        return 2
    try:
        ast = load(argv[1])
    except LoadError as e:
        print(f"E_LOAD {e}", file=sys.stderr)
        return 2
    facts = check(ast)
    print(to_json(facts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
