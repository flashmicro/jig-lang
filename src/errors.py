"""运行时错误类别元数据（单一来源）。

vm 解释器与 check facts 共用本模块的类别码、描述与通用修复建议，
避免两处定义漂移。类别语义见 design-v0.1.md 第 17/18 节。
"""

from __future__ import annotations

from typing import Any

# 合法运行时错误类别码
CODES = {"type", "bounds", "handle", "undefined", "divzero", "encode", "state", "runtime"}

# 每类的人类可读描述与面向 AI 的通用修复建议
INFO: dict[str, dict[str, str]] = {
    "type": {
        "description": "类型不符：实参与内置算子/形参期望的类型不一致",
        "suggestion": "核对实参类型；必要时用 to-int / to-float / to-bool / to-string / to-bytes 显式收窄后再参与运算。",
    },
    "bounds": {
        "description": "越界：下标/偏移超出数组、字符串、bytes 或缓冲区长度",
        "suggestion": "检查下标是否非负且小于对应长度；越界常出现在取首末元素、切片或缓冲区读写处。",
    },
    "handle": {
        "description": "句柄无效：系统句柄已关闭或不存在",
        "suggestion": "确认句柄来自成功的 open/创建调用，且未被提前关闭；句柄不可跨用例或跨线程复用。",
    },
    "undefined": {
        "description": "未定义或缺键：调用了不存在的函数/变量，或字典缺少该键",
        "suggestion": "核对名称拼写与作用域；字典取值前可先判断键是否存在，或改用带默认值的查询。",
    },
    "divzero": {
        "description": "除零：除数或取模基数为 0",
        "suggestion": "运算前判断分母非零；对可能为零的输入先做分支保护。",
    },
    "encode": {
        "description": "编码/解析失败：字符串解析、编解码或格式化失败",
        "suggestion": "检查输入格式是否符合期望（数字、日期、JSON、CSV、base64/hex、UTF-8 等）。",
    },
    "state": {
        "description": "状态/时序不合法：调用顺序或内部状态、参数取值范围不满足要求",
        "suggestion": "核对调用顺序与参数取值范围（成对参数、非负位移、合法枚举取值等）。",
    },
    "runtime": {
        "description": "兜底运行时错误：未能归入以上类别",
        "suggestion": "以 message 为直接线索；若可稳定归类，可在 errors.py 中补充对应类别。",
    },
}


def code_info(code: str) -> dict[str, str]:
    """取类别元数据；未知 code 归一到 runtime。"""
    return INFO[code] if code in CODES else INFO["runtime"]


def catalog() -> list[dict[str, Any]]:
    """供 facts 输出的类别对照表（按固定顺序）。"""
    return [
        {"code": code, **INFO[code]}
        for code in ("type", "bounds", "handle", "undefined", "divzero", "encode", "state", "runtime")
    ]


# 编译期诊断码（check / parse / loader）。与运行时类别并列，作为静态目录供 AI 查询。
DIAGNOSTIC_ERRORS: dict[str, dict[str, str]] = {
    "E_PARSE": {
        "description": "语法解析失败：词法、括号或顶层/表达式形式不合法",
        "suggestion": "按 message 与 loc 修正语法结构；检查括号配对、字面量与关键字写法。",
    },
    "E_SIGNATURE": {
        "description": "签名或命名冲突：类型标注缺失、结构/枚举命名冲突、变体重复、参数缺标注",
        "suggestion": "补齐类型标注，消除同名冲突与重复变体；核对 fn/struct/enum 命名。",
    },
    "E_FIELD_MISSING": {
        "description": "字段缺失：访问的字段在结构体上不存在，或对象不是结构体",
        "suggestion": "核对字段名拼写与结构体定义；确认对象确实是目标结构体类型。",
    },
    "E_TYPE_MISMATCH": {
        "description": "类型不符：实参、分支或算子运算的类型不一致（诊断带 expected/found）",
        "suggestion": "按 expected/found 核对类型；用 to-int/to-float/to-bool/to-string/to-bytes 显式收窄。",
    },
    "E_UNDEFINED": {
        "description": "未定义符号：调用或引用了不存在的函数、变量或标识符",
        "suggestion": "参考候选 related 中的相近名称；核对拼写、作用域与导入是否齐全。",
    },
    "E_BRANCH_TYPE": {
        "description": "分支类型不一致：if / match 各分支返回类型不兼容",
        "suggestion": "统一各分支返回类型，或在臂内做一致的类型转换。",
    },
    "E_CAPABILITY": {
        "description": "能力未声明：用到了未在 (needs ...) 声明的副作用档位",
        "suggestion": "在模块顶部按实际用途补充对应的 needs 档位（fs-read/fs-write/process/env/net/thread/storage/ffi）。",
    },
    "E_MATCH_EXHAUSTIVE": {
        "description": "匹配不穷尽或重复：result 缺 ok/err 臂，enum 未覆盖全部变体或臂重复",
        "suggestion": "补齐所有必备臂、去掉重复臂；枚举需覆盖列出的全部变体。",
    },
    "E_ANY_UNNARROWED": {
        "description": "any 未窄化：any 值进入数值/布尔等运算前需显式收窄",
        "suggestion": "先用 to-int/to-float/to-bool 等显式窄化，再参与对应运算。",
    },
    "E_LOAD": {
        "description": "加载失败：多文件 import 打不开、循环导入或链接错误",
        "suggestion": "核对导入相对主文件所在目录的路径，消除循环导入；确认被导入文件可解析。",
    },
}

DIAGNOSTIC_CODES = tuple(DIAGNOSTIC_ERRORS.keys())


def diagnostic_catalog() -> list[dict[str, Any]]:
    """供 facts 输出的编译期诊断码目录（固定顺序）。"""
    return [{"code": code, **DIAGNOSTIC_ERRORS[code]} for code in DIAGNOSTIC_CODES]
