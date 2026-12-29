"""facts 序列化：固定 JSON 格式与 schema 版本。

schema 版本升级时递增 `version`；字段含义见 design-v0.1.md 第 5 节。
"""

from __future__ import annotations

import json
from typing import Any

SCHEMA_NAME = "jig/facts"
SCHEMA_VERSION = 10  # v0.47：facts 新增 diagnostic_errors 编译期诊断码目录


def to_json(facts: dict[str, Any], indent: int = 2) -> str:
    """把 facts 序列化为稳定 JSON（非 ASCII 不转义，缩进固定）。"""
    return json.dumps(facts, ensure_ascii=False, indent=indent, sort_keys=False)
