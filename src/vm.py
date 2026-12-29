"""v0.1 编译器第三层（下）：栈式字节码解释器。

帧：locals dict + 操作数栈 + 返回地址。
结构体值：("struct", name, {field: value})。
"""

from __future__ import annotations

import base64
import binascii
import gzip
import csv
import ctypes
import hashlib
import hmac
import io
import tarfile
import zipfile
import random
import json
import os
import re
import subprocess
import sys
import threading
import mmap as _mmap
import socket as _socket
import time
import urllib.error
import urllib.request
from typing import Any

from fsbackend import HostFS
from errors import CODES as ERROR_CODES, code_info


def _prim_raw(x: Any, prim: str) -> bytes:
    """把 string / bytes 值统一成 raw bytes；其它类型报错。"""
    if isinstance(x, tuple) and len(x) == 2 and x[0] == "bytes":
        return x[1]
    if isinstance(x, str):
        return x.encode("utf-8")
    raise VMRuntimeError(f"{prim} 要求字符串或 bytes: {x!r}", "type",
                         {"expected": "string|bytes", "found": VM.type_name(x)})


_SQLITE = {"lib": None}
SQLITE_OK, SQLITE_ROW, SQLITE_DONE = 0, 100, 101
SQLITE_OPEN_FLAGS = 0x2 | 0x4  # READWRITE | CREATE


def _sqlite_lib():
    """惰性加载 libsqlite3 并配好签名；找不到就报运行时错误。"""
    if _SQLITE["lib"] is not None:
        return _SQLITE["lib"]
    last = None
    for name in ("libsqlite3.so.0", "libsqlite3.so", "libsqlite3.dylib", "sqlite3"):
        try:
            lib = ctypes.CDLL(name)
            break
        except OSError as exc:
            last = exc
    else:
        raise VMRuntimeError(f"找不到 libsqlite3（{last}）")
    lib.sqlite3_open_v2.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p),
                                    ctypes.c_int, ctypes.c_char_p]
    lib.sqlite3_open_v2.restype = ctypes.c_int
    lib.sqlite3_close.argtypes = [ctypes.c_void_p]
    lib.sqlite3_close.restype = ctypes.c_int
    lib.sqlite3_errmsg.argtypes = [ctypes.c_void_p]
    lib.sqlite3_errmsg.restype = ctypes.c_char_p
    lib.sqlite3_prepare_v2.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int,
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    lib.sqlite3_prepare_v2.restype = ctypes.c_int
    lib.sqlite3_step.argtypes = [ctypes.c_void_p]
    lib.sqlite3_step.restype = ctypes.c_int
    lib.sqlite3_finalize.argtypes = [ctypes.c_void_p]
    lib.sqlite3_finalize.restype = ctypes.c_int
    lib.sqlite3_changes.argtypes = [ctypes.c_void_p]
    lib.sqlite3_changes.restype = ctypes.c_int
    lib.sqlite3_column_count.argtypes = [ctypes.c_void_p]
    lib.sqlite3_column_count.restype = ctypes.c_int
    lib.sqlite3_column_name.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.sqlite3_column_name.restype = ctypes.c_char_p
    lib.sqlite3_column_type.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.sqlite3_column_type.restype = ctypes.c_int
    lib.sqlite3_column_int64.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.sqlite3_column_int64.restype = ctypes.c_longlong
    lib.sqlite3_column_double.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.sqlite3_column_double.restype = ctypes.c_double
    lib.sqlite3_column_text.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.sqlite3_column_text.restype = ctypes.c_char_p
    lib.sqlite3_column_blob.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.sqlite3_column_blob.restype = ctypes.c_void_p
    lib.sqlite3_column_bytes.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.sqlite3_column_bytes.restype = ctypes.c_int
    lib.sqlite3_bind_parameter_count.argtypes = [ctypes.c_void_p]
    lib.sqlite3_bind_parameter_count.restype = ctypes.c_int
    lib.sqlite3_bind_null.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.sqlite3_bind_null.restype = ctypes.c_int
    lib.sqlite3_bind_int64.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_longlong]
    lib.sqlite3_bind_int64.restype = ctypes.c_int
    lib.sqlite3_bind_double.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_double]
    lib.sqlite3_bind_double.restype = ctypes.c_int
    lib.sqlite3_bind_text.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p,
                                      ctypes.c_int, ctypes.c_void_p]
    lib.sqlite3_bind_text.restype = ctypes.c_int
    lib.sqlite3_bind_blob.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                      ctypes.c_int, ctypes.c_void_p]
    lib.sqlite3_bind_blob.restype = ctypes.c_int
    _SQLITE["lib"] = lib
    return lib


_SQLITE_TRANSIENT = ctypes.c_void_p(-1)   # sqlite3 让库自己复制一份值，避免悬垂指针


def _sqlite_bind(lib, stmt, params) -> list:
    """把 Jig 值按序绑到 stmt 的 ? 位上；返回需保活的 buffer 列表。"""
    n = lib.sqlite3_bind_parameter_count(stmt)
    if n != len(params):
        raise VMRuntimeError(f"SQL 需要 {n} 个参数，得到 {len(params)}")
    keep = []
    for i, v in enumerate(params, start=1):
        if v is None:
            rc = lib.sqlite3_bind_null(stmt, i)
        elif isinstance(v, bool):
            rc = lib.sqlite3_bind_int64(stmt, i, 1 if v else 0)
        elif isinstance(v, int):
            rc = lib.sqlite3_bind_int64(stmt, i, v)
        elif isinstance(v, float):
            rc = lib.sqlite3_bind_double(stmt, i, v)
        elif isinstance(v, str):
            raw = v.encode("utf-8")
            rc = lib.sqlite3_bind_text(stmt, i, raw, len(raw), _SQLITE_TRANSIENT)
        elif isinstance(v, tuple) and len(v) == 2 and v[0] == "bytes":
            blob = v[1]
            buf = ctypes.create_string_buffer(blob, len(blob)) if blob else None
            keep.append(buf)
            rc = lib.sqlite3_bind_blob(stmt, i, ctypes.cast(buf, ctypes.c_void_p) if buf else None,
                                       len(blob), _SQLITE_TRANSIENT)
        else:
            raise VMRuntimeError(f"sqlite 参数只支持 string/num/bool/bytes/unit，得到: {v!r}", "type",
                                 {"expected": "string|number|bool|bytes|unit", "found": VM.type_name(v)})
        if rc != SQLITE_OK:
            raise VMRuntimeError(f"sqlite 参数 {i} 绑定失败 rc={rc}")
    return keep


def _sqlite_err(lib, db, rc: int) -> str:
    msg = lib.sqlite3_errmsg(db) if db else None
    text = msg.decode("utf-8", "replace") if msg else "未知错误"
    return f"sqlite rc={rc}: {text}"


class VMRuntimeError(Exception):
    """运行时异常。`code` 为可机读错误类别，便于 AI 程序化解析并自动重试修复。

    类别码：
    - type      类型不符（要求某类型，得到另一类型）
    - bounds    下标/长度/偏移越界
    - handle    系统句柄无效、已关闭或不存在
    - undefined 未定义的函数/变量/键
    - divzero   除零 / 取模除零
    - encode    编码 / 解析 / 格式转换失败
    - state     调用时序或内部状态不合法（如通道已关闭、map 键值不成对）
    - runtime   兜底：未能归入以上类别
    """

    CODES = ERROR_CODES

    # 关键词兜底归类：调用方未显式传 code 时按消息特征推断；显式传入的类别优先。
    _ENC_KEYS = ("解析失败", "不是合法 UTF-8", "解码", "格式失败", "date-format 失败",
                 "date-parse", "csv-parse", "base64", "hex-decode", "gzip-decompress",
                 "json-dumps 失败", "json-dumps-indent 失败")
    _STATE_KEYS = ("偶数个", "不可比较", "位移量不能为负", "等级只能是", "宽度只支持",
                   "通道已关闭", "不能作为函数值传参", "不在当前作用域", "调用深度")
    _HANDLE_KEYS = ("句柄", "已关闭或不存在")

    @staticmethod
    def _infer_code(message: str) -> str:
        m = message
        if "除零" in m or "取模除零" in m:
            return "divzero"
        if "越界" in m or "下标" in m:
            return "bounds"
        if "未定义" in m or "缺键" in m:
            return "undefined"
        if any(k in m for k in VMRuntimeError._HANDLE_KEYS):
            return "handle"
        if any(k in m for k in VMRuntimeError._ENC_KEYS):
            return "encode"
        if any(k in m for k in VMRuntimeError._STATE_KEYS):
            return "state"
        if any(k in m for k in ("要求", "得到", "不是", "必须是", "只支持", "应为")):
            return "type"
        return "runtime"

    def __init__(self, message: str, code: str | None = None, detail: Any = None):
        super().__init__(message)
        self.message = message
        inferred = self._infer_code(message) if code is None else code
        self.code = inferred if inferred in self.CODES else "runtime"
        self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"code": self.code, "message": self.message,
                             "suggestion": code_info(self.code)["suggestion"]}
        if self.detail is not None:
            d["detail"] = self.detail
        return d


class _Chan:
    """v0.32：有界/无界通道。cap<=0 表示无界；close 后 send 报错、recv 排空后走 closed。"""

    def __init__(self, cap: int):
        self.cap = cap
        self.q: list[Any] = []
        self.closed = False
        self.cv = threading.Condition()

    def send(self, v: Any) -> None:
        with self.cv:
            while self.cap > 0 and len(self.q) >= self.cap and not self.closed:
                self.cv.wait()
            if self.closed:
                raise VMRuntimeError("chan-send 失败：通道已关闭", "state",
                                     {"constraint": "channel-open"})
            self.q.append(v)
            self.cv.notify_all()

    def recv(self) -> tuple[bool, Any]:
        with self.cv:
            while not self.q and not self.closed:
                self.cv.wait()
            if self.q:
                v = self.q.pop(0)
                self.cv.notify_all()
                return True, v
            return False, None

    def close(self) -> None:
        with self.cv:
            self.closed = True
            self.cv.notify_all()



YAML_INT = re.compile(r"-?\d+$")
YAML_FLOAT = re.compile(r"-?\d+\.\d+([eE][-+]?\d+)?$|-?\d+[eE][-+]?\d+$")


def _yaml_strip_comment(line: str) -> str:
    """去掉行尾注释：引号外、且 # 前面是空白（或行首）才算注释，`a#b` 里的 # 属于值。"""
    out = []
    quote = None
    for idx_ch, ch in enumerate(line):
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            out.append(ch)
        elif ch == "#" and (idx_ch == 0 or line[idx_ch - 1] in " \t"):
            break
        else:
            out.append(ch)
    return "".join(out).rstrip()


def _yaml_unquote(s: str) -> str:
    if len(s) >= 2 and s[0] == s[-1] == '"':
        body = s[1:-1]
        return (body.replace("\\", "\x00").replace('\\"', '"').replace("\x00", "\\")
                .replace("\\n", "\n"))
    if len(s) >= 2 and s[0] == s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def _yaml_split_flow(body: str) -> list[str]:
    parts, buf, quote, depth = [], [], None, 0
    for ch in body:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            buf.append(ch)
        elif ch in "[{":
            depth += 1
            buf.append(ch)
        elif ch in "]}":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip() != ""]


def _yaml_flow_balanced(text: str) -> bool:
    """流式集合的括号是否配平（跳过引号内的括号）。"""
    depth, quote = 0, None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
    return depth <= 0


def _yaml_flow_text(lines: list[str], start: int, text: str) -> tuple[str, int]:
    """流式集合跨行时向后接续，直到括号配平；返回 (拼好的文本, 下一个待读行号)。"""
    j = start
    while not _yaml_flow_balanced(text) and j < len(lines):
        text = text + " " + _yaml_strip_comment(lines[j]).strip()
        j += 1
    return text, j


def _yaml_scalar(text: str) -> Any:
    s = text.strip()
    if s == "":
        return None
    if s[0] in "\"'" and len(s) >= 2 and s[-1] == s[0]:
        return _yaml_unquote(s)
    if s.startswith("[") and s.endswith("]"):
        return [_yaml_scalar(x) for x in _yaml_split_flow(s[1:-1])]
    if s.startswith("{") and s.endswith("}"):
        out: dict[str, Any] = {}
        for part in _yaml_split_flow(s[1:-1]):
            k, _, v = part.partition(":")
            out[_yaml_unquote(k.strip())] = _yaml_scalar(v)
        return out
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "~"):
        return None
    if YAML_INT.match(s):
        return int(s)
    if YAML_FLOAT.match(s):
        return float(s)
    return s


YAML_KEY = re.compile(r"[A-Za-z0-9_.\-]+$")


def _yaml_is_item(body: str) -> bool:
    """块列表项判定：`- x` 或独占的 `-`（空项，值在更深的缩进块里）。"""
    return body == "-" or body.startswith("- ")


def _yaml_item_text(body: str) -> str:
    """去掉列表项前缀 `-` / `- ` 后的剩余文本。"""
    return "" if body == "-" else body[2:]


def _yaml_map_entry_key(text: str) -> str | None:
    """若文本是 `key: ...` 形式（冒号后为空格或行尾、键不含空格），返回键名。"""
    quote = None
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            continue
        if ch == ":" and (i + 1 == len(text) or text[i + 1] in " \t"):
            key = text[:i].strip()
            return key if YAML_KEY.match(key) else None
    return None


def _yaml_indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


YAML_BLOCK_HEADER = re.compile(r"[|>]([+-]?)([1-9]?)")


def _yaml_block_scalar(lines: list[str], idx: int, key_indent: int,
                       header: str) -> tuple[str, int]:
    """`|` / `>` 块标量：按缩进取块、literal 保留换行、folded 折成空格；支持 -/+ 与显式缩进数字。"""
    m = YAML_BLOCK_HEADER.fullmatch(header.strip())
    if not m:
        raise ValueError(f"多行标量头部非法: {header!r}")
    chomp, digits = m.group(1), m.group(2)
    folded = header.strip()[0] == ">"

    raw_lines: list[str] = []
    while idx < len(lines):
        line = lines[idx]
        if line.strip() == "":
            raw_lines.append("")
            idx += 1
            continue
        if _yaml_indent(line) <= key_indent:
            break
        raw_lines.append(line)
        idx += 1

    if digits:
        content_indent = key_indent + int(digits)
    else:
        content_indent = min((_yaml_indent(l) for l in raw_lines if l.strip() != ""),
                             default=key_indent + 1)
    body = [l[content_indent:] if len(l) >= content_indent else "" for l in raw_lines]

    if not folded:
        text = "".join(l + "\n" for l in body)
    else:
        out: list[str] = []
        for line in body:
            if line == "":
                out.append("\n")          # 空行顶替折行空格，原样留一个换行
            else:
                if out and not out[-1].endswith("\n"):
                    out.append(" ")
                out.append(line)
        text = "".join(out) + ("\n" if body else "")

    # 尾部的空行先摘掉，再按 chomping 决定补几个换行
    stripped = text.rstrip("\n")
    if chomp == "-":
        return stripped, idx
    if chomp == "+":
        return text, idx
    return (stripped + "\n") if stripped else "", idx


YAML_ANCHOR_RE = re.compile(r"&([A-Za-z0-9_.\-]+)[ \t]*(.*)$", re.S)


def _yaml_split_anchor(text: str) -> tuple[str | None, str]:
    """拆出值前面的 `&名字`，返回 (锚点名或 None, 剩余值文本)。"""
    stripped = text.strip()
    if not stripped.startswith("&"):
        return None, stripped
    m = YAML_ANCHOR_RE.match(stripped)
    if not m:
        raise ValueError(f"锚点名非法: {stripped!r}")
    return m.group(1), m.group(2).strip()


def _yaml_value(text: str, anchors: dict[str, Any]) -> Any:
    """标量/别名：`*名字` 走锚点表，其余按标量解析。"""
    t = text.strip()
    if t.startswith("*"):
        name = t[1:].strip()
        if name not in anchors:
            raise ValueError(f"未定义锚点: *{name}")
        return anchors[name]
    return _yaml_scalar(t)


def _yaml_merge_into(result: dict[str, Any], val: Any) -> None:
    """`<<: *base` 合并：显式键优先，先出现的来源优先（setdefault 语义）。"""
    srcs = val if isinstance(val, list) else [val]
    for src in srcs:
        if not isinstance(src, dict):
            raise ValueError("<< 合并值必须是映射或映射数组")
        for k, v in src.items():
            result.setdefault(k, v)


def _yaml_parse_block(lines: list[str], idx: int, indent: int,
                      anchors: dict[str, Any]) -> tuple[Any, int]:
    """按缩进解析一段 block：首个内容行是列表项当列表，否则当映射。anchors 跨块共享。"""
    while idx < len(lines) and _yaml_strip_comment(lines[idx]).strip() == "":
        idx += 1
    if idx >= len(lines) or _yaml_indent(lines[idx]) < indent:
        return None, idx
    if _yaml_is_item(_yaml_strip_comment(lines[idx]).lstrip(" ")):
        items: list[Any] = []
        while idx < len(lines):
            raw = _yaml_strip_comment(lines[idx])
            if raw.strip() == "":
                idx += 1
                continue
            if _yaml_indent(raw) < indent or not _yaml_is_item(raw.lstrip(" ")):
                break
            item_ind = _yaml_indent(raw)
            aname, item = _yaml_split_anchor(_yaml_item_text(raw.lstrip(" ")))
            if item.strip() == "":
                # 空项 / `- &a`：值在更深的缩进块里
                val, idx = _yaml_parse_block(lines, idx + 1, item_ind + 2, anchors)
            elif item.strip()[0] in "|>":
                # `- |` / `- >`：块标量，内容缩进比 "-" 列更深即可
                val, idx = _yaml_block_scalar(lines, idx + 1, item_ind, item.strip())
            elif _yaml_map_entry_key(item) is not None or item.lstrip(" ").startswith("- "):
                # 列表项本身是映射或列表：首行按 key_ind 缩进重排，
                # 后续更深/同深续行一起喂回 _yaml_parse_block（同列的下一个 '- ' 才结束本项）
                key_ind = item_ind + 2
                entry = [" " * key_ind + item]
                idx += 1
                while idx < len(lines):
                    r = _yaml_strip_comment(lines[idx])
                    if r.strip() == "":
                        idx += 1
                        continue
                    if _yaml_indent(r) < key_ind:
                        break
                    if _yaml_indent(r) == item_ind and _yaml_is_item(r.lstrip(" ")):
                        break
                    entry.append(r)
                    idx += 1
                val, _ = _yaml_parse_block(entry, 0, key_ind, anchors)
            else:
                nxt = idx + 1
                if item.strip()[0] in "[{":
                    item, nxt = _yaml_flow_text(lines, nxt, item.strip())
                val = _yaml_value(item, anchors)
                idx = nxt
            if aname is not None:
                anchors[aname] = val
            items.append(val)
        return items, idx

    result: dict[str, Any] = {}
    while idx < len(lines):
        raw = _yaml_strip_comment(lines[idx])
        if raw.strip() == "":
            idx += 1
            continue
        ind = _yaml_indent(raw)
        if ind < indent:
            break
        if ind > indent:
            raise ValueError(f"第 {idx + 1} 行缩进异常")
        content = raw.strip()
        if _yaml_is_item(content):
            break
        if ":" not in content:
            raise ValueError(f"第 {idx + 1} 行缺少冒号: {content!r}")
        key, _, rest = content.partition(":")
        key = _yaml_unquote(key.strip())
        if key == "":
            raise ValueError(f"第 {idx + 1} 行键为空")
        aname, rest = _yaml_split_anchor(rest)
        if rest != "" and rest[0] in "|>":
            val, idx = _yaml_block_scalar(lines, idx + 1, ind, rest)
        elif rest != "":
            nxt = idx + 1
            if rest[0] in "[{":
                rest, nxt = _yaml_flow_text(lines, nxt, rest)
            val = _yaml_value(rest, anchors)
            idx = nxt
        else:
            # 空值（或 `&a` 后直接缩进块）：后面缩进更深 → 子 block（映射或列表）；否则 null
            j = idx + 1
            while j < len(lines) and _yaml_strip_comment(lines[j]).strip() == "":
                j += 1
            if j < len(lines):
                jind = _yaml_indent(lines[j])
                jbody = _yaml_strip_comment(lines[j]).lstrip(" ")
                if jind > ind or (jind == ind and _yaml_is_item(jbody)):
                    val, idx = _yaml_parse_block(lines, j, jind, anchors)
                else:
                    val, idx = None, idx + 1
            else:
                val, idx = None, idx + 1
        if aname is not None:
            anchors[aname] = val
        if key == "<<":
            _yaml_merge_into(result, val)
        else:
            result[key] = val
    return result, idx


def parse_yaml_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """取文首 --- 包裹的 frontmatter，返回 (字段 dict, 正文)。失败抛 ValueError。

    支持子集：key: 标量 / 嵌套映射（缩进）/ 块列表（- 项，含项内嵌列表、项后块标量 `- |`）/
    行内 [a, b] / 引号 / true|false|null|~ / 整数小数 / 块标量 `|` `>`（含 - + 与显式缩进）/
    # 注释（引号外）/ 锚点 `&a` 与别名 `*a`、`<<: *a` 合并键。多文档请用 `parse_yaml_documents`。
    """
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError("缺少 frontmatter（首行应为 ---）")
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "..."):
            end = i
            break
    if end is None:
        raise ValueError("frontmatter 未闭合（找不到结束的 ---）")
    fields, _ = _yaml_parse_block(lines[1:end], 0, 0, {})
    if fields is None:
        fields = {}
    if not isinstance(fields, dict):
        raise ValueError("frontmatter 顶层不是映射")
    return fields, "\n".join(lines[end + 1:])


def parse_yaml_documents(text: str) -> list[Any]:
    """多文档 YAML 流：按 `---` 起、`...` 止切分，逐文档解析（锚点不跨文档）。"""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    docs: list[list[str]] = []
    cur: list[str] = []
    for line in text.split("\n"):
        s = line.strip()
        if s == "---" or s == "...":
            docs.append(cur)
            cur = []
            continue
        cur.append(line)
    docs.append(cur)

    out: list[Any] = []
    for i, doc in enumerate(docs):
        if all(l.strip() == "" or l.strip().startswith("#") for l in doc):
            continue
        try:
            val, _ = _yaml_parse_block(doc, 0, 0, {})
        except ValueError as e:
            raise ValueError(f"第 {len(out) + 1} 个文档: {e}") from e
        out.append(val)
    return out


def yaml_to_value(v: Any) -> Any:
    """解析结果 → VM 值：dict→map、list→array，其余原样。"""
    if isinstance(v, dict):
        return ("map", {k: yaml_to_value(x) for k, x in v.items()})
    if isinstance(v, list):
        return [yaml_to_value(x) for x in v]
    return v


def value_to_json(v: Any, seen: set[int] | None = None) -> Any:
    """语言值 → JSON 值：map/struct→object、array→array、unit→null；循环引用抛 ValueError。"""
    if seen is None:
        seen = set()
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (list, tuple)):
        if id(v) in seen:
            raise ValueError("循环引用")
        seen.add(id(v))
        try:
            if isinstance(v, list):
                return [value_to_json(x, seen) for x in v]
            if v[0] == "map":
                return {str(k): value_to_json(x, seen) for k, x in v[1].items()}
            if v[0] == "struct":
                return {str(k): value_to_json(x, seen) for k, x in v[2].items()}
            if v[0] in ("ok", "err"):
                return {v[0]: value_to_json(v[1], seen)}
            if v[0] == "variant":
                if not v[3]:
                    return {"enum": v[1], "tag": v[2]}
                return {"enum": v[1], "tag": v[2],
                        "payload": [value_to_json(x, seen) for x in v[3]]}
        finally:
            seen.discard(id(v))
    raise ValueError(f"无法序列化的值: {v!r}")


def json_to_value(v: Any) -> Any:
    """JSON 值 → 语言值：object→map、array→array、null→unit，数字/串/布尔原样。"""
    if isinstance(v, dict):
        return ("map", {str(k): json_to_value(x) for k, x in v.items()})
    if isinstance(v, list):
        return [json_to_value(x) for x in v]
    if isinstance(v, bool) or v is None or isinstance(v, (int, float, str)):
        return v
    return None


# 单行上限：readline 读到此长度仍无换行即判定超长行（1 MiB）
LINE_LIMIT = 1 << 20


class VM:
    def __init__(self, prog: dict[str, Any], argv: list[str] | None = None,
                 stdin: Any = None, env: dict[str, str] | None = None,
                 shared: dict[str, Any] | None = None,
                 step_limit: int = 2_000_000,
                 call_depth_limit: int = 256,
                 clock: float | None = None,
                 seed: int | None = None,
                 fs: Any = None):
        self.prog = prog
        self.functions = prog["functions"]
        self.structs = prog["structs"]
        self.output: list[str] = []
        self.asserts: list[dict[str, Any]] = []
        self.stack: list[Any] = []
        # 调用栈：(func_name, pc, locals, stack)
        self.calls: list[tuple[str, int, dict[str, Any], list[Any]]] = []
        self.locals: dict[str, Any] = {}
        self.pc = 0
        self.func = ""
        self.argv: list[str] = list(argv or [])
        self.stdin = stdin if stdin is not None else sys.stdin
        self.env: dict[str, str] = dict(env or {})
        # 确定性环境：virtual_clock 为 None 时走真实墙钟；注入后 now/advance 均用虚拟时钟，
        # sleep-ms 只推进虚拟时钟、不真实睡眠。seed 不为 None 时固定随机种子。
        self.virtual_clock: float | None = float(clock) if clock is not None else None
        # 可注入文件系统后端：默认宿主真实磁盘；测试隔离时注入 MemFS，
        # 读写不碰宿主磁盘、用例互不污染。
        self.fs = fs if fs is not None else HostFS()
        # 流式读句柄表：句柄值只暴露整数 id，真文件对象留在 VM 里，避免被 to-string/eq 触碰
        self.readers: dict[int, Any] = {}
        # 独占文件锁句柄（fcntl.flock）：锁必须活在本进程，不能像 exec 那样交给子进程
        self.locks: dict[int, Any] = {}
        self.next_reader = 1
        # v0.32：系统能力句柄表（mmap / 视图 / socket / 通道 / 线程），句柄只暴露整数 id。
        # 线程共享同一份表与同一个计数器，否则子线程拿不到父线程创建的句柄。
        self.shared: dict[str, Any] = shared if shared is not None else {
            "mmaps": {}, "views": {}, "sockets": {}, "chans": {}, "threads": {},
            "ffi_libs": {}, "ffi_fns": {}, "bufs": {}, "n": 1,
            "rand": random.Random(), "dbs": {},
        }
        if seed is not None:
            self.shared["rand"].seed(seed)
        # 有界性兜底：单跑指令步数上限与调用深度上限，超限转为结构化运行时错误，
        # 避免 AI 生成的死循环 / 失控递归把 runner 挂住。可用构造参数覆盖。
        self.step_limit = step_limit
        self.call_depth_limit = call_depth_limit
        self.step_count = 0

    def run(self, entry: str | None = None, argv: list[str] | None = None,
            stdin: Any = None, env: dict[str, str] | None = None) -> Any:
        if argv is not None:
            self.argv = list(argv)
        if stdin is not None:
            self.stdin = stdin
        if env is not None:
            self.env = dict(env)
        entry = entry or self.prog.get("entry")
        if entry is None:
            return None
        self.call(entry, [])
        result = self.stack[-1] if self.stack else None
        return result

    def _new_handle(self) -> int:
        self.shared["n"] += 1
        return self.shared["n"]

    @staticmethod
    def _reader_id(prim: str, h: Any, tag: str | None) -> int | None:
        if not (isinstance(h, tuple) and h[0] in ("reader", "binreader")):
            raise VMRuntimeError(f"{prim} 要求 {tag or 'reader/binreader'} 句柄: {h!r}", "handle",
                                 {"expected": "handle", "found": VM.type_name(h)})
        if tag is not None and h[0] != tag:
            raise VMRuntimeError(f"{prim} 要求 {tag} 句柄，得到 {h[0]}: {h!r}", "handle",
                                 {"expected": tag, "found": h[0], "handle_id": h[1]})
        return h[1]

    # ---------- v0.34 批4：极简 HTTP/1.1 服务端 ----------
    def _http_read_request(self, conn):
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = conn.recv(8192)
            if not chunk:
                return None
            buf += chunk
            if len(buf) > (1 << 20):
                return None
        head, _, rest = buf.partition(b"\r\n\r\n")
        lines = head.decode("utf-8", "replace").split("\r\n")
        parts = (lines[0] if lines else "").split(" ")
        if len(parts) < 2:
            return None
        method, path = parts[0], parts[1]
        headers = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        try:
            clen = int(headers.get("content-length", "0") or 0)
        except ValueError:
            clen = 0
        body = rest
        while len(body) < clen:
            chunk = conn.recv(min(65536, clen - len(body)))
            if not chunk:
                break
            body += chunk
        return ("map", {"method": method, "path": path,
                        "headers": ("map", headers), "body": ("bytes", body)})

    def _http_write_response(self, conn, res):
        status, body, extra = 500, b"", {}
        if isinstance(res, str):
            status, body = 200, res.encode("utf-8")
        elif isinstance(res, tuple) and len(res) == 2 and res[0] == "map":
            d = res[1]
            try:
                status = int(d.get("status", 200))
            except (TypeError, ValueError):
                status = 500
            b = d.get("body", "")
            if isinstance(b, tuple) and b and b[0] == "bytes":
                body = b[1]
            elif isinstance(b, str):
                body = b.encode("utf-8")
            h = d.get("headers")
            if isinstance(h, tuple) and len(h) == 2 and h[0] == "map":
                extra = h[1]
        reason = {200: "OK", 201: "Created", 204: "No Content",
                  400: "Bad Request", 403: "Forbidden", 404: "Not Found",
                  500: "Internal Server Error"}.get(status, "OK")
        if status == 204:
            body = b""
        lines = [f"HTTP/1.1 {status} {reason}",
                 f"Content-Length: {len(body)}", "Connection: close"]
        for k, v in extra.items():
            if str(k).lower() not in ("content-length", "connection"):
                lines.append(f"{k}: {v}")
        conn.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body)

    def _http_serve(self, host, port, hname, max_requests):
        if hname not in self.functions:
            raise VMRuntimeError(f"http-serve 要求 handler 函数名，未定义: {hname}")
        reqs = []
        srv = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        srv.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
        try:
            srv.bind((str(host), int(port)))
            srv.listen(16)
            n = 0
            while max_requests <= 0 or n < max_requests:
                conn, _addr = srv.accept()
                try:
                    conn.settimeout(10.0)
                    req = self._http_read_request(conn)
                    if req is None:
                        self._http_write_response(conn, ("map", {"status": 400, "body": ""}))
                    else:
                        self.call(hname, [req])
                        self._http_write_response(conn, self.stack.pop())
                        reqs.append(req)
                finally:
                    conn.close()
                n += 1
        finally:
            srv.close()
        return reqs

    def call(self, name: str, args: list[Any],
             env: dict[str, list[Any]] | None = None) -> None:
        if name not in self.functions:
            raise VMRuntimeError(f"未定义函数: {name}", "undefined", {"name": name})
        if len(self.calls) >= self.call_depth_limit:
            raise VMRuntimeError(
                f"调用深度超过上限 {self.call_depth_limit}（可能是无限递归）", "state",
                {"constraint": "call-depth", "limit": self.call_depth_limit})
        saved = (self.func, self.pc, dict(self.locals), list(self.stack))
        self.calls.append(saved)
        self.func = name
        self.pc = 0
        self.locals = dict(env) if env else {}   # 捕获的 cell 进帧；参数 STORE 会覆盖同名项
        self.stack = list(args)
        self.step()

    def step(self) -> None:
        instrs = self.functions[self.func]
        while True:
            if self.pc >= len(instrs):
                return
            self.step_count += 1
            if self.step_count > self.step_limit:
                raise VMRuntimeError(
                    f"指令步数超过上限 {self.step_limit}（可能是死循环）")
            op = instrs[self.pc]
            self.pc += 1
            self.execute(op)
            if op[0] == "RET":
                return

    def execute(self, op: tuple[Any, ...]) -> None:
        code = op[0]
        if code == "PUSH":
            self.stack.append(op[1])
        elif code == "LOAD":
            if op[1] not in self.locals:
                raise VMRuntimeError(f"未定义局部变量: {op[1]}", "undefined", {"name": op[1]})
            self.stack.append(self.locals[op[1]][0])
        elif code == "STORE":
            v = self.stack.pop()
            cell = self.locals.get(op[1])
            if cell is None:
                self.locals[op[1]] = [v]      # 每个局部变量一个 cell（list 单元素），闭包共享它
            else:
                cell[0] = v                    # 已存在则写穿（闭包按引用捕获）
        elif code == "DECL":
            self.locals.setdefault(op[1], [None])   # 先立 cell：让自递归 lambda 能捕获到自己
        elif code == "MAKE_CLOSURE":
            _, name, free = op
            env: dict[str, list[Any]] = {}
            for n in free:
                cell = self.locals.get(n)
                if cell is None:
                    raise VMRuntimeError(f"闭包捕获失败：{n} 不在当前作用域", "undefined",
                                         {"name": n})
                env[n] = cell
            self.stack.append(("fn", name, env))
        elif code == "PUSH_FN":
            self.stack.append(("fn", op[1], None))
        elif code == "CALL_VALUE":
            arity = op[1]
            args = [self.stack.pop() for _ in range(arity)][::-1]
            fnv = self.stack.pop()
            if not (isinstance(fnv, tuple) and fnv[0] == "fn"):
                raise VMRuntimeError(f"call 要求函数值，得到: {fnv!r}", "type",
                                     {"expected": "function", "found": VM.type_name(fnv)})
            if fnv[1] == "assert-eq":
                raise VMRuntimeError("assert-eq/print 等内置名不能作为函数值传参", "state",
                                     {"constraint": "builtin-not-callable-value"})
            self.call(fnv[1], args, fnv[2] if len(fnv) > 2 else None)
        elif code == "CALL":
            _, name, arity = op
            args = [self.stack.pop() for _ in range(arity)][::-1]
            if name == "print":
                self.output.append(self.display(args[0]))
                self.stack.append(None)
            elif name == "argv":
                idx = args[0]
                if not isinstance(idx, int) or idx < 0 or idx >= len(self.argv):
                    raise VMRuntimeError(f"argv 越界: {idx}（共 {len(self.argv)} 个）", "bounds",
                                         {"index": idx, "length": len(self.argv)})
                self.stack.append(self.argv[idx])
            elif name == "argc":
                self.stack.append(len(self.argv))
            elif name == "assert-eq":
                ok = args[0] == args[1]
                self.asserts.append({"ok": ok, "values": args})
                if not ok:
                    raise VMRuntimeError(f"assert-eq 失败: {args[0]} != {args[1]}")
                self.stack.append(None)
            else:
                self.call(name, args)
        elif code == "RET":
            self.return_from()
        elif code == "JMP":
            self.pc += op[1]
        elif code == "JIF":
            cond = self.stack.pop()
            if not cond:
                self.pc += op[1]
        elif code == "NEW_STRUCT":
            _, name, arity = op
            vals = [self.stack.pop() for _ in range(arity)][::-1]
            fields = list(self.structs[name].keys())
            self.stack.append(("struct", name, dict(zip(fields, vals))))
        elif code == "NEW_VARIANT":
            _, enum_name, variant, arity = op
            vals = [self.stack.pop() for _ in range(arity)][::-1]
            self.stack.append(("variant", enum_name, variant, vals))
        elif code == "VARIANT_TAG":
            v = self.stack.pop()
            self.stack.append(v[2] if isinstance(v, tuple) and v[0] == "variant" else None)
        elif code == "VARIANT_FIELD":
            _, j = op
            v = self.stack.pop()
            vals = v[3] if isinstance(v, tuple) and v[0] == "variant" else []
            self.stack.append(vals[j] if j < len(vals) else None)
        elif code == "OK":
            v = self.stack.pop()
            self.stack.append(("ok", v))
        elif code == "ERR":
            v = self.stack.pop()
            self.stack.append(("err", v))
        elif code == "IS_OK":
            r = self.stack.pop()
            self.stack.append(isinstance(r, tuple) and r[0] == "ok")
        elif code == "UNWRAP":
            r = self.stack.pop()
            if not (isinstance(r, tuple) and r[0] == "ok"):
                raise VMRuntimeError(f"unwrap 失败: {r}")
            self.stack.append(r[1])
        elif code == "UNWRAP_ERR":
            r = self.stack.pop()
            if not (isinstance(r, tuple) and r[0] == "err"):
                raise VMRuntimeError(f"unwrap-err 失败（结果为 ok）: {r}")
            self.stack.append(r[1])
        elif code == "RESULT_OK":
            r = self.stack.pop()
            self.stack.append(r[1] if isinstance(r, tuple) and r[0] == "ok" else None)
        elif code == "RESULT_ERR":
            r = self.stack.pop()
            self.stack.append(r[1] if isinstance(r, tuple) and r[0] == "err" else None)
        elif code == "NEW_ARRAY":
            _, arity = op
            vals = [self.stack.pop() for _ in range(arity)][::-1]
            self.stack.append(vals)
        elif code == "INDEX":
            idx = self.stack.pop()
            arr = self.stack.pop()
            if not isinstance(arr, list):
                raise VMRuntimeError(f"索引对象不是数组: {arr}", "type",
                                     {"expected": "array", "found": VM.type_name(arr)})
            if not isinstance(idx, int) or idx < 0 or idx >= len(arr):
                raise VMRuntimeError(f"索引越界: {idx} / {len(arr)}", "bounds",
                                     {"index": idx, "length": len(arr)})
            self.stack.append(arr[idx])
        elif code == "PUSH_ARR":
            val, arr = self.stack.pop(), self.stack.pop()
            if not isinstance(arr, list):
                raise VMRuntimeError(f"push 目标不是数组: {arr}", "type",
                                     {"expected": "array", "found": VM.type_name(arr)})
            arr.append(val)
            self.stack.append(None)
        elif code == "ARR_SET":
            val, idx, arr = self.stack.pop(), self.stack.pop(), self.stack.pop()
            if not isinstance(arr, list):
                raise VMRuntimeError(f"arr-set 目标不是数组: {arr}", "type",
                                     {"expected": "array", "found": VM.type_name(arr)})
            if not isinstance(idx, int) or idx < 0 or idx >= len(arr):
                raise VMRuntimeError(f"arr-set 索引越界: {idx}", "bounds",
                                     {"index": idx, "length": len(arr)})
            arr[idx] = val
            self.stack.append(None)
        elif code == "ARR_LEN":
            arr = self.stack.pop()
            if not isinstance(arr, list):
                raise VMRuntimeError(f"arr-len 要求数组: {arr}", "type",
                                     {"expected": "array", "found": VM.type_name(arr)})
            self.stack.append(len(arr))
        elif code == "NEW_MAP":
            n = op[1] if len(op) > 1 else 0
            if n:
                if n % 2 != 0:
                    raise VMRuntimeError("map 构造需要偶数个参数（键值成对）", "state",
                                         {"constraint": "even-pairs", "count": n})
                vals = [self.stack.pop() for _ in range(n)][::-1]
                d: dict[Any, Any] = {}
                for i in range(0, n, 2):
                    key = vals[i]
                    if not isinstance(key, str):
                        raise VMRuntimeError(f"map 键必须是字符串: {key!r}", "type",
                                             {"expected": "string", "found": VM.type_name(key)})
                    d[key] = vals[i + 1]
                self.stack.append(("map", d))
            else:
                self.stack.append(("map", {}))
        elif code == "MAP_GET":
            key, m = self.stack.pop(), self.stack.pop()
            if not (isinstance(m, tuple) and m[0] == "map"):
                raise VMRuntimeError(f"map-get 要求字典: {m}", "type",
                                     {"expected": "map", "found": VM.type_name(m)})
            if key not in m[1]:
                raise VMRuntimeError(f"map-get 缺键: {key!r}", "undefined", {"key": key})
            self.stack.append(m[1][key])
        elif code == "MAP_SET":
            val, key, m = self.stack.pop(), self.stack.pop(), self.stack.pop()
            if not (isinstance(m, tuple) and m[0] == "map"):
                raise VMRuntimeError(f"map-set 要求字典: {m}", "type",
                                     {"expected": "map", "found": VM.type_name(m)})
            m[1][key] = val
            self.stack.append(None)
        elif code == "MAP_HAS":
            key, m = self.stack.pop(), self.stack.pop()
            if not (isinstance(m, tuple) and m[0] == "map"):
                raise VMRuntimeError(f"map-has 要求字典: {m}", "type",
                                     {"expected": "map", "found": VM.type_name(m)})
            self.stack.append(key in m[1])
        elif code == "MAP_KEYS":
            m = self.stack.pop()
            if not (isinstance(m, tuple) and m[0] == "map"):
                raise VMRuntimeError(f"map-keys 要求字典: {m}", "type",
                                     {"expected": "map", "found": VM.type_name(m)})
            self.stack.append([str(k) for k in m[1].keys()])
        elif code == "STR_COMPARE":
            b, a = self.stack.pop(), self.stack.pop()
            if not isinstance(a, str) or not isinstance(b, str):
                raise VMRuntimeError(f"str-compare 要求两个字符串: {a!r} {b!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(a), VM.type_name(b)]})
            self.stack.append((a > b) - (a < b))
        elif code == "ARR_CONTAINS":
            v, arr = self.stack.pop(), self.stack.pop()
            if not isinstance(arr, list):
                raise VMRuntimeError(f"arr-contains 要求数组: {arr}", "type",
                                     {"expected": "array", "found": VM.type_name(arr)})
            self.stack.append(any(v == x for x in arr))
        elif code == "DATE_FORMAT":
            fmt, ts = self.stack.pop(), self.stack.pop()
            if isinstance(ts, bool) or not isinstance(ts, (int, float)):
                raise VMRuntimeError(f"date-format 要求时间戳数字: {ts!r}", "type",
                                     {"expected": "number", "found": VM.type_name(ts)})
            if not isinstance(fmt, str):
                raise VMRuntimeError(f"date-format 要求格式字符串: {fmt!r}", "type",
                                     {"expected": "string", "found": VM.type_name(fmt)})
            try:
                self.stack.append(time.strftime(fmt, time.localtime(ts)))
            except (ValueError, OSError) as e:
                raise VMRuntimeError(f"date-format 失败: {e}", "encode",
                                     {"format": "date", "stage": "encode"}) from None
        elif code == "DATE_PARSE":
            fmt, text = self.stack.pop(), self.stack.pop()
            if not isinstance(fmt, str) or not isinstance(text, str):
                raise VMRuntimeError(f"date-parse 要求两个字符串: {text!r} {fmt!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(text), VM.type_name(fmt)]})
            try:
                self.stack.append(("ok", time.mktime(time.strptime(text, fmt))))
            except (ValueError, OverflowError) as e:
                self.stack.append(("err", str(e)))
        elif code == "BASE64_ENCODE":
            x = self.stack.pop()
            if isinstance(x, tuple) and len(x) == 2 and x[0] == "bytes":
                raw = x[1]
            elif isinstance(x, str):
                raw = x.encode("utf-8")
            else:
                raise VMRuntimeError(f"base64-encode 要求字符串或 bytes: {x!r}", "type",
                                     {"expected": "string|bytes", "found": VM.type_name(x)})
            self.stack.append(base64.b64encode(raw).decode("ascii"))
        elif code == "BASE64_DECODE":
            s0 = self.stack.pop()
            if not isinstance(s0, str):
                raise VMRuntimeError(f"base64-decode 要求字符串: {s0!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s0)})
            padded = s0 + "=" * (-len(s0) % 4)
            try:
                self.stack.append(("ok", ("bytes", base64.b64decode(padded, validate=True))))
            except (binascii.Error, ValueError) as e:
                self.stack.append(("err", str(e)))
        elif code == "MD5":
            self.stack.append(hashlib.md5(_prim_raw(self.stack.pop(), "md5")).hexdigest())
        elif code == "GZIP_COMPRESS":
            x = self.stack.pop()
            if isinstance(x, tuple) and len(x) == 2 and x[0] == "bytes":
                raw = x[1]
            elif isinstance(x, str):
                raw = x.encode("utf-8")
            else:
                raise VMRuntimeError(f"gzip-compress 要求字符串或 bytes: {x!r}", "type",
                                     {"expected": "string|bytes", "found": VM.type_name(x)})
            # mtime=0：同一输入永远同一字节，回归可逐字节比对
            self.stack.append(("bytes", gzip.compress(raw, compresslevel=9, mtime=0)))
        elif code == "GZIP_DECOMPRESS":
            b = self.stack.pop()
            if not (isinstance(b, tuple) and len(b) == 2 and b[0] == "bytes"):
                raise VMRuntimeError(f"gzip-decompress 要求 bytes: {b!r}", "type",
                                     {"expected": "bytes", "found": VM.type_name(b)})
            try:
                self.stack.append(("ok", ("bytes", gzip.decompress(b[1]))))
            except (OSError, EOFError, gzip.BadGzipFile) as e:
                self.stack.append(("err", str(e)))
        elif code == "CSV_PARSE_LINE":
            s0 = self.stack.pop()
            if not isinstance(s0, str):
                raise VMRuntimeError(f"csv-parse-line 要求字符串: {s0!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s0)})
            try:
                row = next(csv.reader([s0]))
            except csv.Error as e:
                raise VMRuntimeError(f"csv-parse-line 解析失败: {e}", "encode",
                                     {"format": "csv", "stage": "parse"}) from None
            self.stack.append(list(row))
        elif code == "CSV_ESCAPE":
            s0 = self.stack.pop()
            if not isinstance(s0, str):
                raise VMRuntimeError(f"csv-escape 要求字符串: {s0!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s0)})
            buf = io.StringIO()
            csv.writer(buf, lineterminator="").writerow([s0])
            self.stack.append(buf.getvalue())
        elif code == "RAND_SEED":
            n = self.stack.pop()
            if isinstance(n, bool) or not isinstance(n, int):
                raise VMRuntimeError(f"rand-seed 要求整数种子: {n!r}", "type",
                                     {"expected": "int", "found": VM.type_name(n)})
            self.shared["rand"].seed(n)
            self.stack.append(None)
        elif code == "RAND_INT":
            hi, lo = self.stack.pop(), self.stack.pop()
            for v in (lo, hi):
                if isinstance(v, bool) or not isinstance(v, int):
                    raise VMRuntimeError(f"rand-int 要求整数边界: {lo!r} {hi!r}", "type",
                                         {"expected": "int", "found": [VM.type_name(lo), VM.type_name(hi)]})
            if lo >= hi:
                raise VMRuntimeError(f"rand-int 要求 lo < hi: {lo!r} {hi!r}", "state",
                                     {"constraint": "lo<hi", "lo": lo, "hi": hi})
            self.stack.append(self.shared["rand"].randrange(lo, hi))
        elif code == "RAND_FLOAT":
            self.stack.append(self.shared["rand"].random())
        elif code == "HEX_DECODE":
            src = self.stack.pop()
            if not isinstance(src, str):
                raise VMRuntimeError(f"hex-decode 要求字符串: {src!r}", "type",
                                     {"expected": "string", "found": VM.type_name(src)})
            t = "".join(src.split())          # 容忍 hexdump 里的空格/换行
            if t[:2] in ("0x", "0X"):
                t = t[2:]
            try:
                self.stack.append(("ok", ("bytes", binascii.unhexlify(t))))
            except (binascii.Error, ValueError) as e:
                self.stack.append(("err", f"hex-decode 失败: {e}"))
        elif code == "SHA1":
            self.stack.append(hashlib.sha1(_prim_raw(self.stack.pop(), "sha1")).hexdigest())
        elif code == "SHA512":
            self.stack.append(hashlib.sha512(_prim_raw(self.stack.pop(), "sha512")).hexdigest())
        elif code == "HMAC_SHA256":
            msg, key = self.stack.pop(), self.stack.pop()
            self.stack.append(hmac.new(_prim_raw(key, "hmac-sha256"),
                                       _prim_raw(msg, "hmac-sha256"),
                                       hashlib.sha256).hexdigest())
        elif code == "ZIP_LIST":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"zip-list 要求路径字符串: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            try:
                with zipfile.ZipFile(path) as zf:
                    names = zf.namelist()
                self.stack.append(("ok", list(names)))
            except (OSError, zipfile.BadZipFile) as e:
                self.stack.append(("err", str(e)))
        elif code == "ZIP_READ":
            entry, path = self.stack.pop(), self.stack.pop()
            if not isinstance(path, str) or not isinstance(entry, str):
                raise VMRuntimeError(f"zip-read 要求两个字符串: {path!r} {entry!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(path), VM.type_name(entry)]})
            try:
                with zipfile.ZipFile(path) as zf:
                    data = zf.read(entry)
                self.stack.append(("ok", ("bytes", data)))
            except KeyError:
                self.stack.append(("err", f"条目不存在: {entry}"))
            except (OSError, zipfile.BadZipFile) as e:
                self.stack.append(("err", str(e)))
        elif code == "ZIP_CREATE":
            entries, path = self.stack.pop(), self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"zip-create 要求路径字符串: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            if not (isinstance(entries, tuple) and len(entries) == 2 and entries[0] == "map"):
                raise VMRuntimeError(f"zip-create 要求 名字→内容 的字典: {entries!r}", "type",
                                     {"expected": "map", "found": VM.type_name(entries)})
            try:
                with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
                    for name, val in entries[1].items():
                        if not isinstance(name, str):
                            raise VMRuntimeError(f"zip-create 条目名要求字符串: {name!r}", "type",
                                                 {"expected": "string", "found": VM.type_name(name)})
                        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                        info.compress_type = zipfile.ZIP_DEFLATED
                        info.external_attr = 0o644 << 16
                        zf.writestr(info, _prim_raw(val, "zip-create"))
                self.stack.append(("ok", None))
            except (OSError, ValueError) as e:
                self.stack.append(("err", str(e)))
        elif code == "TAR_LIST":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"tar-list 要求路径字符串: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            try:
                with tarfile.open(path) as tf:
                    names = tf.getnames()
                self.stack.append(("ok", list(names)))
            except (OSError, tarfile.TarError) as e:
                self.stack.append(("err", str(e)))
        elif code == "TAR_READ":
            entry, path = self.stack.pop(), self.stack.pop()
            if not isinstance(path, str) or not isinstance(entry, str):
                raise VMRuntimeError(f"tar-read 要求两个字符串: {path!r} {entry!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(path), VM.type_name(entry)]})
            try:
                with tarfile.open(path) as tf:
                    member = tf.getmember(entry)
                    handle = tf.extractfile(member)
                    data = handle.read() if handle is not None else b""
                self.stack.append(("ok", ("bytes", data)))
            except KeyError:
                self.stack.append(("err", f"条目不存在: {entry}"))
            except (OSError, tarfile.TarError) as e:
                self.stack.append(("err", str(e)))
        elif code == "TAR_CREATE":
            entries, path = self.stack.pop(), self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"tar-create 要求路径字符串: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            if not (isinstance(entries, tuple) and len(entries) == 2 and entries[0] == "map"):
                raise VMRuntimeError(f"tar-create 要求 名字→内容 的字典: {entries!r}", "type",
                                     {"expected": "map", "found": VM.type_name(entries)})
            try:
                with tarfile.open(path, "w", format=tarfile.USTAR_FORMAT) as tf:
                    for name, val in entries[1].items():
                        if not isinstance(name, str):
                            raise VMRuntimeError(f"tar-create 条目名要求字符串: {name!r}", "type",
                                                 {"expected": "string", "found": VM.type_name(name)})
                        raw = _prim_raw(val, "tar-create")
                        info = tarfile.TarInfo(name)
                        info.size = len(raw)
                        info.mtime = 0
                        info.mode = 0o644
                        tf.addfile(info, io.BytesIO(raw))
                self.stack.append(("ok", None))
            except (OSError, ValueError, tarfile.TarError) as e:
                self.stack.append(("err", str(e)))
        elif code == "SQLITE_OPEN":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"sqlite-open 要求路径字符串: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            lib = _sqlite_lib()
            handle = ctypes.c_void_p()
            rc = lib.sqlite3_open_v2(path.encode("utf-8"), ctypes.byref(handle),
                                     SQLITE_OPEN_FLAGS, None)
            if rc != SQLITE_OK:
                msg = lib.sqlite3_errmsg(handle)
                if handle:
                    lib.sqlite3_close(handle)
                self.stack.append(("err", f"sqlite rc={rc}: "
                                   + (msg.decode("utf-8", "replace") if msg else "打开失败")))
            else:
                hid = self._new_handle()
                self.shared["dbs"][hid] = handle
                self.stack.append(("ok", hid))
        elif code == "SQLITE_EXEC_PARAMS":
            args = self.stack.pop()
            sql, hid = self.stack.pop(), self.stack.pop()
            db = self.shared["dbs"].get(hid) if isinstance(hid, int) else None
            if db is None:
                raise VMRuntimeError(f"sqlite-exec-params 要求有效的库句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            if not isinstance(sql, str):
                raise VMRuntimeError(f"sqlite-exec-params 要求 SQL 字符串: {sql!r}", "type",
                                     {"expected": "string", "found": VM.type_name(sql)})
            if not isinstance(args, list):
                raise VMRuntimeError(f"sqlite-exec-params 要求参数数组: {args!r}", "type",
                                     {"expected": "array", "found": VM.type_name(args)})
            lib = _sqlite_lib()
            stmt = ctypes.c_void_p()
            rc = lib.sqlite3_prepare_v2(db, sql.encode("utf-8"), -1, ctypes.byref(stmt), None)
            if rc != SQLITE_OK:
                self.stack.append(("err", _sqlite_err(lib, db, rc)))
            elif not stmt:
                self.stack.append(("ok", 0))
            else:
                try:
                    _keep = _sqlite_bind(lib, stmt, args)
                    rc = lib.sqlite3_step(stmt)
                    if rc in (SQLITE_DONE, SQLITE_ROW):
                        self.stack.append(("ok", int(lib.sqlite3_changes(db))))
                    else:
                        self.stack.append(("err", _sqlite_err(lib, db, rc)))
                finally:
                    lib.sqlite3_finalize(stmt)
        elif code == "SQLITE_QUERY_PARAMS":
            args = self.stack.pop()
            sql, hid = self.stack.pop(), self.stack.pop()
            db = self.shared["dbs"].get(hid) if isinstance(hid, int) else None
            if db is None:
                raise VMRuntimeError(f"sqlite-query-params 要求有效的库句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            if not isinstance(sql, str):
                raise VMRuntimeError(f"sqlite-query-params 要求 SQL 字符串: {sql!r}", "type",
                                     {"expected": "string", "found": VM.type_name(sql)})
            if not isinstance(args, list):
                raise VMRuntimeError(f"sqlite-query-params 要求参数数组: {args!r}", "type",
                                     {"expected": "array", "found": VM.type_name(args)})
            lib = _sqlite_lib()
            stmt = ctypes.c_void_p()
            rc = lib.sqlite3_prepare_v2(db, sql.encode("utf-8"), -1, ctypes.byref(stmt), None)
            if rc != SQLITE_OK:
                self.stack.append(("err", _sqlite_err(lib, db, rc)))
            else:
                rows: list[Any] = []
                cols = lib.sqlite3_column_count(stmt)
                names = [(lib.sqlite3_column_name(stmt, c) or b"").decode("utf-8", "replace")
                         for c in range(cols)]
                try:
                    _keep = _sqlite_bind(lib, stmt, args)
                    while True:
                        rc = lib.sqlite3_step(stmt)
                        if rc == SQLITE_DONE:
                            break
                        if rc != SQLITE_ROW:
                            raise VMRuntimeError(_sqlite_err(lib, db, rc))
                        row: dict[str, Any] = {}
                        for c in range(cols):
                            t = lib.sqlite3_column_type(stmt, c)
                            if t == 1:
                                row[names[c]] = int(lib.sqlite3_column_int64(stmt, c))
                            elif t == 2:
                                row[names[c]] = float(lib.sqlite3_column_double(stmt, c))
                            elif t == 3:
                                text = lib.sqlite3_column_text(stmt, c)
                                row[names[c]] = text.decode("utf-8", "replace") if text else ""
                            elif t == 4:
                                n = lib.sqlite3_column_bytes(stmt, c)
                                ptr = lib.sqlite3_column_blob(stmt, c)
                                raw = ctypes.string_at(ptr, n) if (ptr and n) else b""
                                row[names[c]] = ("bytes", raw)
                            else:
                                row[names[c]] = None
                        rows.append(("map", row))
                finally:
                    lib.sqlite3_finalize(stmt)
                self.stack.append(("ok", rows))
        elif code == "SQLITE_CLOSE":
            hid = self.stack.pop()
            db = self.shared["dbs"].pop(hid, None) if isinstance(hid, int) else None
            if db is None:
                self.stack.append(("err", f"sqlite-close 要求有效的库句柄: {hid!r}"))
            else:
                lib = _sqlite_lib()
                rc = lib.sqlite3_close(db)
                self.stack.append(("ok", None) if rc == SQLITE_OK else ("err", _sqlite_err(lib, None, rc)))
        elif code == "SQLITE_EXEC":
            sql, hid = self.stack.pop(), self.stack.pop()
            db = self.shared["dbs"].get(hid) if isinstance(hid, int) else None
            if db is None:
                raise VMRuntimeError(f"sqlite-exec 要求有效的库句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            if not isinstance(sql, str):
                raise VMRuntimeError(f"sqlite-exec 要求 SQL 字符串: {sql!r}", "type",
                                     {"expected": "string", "found": VM.type_name(sql)})
            lib = _sqlite_lib()
            stmt = ctypes.c_void_p()
            rc = lib.sqlite3_prepare_v2(db, sql.encode("utf-8"), -1, ctypes.byref(stmt), None)
            if rc != SQLITE_OK:
                self.stack.append(("err", _sqlite_err(lib, db, rc)))
            elif not stmt:
                self.stack.append(("ok", 0))       # 纯注释/空白
            else:
                rc = lib.sqlite3_step(stmt)
                lib.sqlite3_finalize(stmt)
                if rc in (SQLITE_DONE, SQLITE_ROW):
                    self.stack.append(("ok", int(lib.sqlite3_changes(db))))
                else:
                    self.stack.append(("err", _sqlite_err(lib, db, rc)))
        elif code == "SQLITE_QUERY":
            sql, hid = self.stack.pop(), self.stack.pop()
            db = self.shared["dbs"].get(hid) if isinstance(hid, int) else None
            if db is None:
                raise VMRuntimeError(f"sqlite-query 要求有效的库句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            if not isinstance(sql, str):
                raise VMRuntimeError(f"sqlite-query 要求 SQL 字符串: {sql!r}", "type",
                                     {"expected": "string", "found": VM.type_name(sql)})
            lib = _sqlite_lib()
            stmt = ctypes.c_void_p()
            rc = lib.sqlite3_prepare_v2(db, sql.encode("utf-8"), -1, ctypes.byref(stmt), None)
            if rc != SQLITE_OK:
                self.stack.append(("err", _sqlite_err(lib, db, rc)))
            else:
                rows: list[Any] = []
                cols = lib.sqlite3_column_count(stmt)
                names = [ (lib.sqlite3_column_name(stmt, c) or b"").decode("utf-8", "replace")
                          for c in range(cols) ]
                try:
                    while True:
                        rc = lib.sqlite3_step(stmt)
                        if rc == SQLITE_DONE:
                            break
                        if rc != SQLITE_ROW:
                            raise VMRuntimeError(_sqlite_err(lib, db, rc))
                        row: dict[str, Any] = {}
                        for c in range(cols):
                            t = lib.sqlite3_column_type(stmt, c)
                            if t == 1:
                                row[names[c]] = int(lib.sqlite3_column_int64(stmt, c))
                            elif t == 2:
                                row[names[c]] = float(lib.sqlite3_column_double(stmt, c))
                            elif t == 3:
                                text = lib.sqlite3_column_text(stmt, c)
                                row[names[c]] = text.decode("utf-8", "replace") if text else ""
                            elif t == 4:
                                n = lib.sqlite3_column_bytes(stmt, c)
                                ptr = lib.sqlite3_column_blob(stmt, c)
                                raw = ctypes.string_at(ptr, n) if (ptr and n) else b""
                                row[names[c]] = ("bytes", raw)
                            else:
                                row[names[c]] = None
                        rows.append(("map", row))
                finally:
                    lib.sqlite3_finalize(stmt)
                self.stack.append(("ok", rows))
        elif code == "NOW":
            self.stack.append(self.virtual_clock if self.virtual_clock is not None
                              else time.time())
        elif code == "CLOCK_SET":
            t = self.stack.pop()
            if isinstance(t, bool) or not isinstance(t, (int, float)):
                raise VMRuntimeError(f"clock-set 需要数值秒数: {t!r}", "type",
                                     {"expected": "number", "found": VM.type_name(t)})
            self.virtual_clock = float(t)
            self.stack.append(None)
        elif code == "CLOCK_ADVANCE":
            ms = self.stack.pop()
            if isinstance(ms, bool) or not isinstance(ms, int):
                raise VMRuntimeError(f"clock-advance 需要整数毫秒: {ms!r}", "type",
                                     {"expected": "int", "found": VM.type_name(ms)})
            if self.virtual_clock is None:
                self.virtual_clock = time.time()
            self.virtual_clock += ms / 1000.0
            self.stack.append(None)
        elif code == "SLEEP_MS":
            ms = self.stack.pop()
            if not isinstance(ms, int) or isinstance(ms, bool):
                raise VMRuntimeError(f"sleep-ms 需要非负整数毫秒: {ms!r}", "type",
                                     {"expected": "int", "found": VM.type_name(ms)})
            if ms < 0:
                raise VMRuntimeError(f"sleep-ms 需要非负整数毫秒: {ms!r}", "state",
                                     {"constraint": "non-negative", "value": ms})
            if self.virtual_clock is not None:
                # 确定性模式：只推进虚拟时钟，不真实睡眠
                self.virtual_clock += ms / 1000.0
            else:
                time.sleep(ms / 1000)
            self.stack.append(None)
        elif code == "READ_LINE":
            line = self.stdin.readline()
            if line == "":
                self.stack.append(("err", "eof"))
            else:
                self.stack.append(("ok", line.rstrip("\n")))
        elif code == "OPEN_READ":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"open-read 要求路径字符串: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            try:
                f = self.fs.open_read_text(path)
            except OSError as e:
                self.stack.append(("err", str(e)))
                f = None
            if f is not None:
                rid = self.next_reader
                self.next_reader += 1
                self.readers[rid] = f
                self.stack.append(("ok", ("reader", rid, path)))
        elif code == "READER_NEXT":
            h = self.stack.pop()
            rid = self._reader_id("reader-next", h, "reader")
            f = self.readers.get(rid) if rid is not None else None
            if f is None:
                raise VMRuntimeError(f"reader-next 句柄已关闭或不存在: {h!r}", "handle",
                                     {"handle_id": rid})
            line = f.readline(LINE_LIMIT + 1)
            if line == "":
                self.stack.append(("err", "eof"))
            elif len(line) > LINE_LIMIT and not line.endswith("\n"):
                # 超长行：把这一行的剩余部分丢掉，游标停在下一行行首，流仍可继续读
                while True:
                    rest = f.readline(LINE_LIMIT + 1)
                    if rest == "" or rest.endswith("\n"):
                        break
                self.stack.append(("err", f"行过长：单行超过 {LINE_LIMIT} 字节，已跳过整行"))
            else:
                self.stack.append(("ok", line.rstrip("\n").rstrip("\r")))
        elif code == "READER_CLOSE":
            h = self.stack.pop()
            rid = self._reader_id("reader-close", h, None)
            f = self.readers.pop(rid, None) if rid is not None else None
            if f is not None:
                try:
                    f.close()
                except OSError:
                    pass
            self.stack.append(None)
        elif code == "READER_LINE_LIMIT":
            self.stack.append(LINE_LIMIT)
        elif code == "OPEN_READ_BYTES":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"open-read-bytes 要求路径字符串: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            try:
                f = self.fs.open_read_bytes(path)
            except OSError as e:
                self.stack.append(("err", str(e)))
                f = None
            if f is not None:
                rid = self.next_reader
                self.next_reader += 1
                self.readers[rid] = f
                self.stack.append(("ok", ("binreader", rid, path)))
        elif code == "BINREADER_CHUNK":
            n, h = self.stack.pop(), self.stack.pop()
            rid = self._reader_id("binreader-chunk", h, "binreader")
            f = self.readers.get(rid) if rid is not None else None
            if f is None:
                raise VMRuntimeError(f"binreader-chunk 句柄已关闭或不存在: {h!r}", "handle",
                                     {"handle_id": rid})
            if not isinstance(n, int) or isinstance(n, bool):
                raise VMRuntimeError(f"binreader-chunk 大小必须是 int: {n!r}", "type",
                                     {"expected": "int", "found": VM.type_name(n)})
            if n <= 0:
                self.stack.append(("err", f"chunk 大小必须是正整数: {n}"))
            else:
                data = f.read(n)
                if not data:
                    self.stack.append(("err", "eof"))
                else:
                    self.stack.append(("ok", ("bytes", data)))
        elif code == "BINREADER_CLOSE":
            h = self.stack.pop()
            rid = self._reader_id("binreader-close", h, "binreader")
            f = self.readers.pop(rid, None) if rid is not None else None
            if f is not None:
                try:
                    f.close()
                except OSError:
                    pass
            self.stack.append(None)
        elif code == "READ_FILE":
            path = self.stack.pop()
            try:
                text = self.fs.read_text(path)
            except OSError as e:
                self.stack.append(("err", str(e)))
            except UnicodeDecodeError as e:
                # 二进制文件不该炸成 Python traceback：明确告诉调用者这不是文本
                self.stack.append(("err", f"不是 UTF-8 文本（二进制请用 read-file-bytes）: {e}"))
            else:
                self.stack.append(("ok", text))
        elif code == "READ_LINES":
            path = self.stack.pop()
            try:
                lines = self.fs.read_lines(path)
            except OSError as e:
                self.stack.append(("err", str(e)))
            except UnicodeDecodeError as e:
                self.stack.append(("err", f"不是 UTF-8 文本（二进制请用 read-file-bytes）: {e}"))
            else:
                self.stack.append(("ok", lines))
        elif code == "READ_FILE_BYTES":
            path = self.stack.pop()
            try:
                self.stack.append(("ok", ("bytes", self.fs.read_bytes(path))))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "WRITE_FILE_BYTES":
            data, path = self.stack.pop(), self.stack.pop()
            if not (isinstance(data, tuple) and data[0] == "bytes"):
                raise VMRuntimeError(f"write-file-bytes 要 bytes，得到: {data!r}", "type",
                                     {"expected": "bytes", "found": VM.type_name(data)})
            try:
                self.fs.write_bytes(path, data[1])
                self.stack.append(("ok", None))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "SHA256_FILE":
            path = self.stack.pop()
            try:
                self.stack.append(("ok", hashlib.sha256(self.fs.read_bytes(path)).hexdigest()))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "BYTES_FROM_STRING":
            s0 = self.stack.pop()
            if not isinstance(s0, str):
                raise VMRuntimeError(f"bytes-from-string 要求字符串: {s0!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s0)})
            self.stack.append(("bytes", s0.encode("utf-8")))
        elif code == "BYTES_LEN":
            data = self.stack.pop()
            if not (isinstance(data, tuple) and data[0] == "bytes"):
                raise VMRuntimeError(f"bytes-len 要求 bytes: {data!r}", "type",
                                     {"expected": "bytes", "found": VM.type_name(data)})
            self.stack.append(len(data[1]))
        elif code == "BYTES_SLICE":
            end, start, data = self.stack.pop(), self.stack.pop(), self.stack.pop()
            if not (isinstance(data, tuple) and data[0] == "bytes"):
                raise VMRuntimeError(f"bytes-slice 要求 bytes: {data!r}", "type",
                                     {"expected": "bytes", "found": VM.type_name(data)})
            if not isinstance(start, int) or not isinstance(end, int):
                raise VMRuntimeError(f"bytes-slice 下标必须是 int: {start!r} {end!r}", "type",
                                     {"expected": "int", "found": [VM.type_name(start), VM.type_name(end)]})
            raw = data[1]
            lo = max(0, min(start, len(raw)))
            hi = max(lo, min(end, len(raw)))
            self.stack.append(("bytes", raw[lo:hi]))
        elif code == "BYTES_AT":
            idx, data = self.stack.pop(), self.stack.pop()
            if not (isinstance(data, tuple) and data[0] == "bytes"):
                raise VMRuntimeError(f"bytes-at 要求 bytes: {data!r}", "type",
                                     {"expected": "bytes", "found": VM.type_name(data)})
            if not isinstance(idx, int):
                raise VMRuntimeError(f"bytes-at 下标必须是 int: {idx!r}", "type",
                                     {"expected": "int", "found": VM.type_name(idx)})
            raw = data[1]
            if idx < 0 or idx >= len(raw):
                raise VMRuntimeError(f"bytes-at 索引越界: {idx}（长度 {len(raw)}）", "bounds",
                                     {"index": idx, "length": len(raw)})
            self.stack.append(raw[idx])
        elif code == "BYTES_CONCAT":
            b, a = self.stack.pop(), self.stack.pop()
            if not (isinstance(a, tuple) and a[0] == "bytes") or \
               not (isinstance(b, tuple) and b[0] == "bytes"):
                raise VMRuntimeError(f"bytes-concat 要求两个 bytes: {a!r} {b!r}", "type",
                                     {"expected": "bytes", "found": [VM.type_name(a), VM.type_name(b)]})
            self.stack.append(("bytes", a[1] + b[1]))
        elif code == "WRITE_FILE":
            content, path = self.stack.pop(), self.stack.pop()
            try:
                self.fs.write_text(path, content)
                self.stack.append(("ok", None))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "LOCK_ACQUIRE":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"lock-acquire 要求路径字符串: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            try:
                handle = self.fs.lock_acquire(path)
            except OSError as e:
                self.stack.append(("err", str(e)))
            else:
                rid = self.next_reader
                self.next_reader += 1
                self.locks[rid] = handle
                self.stack.append(("ok", rid))
        elif code == "LOCK_RELEASE":
            rid = self.stack.pop()
            if not isinstance(rid, int):
                raise VMRuntimeError(f"lock-release 要求句柄整数: {rid!r}", "handle",
                                     {"handle_id": rid, "found": VM.type_name(rid)})
            handle = self.locks.pop(rid, None)
            if handle is not None:
                self.fs.lock_release(handle)
            self.stack.append(None)
        elif code == "WRITE_FILE_ATOMIC":
            content, path = self.stack.pop(), self.stack.pop()
            if not isinstance(path, str) or not isinstance(content, str):
                raise VMRuntimeError(f"write-file-atomic 要求路径与内容两个字符串: {path!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(path), VM.type_name(content)]})
            try:
                self.fs.write_atomic(path, content)
                self.stack.append(("ok", None))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "LIST_DIR":
            path = self.stack.pop()
            try:
                self.stack.append(("ok", self.fs.list_dir(path)))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "LIST_DIR_REC":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"list-dir-recursive 要求字符串路径: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            try:
                self.stack.append(("ok", self.fs.list_dir_rec(path)))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "REMOVE_FILE":
            path = self.stack.pop()
            try:
                self.fs.remove(path)
                self.stack.append(("ok", None))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "APPEND_FILE":
            content, path = self.stack.pop(), self.stack.pop()
            try:
                self.fs.append_text(path, content)
                self.stack.append(("ok", None))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "EXEC":
            argv = self.stack.pop()
            if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
                raise VMRuntimeError(f"exec 要求字符串数组作为 argv: {argv!r}", "type",
                                     {"expected": "array<string>", "found": VM.type_name(argv)})
            try:
                p = subprocess.run(argv, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace")
                self.stack.append(("ok", ("map", {
                    "code": p.returncode,
                    "stdout": p.stdout,
                    "stderr": p.stderr,
                })))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "GET_ENV":
            name = self.stack.pop()
            if not isinstance(name, str):
                raise VMRuntimeError(f"get-env 要求字符串: {name!r}", "type",
                                     {"expected": "string", "found": VM.type_name(name)})
            val = self.env.get(name)
            if val is None:
                val = os.environ.get(name)
            if val is None:
                self.stack.append(("err", "not-set"))
            else:
                self.stack.append(("ok", val))
        elif code == "MKDIR":
            path = self.stack.pop()
            try:
                self.fs.mkdir(path, False)
                self.stack.append(("ok", None))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "MKDIR_P":
            path = self.stack.pop()
            try:
                self.fs.mkdir(path, True)
                self.stack.append(("ok", None))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "RMDIR":
            path = self.stack.pop()
            try:
                self.fs.rmdir(path)
                self.stack.append(("ok", None))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "COPY":
            dst, src = self.stack.pop(), self.stack.pop()
            try:
                self.fs.copy(src, dst)
                self.stack.append(("ok", None))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "SYMLINK":
            link, target = self.stack.pop(), self.stack.pop()
            try:
                self.fs.symlink(target, link)
                self.stack.append(("ok", None))
            except OSError as e:
                self.stack.append(("err", str(e)))
        elif code == "FILE_MTIME":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"file-mtime 要求字符串路径: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            try:
                self.stack.append(("ok", float(self.fs.mtime(path))))
            except OSError as e:
                self.stack.append(("err", f"{e.strerror or e}: {path}"))
        elif code == "FMT_FLOAT":
            d, x = self.stack.pop(), self.stack.pop()
            if not isinstance(d, int) or isinstance(d, bool):
                raise VMRuntimeError(f"fmt-float 的小数位数要求非负整数: {d!r}", "type",
                                     {"expected": "int", "found": VM.type_name(d)})
            if d < 0:
                raise VMRuntimeError(f"fmt-float 的小数位数要求非负整数: {d!r}", "state",
                                     {"constraint": "non-negative", "value": d})
            if isinstance(x, bool) or not isinstance(x, (int, float)):
                raise VMRuntimeError(f"fmt-float 要求数值: {x!r}", "type",
                                     {"expected": "number", "found": VM.type_name(x)})
            self.stack.append(format(float(x), "." + str(d) + "f"))
        elif code == "READ_TEXT_LOSSY":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"read-text-lossy 要求字符串路径: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            try:
                data = self.fs.read_text_lossy(path)
            except OSError as e:
                self.stack.append(("err", str(e)))
            else:
                self.stack.append(("ok", data))
        elif code == "SORT_STRINGS":
            xs = self.stack.pop()
            if not isinstance(xs, list):
                raise VMRuntimeError(f"sort-strings 要求字符串数组: {xs!r}", "type",
                                     {"expected": "array", "found": VM.type_name(xs)})
            bad = next((x for x in xs if not isinstance(x, str)), None)
            if bad is not None:
                raise VMRuntimeError(f"sort-strings 要求字符串数组：元素必须是字符串: {bad!r}", "type",
                                     {"expected": "string", "found": VM.type_name(bad)})
            self.stack.append(sorted(xs))
        elif code == "JSON_DUMPS":
            v = self.stack.pop()
            try:
                self.stack.append(json.dumps(value_to_json(v), ensure_ascii=False))
            except (ValueError, TypeError) as e:
                raise VMRuntimeError(f"json-dumps 失败: {e}", "encode",
                                     {"format": "json", "stage": "encode"}) from None
        elif code == "JSON_DUMPS_INDENT":
            n, v = self.stack.pop(), self.stack.pop()
            if not isinstance(n, int) or isinstance(n, bool):
                raise VMRuntimeError(f"json-dumps-indent 的缩进要求整数: {n!r}", "type",
                                     {"expected": "int", "found": VM.type_name(n)})
            try:
                self.stack.append(json.dumps(value_to_json(v), ensure_ascii=False, indent=n))
            except (ValueError, TypeError) as e:
                raise VMRuntimeError(f"json-dumps-indent 失败: {e}", "encode",
                                     {"format": "json", "stage": "encode"}) from None
        elif code == "IS_FILE":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"is-file 要求字符串路径: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            self.stack.append(self.fs.is_file(path))
        elif code == "RE_FIND_POSITIONS":
            text, pattern = self.stack.pop(), self.stack.pop()
            if not isinstance(pattern, str) or not isinstance(text, str):
                raise VMRuntimeError(f"re-find-positions 要求两个字符串: {pattern!r} {text!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(pattern), VM.type_name(text)]})
            try:
                self.stack.append(("ok", [m.start() for m in re.finditer(pattern, text)]))
            except re.error as e:
                self.stack.append(("err", f"{e.msg} @ pattern: {e.pattern!r}"))
        elif code == "FILE_SIZE":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"file-size 要求字符串路径: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            try:
                self.stack.append(("ok", int(self.fs.size(path))))
            except OSError as e:
                self.stack.append(("err", f"{e.strerror or e}: {path}"))
        elif code == "REALPATH":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"realpath 要求字符串路径: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            self.stack.append(("ok", self.fs.realpath(path)))
        elif code == "EXISTS":
            self.stack.append(self.fs.exists(self.stack.pop()))
        elif code == "IS_DIR":
            self.stack.append(self.fs.is_dir(self.stack.pop()))
        elif code == "FMT_FLOAT":
            d, x = self.stack.pop(), self.stack.pop()
            if not isinstance(d, int) or isinstance(d, bool):
                raise VMRuntimeError(f"fmt-float 的小数位数要求非负整数: {d!r}", "type",
                                     {"expected": "int", "found": VM.type_name(d)})
            if d < 0:
                raise VMRuntimeError(f"fmt-float 的小数位数要求非负整数: {d!r}", "state",
                                     {"constraint": "non-negative", "value": d})
            if isinstance(x, bool) or not isinstance(x, (int, float)):
                raise VMRuntimeError(f"fmt-float 要求数值: {x!r}", "type",
                                     {"expected": "number", "found": VM.type_name(x)})
            self.stack.append(format(float(x), "." + str(d) + "f"))
        elif code == "READ_TEXT_LOSSY":
            path = self.stack.pop()
            if not isinstance(path, str):
                raise VMRuntimeError(f"read-text-lossy 要求字符串路径: {path!r}", "type",
                                     {"expected": "string", "found": VM.type_name(path)})
            try:
                data = self.fs.read_text_lossy(path)
            except OSError as e:
                self.stack.append(("err", str(e)))
            else:
                self.stack.append(("ok", data))
        elif code == "SORT_STRINGS":
            xs = self.stack.pop()
            if not isinstance(xs, list):
                raise VMRuntimeError(f"sort-strings 要求字符串数组: {xs!r}", "type",
                                     {"expected": "array", "found": VM.type_name(xs)})
            bad = next((x for x in xs if not isinstance(x, str)), None)
            if bad is not None:
                raise VMRuntimeError(f"sort-strings 要求字符串数组：元素必须是字符串: {bad!r}", "type",
                                     {"expected": "string", "found": VM.type_name(bad)})
            self.stack.append(sorted(xs))
        elif code == "JSON_DUMPS":
            v = self.stack.pop()
            try:
                self.stack.append(json.dumps(value_to_json(v), ensure_ascii=False))
            except (ValueError, TypeError) as e:
                raise VMRuntimeError(f"json-dumps 失败: {e}", "encode",
                                     {"format": "json", "stage": "encode"}) from None
        elif code == "JSON_DUMPS_INDENT":
            n, v = self.stack.pop(), self.stack.pop()
            if not isinstance(n, int) or isinstance(n, bool):
                raise VMRuntimeError(f"json-dumps-indent 的缩进要求整数: {n!r}", "type",
                                     {"expected": "int", "found": VM.type_name(n)})
            try:
                self.stack.append(json.dumps(value_to_json(v), ensure_ascii=False, indent=n))
            except (ValueError, TypeError) as e:
                raise VMRuntimeError(f"json-dumps-indent 失败: {e}", "encode",
                                     {"format": "json", "stage": "encode"}) from None
        elif code == "IS_FILE":
            self.stack.append(self.fs.is_file(self.stack.pop()))
        elif code == "CWD":
            self.stack.append(self.fs.cwd())
        elif code == "PATH_JOIN":
            parts = self.stack.pop()
            if not isinstance(parts, list):
                raise VMRuntimeError(f"path-join 要求字符串数组: {parts!r}", "type",
                                     {"expected": "array<string>", "found": VM.type_name(parts)})
            self.stack.append(os.path.join(*parts))
        elif code == "BASENAME":
            self.stack.append(os.path.basename(self.stack.pop()))
        elif code == "DIRNAME":
            self.stack.append(os.path.dirname(self.stack.pop()))
        elif code == "SHA256":
            self.stack.append(hashlib.sha256(_prim_raw(self.stack.pop(), "sha256")).hexdigest())
        elif code == "HTTP_GET":
            arity = op[1] if len(op) > 1 else 1
            headers: dict[str, str] = {}
            if arity == 2:
                hm = self.stack.pop()
                if not (isinstance(hm, tuple) and hm[0] == "map"):
                    raise VMRuntimeError(f"http-get 第二参数要求字典: {hm!r}", "type",
                                         {"expected": "map", "found": VM.type_name(hm)})
                for k, v in hm[1].items():
                    if not isinstance(k, str) or not isinstance(v, str):
                        raise VMRuntimeError(f"http-get 请求头要求字符串键值: {k!r}={v!r}", "type",
                                             {"expected": "string", "found": [VM.type_name(k), VM.type_name(v)]})
                    headers[k] = v
            url = self.stack.pop()
            if not isinstance(url, str):
                raise VMRuntimeError(f"http-get 要求字符串 URL: {url!r}", "type",
                                     {"expected": "string", "found": VM.type_name(url)})
            # 默认 UA 先铺底，显式请求头覆盖（mw_album_fetch 这类要 iPhone UA + Referer）
            merged = {"User-Agent": "ai-lang/0.1"}
            merged.update(headers)
            try:
                req = urllib.request.Request(url, headers=merged)
                with urllib.request.urlopen(req, timeout=10) as resp:
                    body = resp.read().decode("utf-8", errors="replace")
                self.stack.append(("ok", body))
            except (OSError, ValueError) as e:
                self.stack.append(("err", str(e)))
        elif code == "JSON_PARSE":
            s = self.stack.pop()
            if not isinstance(s, str):
                raise VMRuntimeError(f"json-parse 要求字符串: {s!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s)})
            try:
                self.stack.append(("ok", json_to_value(json.loads(s))))
            except json.JSONDecodeError as e:
                self.stack.append(("err", f"{e.msg} @ {e.lineno}:{e.colno}"))
        elif code == "YAML_DOCS":
            text = self.stack.pop()
            if not isinstance(text, str):
                raise VMRuntimeError(f"yaml-docs 要求字符串: {text!r}", "type",
                                     {"expected": "string", "found": VM.type_name(text)})
            try:
                docs = parse_yaml_documents(text)
            except ValueError as e:
                self.stack.append(("err", str(e)))
            else:
                self.stack.append(("ok", [yaml_to_value(d) for d in docs]))
        elif code == "YAML_FRONTMATTER":
            text = self.stack.pop()
            if not isinstance(text, str):
                raise VMRuntimeError(f"yaml-frontmatter 要求字符串: {text!r}", "type",
                                     {"expected": "string", "found": VM.type_name(text)})
            try:
                fields, body = parse_yaml_frontmatter(text)
            except ValueError as e:
                self.stack.append(("err", str(e)))
            else:
                self.stack.append(("ok", ("map", {
                    "fields": yaml_to_value(fields),
                    "body": body,
                })))
        elif code == "JSON_STRINGIFY":
            v = self.stack.pop()
            try:
                text = json.dumps(value_to_json(v), ensure_ascii=False, allow_nan=False,
                                   separators=(",", ":"))
            except (ValueError, TypeError) as e:
                self.stack.append(("err", str(e)))
            else:
                self.stack.append(("ok", text))
        elif code == "RE_MATCH":
            text, pattern = self.stack.pop(), self.stack.pop()
            if not isinstance(pattern, str) or not isinstance(text, str):
                raise VMRuntimeError(f"re-match 要求两个字符串: {pattern!r} {text!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(pattern), VM.type_name(text)]})
            try:
                m = re.search(pattern, text)
            except re.error as e:
                self.stack.append(("err", f"{e.msg} @ pattern: {e.pattern!r}"))
            else:
                if m is None:
                    self.stack.append(("ok", []))          # 无匹配：空数组
                else:
                    self.stack.append(("ok", [g if g is not None else ""
                                              for g in (m.group(0), *m.groups())]))
        elif code == "RE_FIND_ALL":
            text, pattern = self.stack.pop(), self.stack.pop()
            if not isinstance(pattern, str) or not isinstance(text, str):
                raise VMRuntimeError(f"re-find-all 要求两个字符串: {pattern!r} {text!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(pattern), VM.type_name(text)]})
            try:
                out = [[g if g is not None else "" for g in (m.group(0), *m.groups())]
                       for m in re.finditer(pattern, text)]
            except re.error as e:
                self.stack.append(("err", f"{e.msg} @ pattern: {e.pattern!r}"))
            else:
                self.stack.append(("ok", out))
        elif code == "RE_REPLACE":
            text, repl, pattern = self.stack.pop(), self.stack.pop(), self.stack.pop()
            if not all(isinstance(x, str) for x in (pattern, repl, text)):
                raise VMRuntimeError(f"re-replace 要求三个字符串: {pattern!r} {repl!r} {text!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(pattern), VM.type_name(repl), VM.type_name(text)]})
            try:
                self.stack.append(("ok", re.sub(pattern, repl, text)))
            except re.error as e:
                self.stack.append(("err", f"{e.msg} @ pattern: {e.pattern!r}"))
        elif code == "LD_FIELD":
            obj = self.stack.pop()
            if not (isinstance(obj, tuple) and obj[0] == "struct"):
                raise VMRuntimeError(f"字段访问对象不是结构体: {obj}", "type",
                                     {"expected": "struct", "found": VM.type_name(obj)})
            self.stack.append(obj[2][op[1]])
        elif code == "PRINT":
            v = self.stack.pop()
            self.output.append(self.display(v))
        elif code == "FFI_OPEN":
            name = self.stack.pop()
            try:
                lib = ctypes.CDLL(str(name))
                hid = self._new_handle()
                self.shared["ffi_libs"][hid] = lib
                self.stack.append(("ok", hid))
            except OSError as e:
                self.stack.append(("err", f"ffi-open 失败: {e}"))
        elif code == "FFI_CLOSE":
            hid = self.stack.pop()
            self.shared["ffi_libs"].pop(hid, None)
            self.stack.append(None)
        elif code == "FFI_SYM":
            sig = self.stack.pop()
            ret = self.stack.pop()
            sym = self.stack.pop()
            libid = self.stack.pop()
            lib = self.shared["ffi_libs"].get(libid)
            if lib is None:
                raise VMRuntimeError(f"ffi-sym 要求库句柄: {libid!r}", "handle",
                                     {"handle_id": libid, "found": VM.type_name(libid)})
            cmap = {"int": ctypes.c_int, "long": ctypes.c_long, "double": ctypes.c_double,
                    "str": ctypes.c_char_p, "ptr": ctypes.c_void_p, "void": None}
            try:
                f = getattr(lib, str(sym))
                f.restype = cmap.get(str(ret), ctypes.c_int)
                argts = [cmap.get(str(t), ctypes.c_int) for t in (sig or [])]
                f.argtypes = argts
                fid = self._new_handle()
                self.shared["ffi_fns"][fid] = f
                self.stack.append(("ok", fid))
            except Exception as e:
                self.stack.append(("err", f"ffi-sym 失败: {e}"))
        elif code == "FFI_CALL":
            n = op[1]
            fargs = [self.stack.pop() for _ in range(n)][::-1]
            fid = self.stack.pop()
            f = self.shared["ffi_fns"].get(fid)
            if f is None:
                raise VMRuntimeError(f"ffi-call 要求函数句柄: {fid!r}", "handle",
                                     {"handle_id": fid, "found": VM.type_name(fid)})
            ats = f.argtypes or []
            conv: list[Any] = []
            for i, a in enumerate(fargs):
                if isinstance(a, tuple) and a[0] == "bytes":
                    a = a[1]
                elif isinstance(a, bool):
                    a = int(a)
                # c_char_p 形参必须给 bytes，Jig 的 string 在这里转一次
                if i < len(ats) and ats[i] is ctypes.c_char_p and isinstance(a, str):
                    a = a.encode("utf-8")
                conv.append(a)
            try:
                r = f(*conv)
            except Exception as e:
                raise VMRuntimeError(f"ffi-call 失败: {e}")
            if isinstance(r, bytes):
                r = r.decode("utf-8", "replace")
            elif isinstance(r, float):
                pass
            self.stack.append(r)
        elif code == "FFI_BUF":
            n = self.stack.pop()
            try:
                buf = ctypes.create_string_buffer(int(n))
            except Exception as e:
                raise VMRuntimeError(f"ffi-buf 分配失败: {e}")
            bid = self._new_handle()
            self.shared["bufs"][bid] = buf
            self.stack.append(bid)
        elif code == "BUF_LEN":
            bid = self.stack.pop()
            buf = self.shared["bufs"].get(bid)
            if buf is None:
                raise VMRuntimeError(f"buf-len 要求缓冲区句柄: {bid!r}", "handle",
                                     {"handle_id": bid, "found": VM.type_name(bid)})
            self.stack.append(len(buf))
        elif code == "BUF_ADDR":
            bid = self.stack.pop()
            buf = self.shared["bufs"].get(bid)
            if buf is None:
                raise VMRuntimeError(f"buf-addr 要求缓冲区句柄: {bid!r}", "handle",
                                     {"handle_id": bid, "found": VM.type_name(bid)})
            self.stack.append(ctypes.addressof(buf))
        elif code == "BUF_WRITE":
            data = self.stack.pop()
            off = self.stack.pop()
            bid = self.stack.pop()
            buf = self.shared["bufs"].get(bid)
            if buf is None:
                raise VMRuntimeError(f"buf-write 要求缓冲区句柄: {bid!r}", "handle",
                                     {"handle_id": bid, "found": VM.type_name(bid)})
            if isinstance(data, str):
                b = data.encode("utf-8")
            elif isinstance(data, tuple) and data[0] == "bytes":
                b = data[1]
            else:
                raise VMRuntimeError(f"buf-write 要求 string 或 bytes: {data!r}", "type",
                                     {"expected": "string|bytes", "found": VM.type_name(data)})
            off = int(off)
            if off < 0 or off + len(b) > len(buf):
                raise VMRuntimeError(f"buf-write 越界: off={off} len={len(b)} cap={len(buf)}")
            buf[off:off + len(b)] = b
            self.stack.append(None)
        elif code == "BUF_READ":
            n = self.stack.pop()
            off = self.stack.pop()
            bid = self.stack.pop()
            buf = self.shared["bufs"].get(bid)
            if buf is None:
                raise VMRuntimeError(f"buf-read 要求缓冲区句柄: {bid!r}", "handle",
                                     {"handle_id": bid, "found": VM.type_name(bid)})
            off = int(off)
            n = int(n)
            if off < 0 or n < 0 or off + n > len(buf):
                raise VMRuntimeError(f"buf-read 越界: off={off} n={n} cap={len(buf)}")
            self.stack.append(("bytes", bytes(buf[off:off + n])))
        elif code == "BUF_WRITE_INT":
            v = self.stack.pop()
            off = self.stack.pop()
            bid = self.stack.pop()
            buf = self.shared["bufs"].get(bid)
            if buf is None:
                raise VMRuntimeError(f"buf-write-int 要求缓冲区句柄: {bid!r}", "handle",
                                     {"handle_id": bid, "found": VM.type_name(bid)})
            off = int(off)
            if off < 0 or off + 8 > len(buf):
                raise VMRuntimeError(f"buf-write-int 越界: off={off} cap={len(buf)}")
            buf[off:off + 8] = int(int(v) & 0xFFFFFFFFFFFFFFFF).to_bytes(8, "little")
            self.stack.append(None)
        elif code == "BUF_READ_INT":
            n = self.stack.pop()
            off = self.stack.pop()
            bid = self.stack.pop()
            buf = self.shared["bufs"].get(bid)
            if buf is None:
                raise VMRuntimeError(f"buf-read-int 要求缓冲区句柄: {bid!r}", "handle",
                                     {"handle_id": bid, "found": VM.type_name(bid)})
            off = int(off)
            n = int(n)
            if n not in (1, 2, 4, 8):
                raise VMRuntimeError(f"buf-read-int 宽度只支持 1/2/4/8: {n}", "state",
                                     {"constraint": "enum", "allowed": [1, 2, 4, 8], "got": n})
            if off < 0 or off + n > len(buf):
                raise VMRuntimeError(f"buf-read-int 越界: off={off} n={n} cap={len(buf)}")
            self.stack.append(int.from_bytes(bytes(buf[off:off + n]), "little"))
        elif code == "MMAP_OPEN":
            path = self.stack.pop()
            try:
                with open(path, "rb") as f:
                    m = _mmap.mmap(f.fileno(), 0, access=_mmap.ACCESS_READ)
                hid = self._new_handle()
                self.shared["mmaps"][hid] = m
                self.stack.append(("ok", hid))
            except Exception as e:
                self.stack.append(("err", f"mmap-open 失败: {e}"))
        elif code == "MMAP_LEN":
            hid = self.stack.pop()
            m = self.shared["mmaps"].get(hid)
            if m is None:
                raise VMRuntimeError(f"mmap-len 要求 mmap 句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            self.stack.append(len(m))
        elif code == "MMAP_CLOSE":
            hid = self.stack.pop()
            m = self.shared["mmaps"].pop(hid, None)
            if m is not None:
                try:
                    m.close()
                except Exception:
                    pass
            self.stack.append(None)
        elif code == "VIEW_OPEN":
            ln = self.stack.pop()
            off = self.stack.pop()
            hid = self.stack.pop()
            m = self.shared["mmaps"].get(hid)
            if m is None:
                raise VMRuntimeError(f"view-open 要求 mmap 句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            off, ln = int(off), int(ln)
            if off < 0 or ln < 0 or off + ln > len(m):
                self.stack.append(("err", f"view-open 越界: off={off} len={ln} size={len(m)}"))
            else:
                vid = self._new_handle()
                self.shared["views"][vid] = (m, off, ln)
                self.stack.append(("ok", vid))
        elif code == "VIEW_LEN":
            vid = self.stack.pop()
            v = self.shared["views"].get(vid)
            if v is None:
                raise VMRuntimeError(f"view-len 要求 view 句柄: {vid!r}", "handle",
                                     {"handle_id": vid, "found": VM.type_name(vid)})
            self.stack.append(v[2])
        elif code == "VIEW_SLICE":
            ln = self.stack.pop()
            off = self.stack.pop()
            vid = self.stack.pop()
            v = self.shared["views"].get(vid)
            if v is None:
                raise VMRuntimeError(f"view-slice 要求 view 句柄: {vid!r}", "handle",
                                     {"handle_id": vid, "found": VM.type_name(vid)})
            off, ln = int(off), int(ln)
            if off < 0 or ln < 0 or off + ln > v[2]:
                raise VMRuntimeError(f"view-slice 越界: off={off} len={ln} size={v[2]}")
            nid = self._new_handle()
            self.shared["views"][nid] = (v[0], v[1] + off, ln)
            self.stack.append(nid)
        elif code == "VIEW_AT":
            i = self.stack.pop()
            vid = self.stack.pop()
            v = self.shared["views"].get(vid)
            if v is None:
                raise VMRuntimeError(f"view-at 要求 view 句柄: {vid!r}", "handle",
                                     {"handle_id": vid, "found": VM.type_name(vid)})
            i = int(i)
            if i < 0 or i >= v[2]:
                raise VMRuntimeError(f"view-at 越界: {i}（长度 {v[2]}）")
            self.stack.append(v[0][v[1] + i])
        elif code == "VIEW_BYTES":
            vid = self.stack.pop()
            v = self.shared["views"].get(vid)
            if v is None:
                raise VMRuntimeError(f"view-bytes 要求 view 句柄: {vid!r}", "handle",
                                     {"handle_id": vid, "found": VM.type_name(vid)})
            self.stack.append(("bytes", bytes(v[0][v[1]:v[1] + v[2]])))
        elif code == "SOCK_CONNECT":
            port = self.stack.pop()
            host = self.stack.pop()
            try:
                sk = _socket.create_connection((str(host), int(port)), timeout=5.0)
                hid = self._new_handle()
                self.shared["sockets"][hid] = sk
                self.stack.append(("ok", hid))
            except Exception as e:
                self.stack.append(("err", f"sock-connect 失败: {e}"))
        elif code == "SOCK_LISTEN":
            port = self.stack.pop()
            host = self.stack.pop()
            try:
                sk = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
                sk.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
                sk.bind((str(host), int(port)))
                sk.listen(16)
                hid = self._new_handle()
                self.shared["sockets"][hid] = sk
                self.stack.append(("ok", hid))
            except Exception as e:
                self.stack.append(("err", f"sock-listen 失败: {e}"))
        elif code == "SOCK_ACCEPT":
            hid = self.stack.pop()
            sk = self.shared["sockets"].get(hid)
            if sk is None:
                raise VMRuntimeError(f"sock-accept 要求 socket 句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            try:
                conn, _addr = sk.accept()
                nid = self._new_handle()
                self.shared["sockets"][nid] = conn
                self.stack.append(("ok", nid))
            except Exception as e:
                self.stack.append(("err", f"sock-accept 失败: {e}"))
        elif code == "SOCK_SEND":
            data = self.stack.pop()
            hid = self.stack.pop()
            sk = self.shared["sockets"].get(hid)
            if sk is None:
                raise VMRuntimeError(f"sock-send 要求 socket 句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            b = data.encode("utf-8") if isinstance(data, str) else data
            if not isinstance(b, (bytes, bytearray)):
                raise VMRuntimeError(f"sock-send 要求 string 或 bytes: {data!r}", "type",
                                     {"expected": "string|bytes", "found": VM.type_name(data)})
            try:
                sk.sendall(bytes(b))
                self.stack.append(("ok", len(b)))
            except Exception as e:
                self.stack.append(("err", f"sock-send 失败: {e}"))
        elif code == "SOCK_RECV":
            n = self.stack.pop()
            hid = self.stack.pop()
            sk = self.shared["sockets"].get(hid)
            if sk is None:
                raise VMRuntimeError(f"sock-recv 要求 socket 句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            try:
                b = sk.recv(int(n))
                self.stack.append(("ok", ("bytes", bytes(b))))
            except Exception as e:
                self.stack.append(("err", f"sock-recv 失败: {e}"))
        elif code == "SOCK_CLOSE":
            hid = self.stack.pop()
            sk = self.shared["sockets"].pop(hid, None)
            if sk is not None:
                try:
                    sk.close()
                except Exception:
                    pass
            self.stack.append(None)
        elif code == "SOCK_SET_TIMEOUT":
            ms = self.stack.pop()
            hid = self.stack.pop()
            sk = self.shared["sockets"].get(hid)
            if sk is None:
                raise VMRuntimeError(f"sock-set-timeout 要求 socket 句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            sk.settimeout(int(ms) / 1000.0)
            self.stack.append(None)
        elif code == "CHAN_NEW":
            cap = self.stack.pop()
            hid = self._new_handle()
            self.shared["chans"][hid] = _Chan(int(cap))
            self.stack.append(hid)
        elif code == "CHAN_SEND":
            v = self.stack.pop()
            hid = self.stack.pop()
            ch = self.shared["chans"].get(hid)
            if ch is None:
                raise VMRuntimeError(f"chan-send 要求通道句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            try:
                ch.send(v)
                self.stack.append(("ok", None))
            except VMRuntimeError as e:
                self.stack.append(("err", str(e)))
        elif code == "CHAN_RECV":
            hid = self.stack.pop()
            ch = self.shared["chans"].get(hid)
            if ch is None:
                raise VMRuntimeError(f"chan-recv 要求通道句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            okv, v = ch.recv()
            self.stack.append(("ok", v) if okv else ("err", "通道已关闭且为空"))
        elif code == "CHAN_CLOSE":
            hid = self.stack.pop()
            ch = self.shared["chans"].get(hid)
            if ch is not None:
                ch.close()
            self.stack.append(None)
        elif code == "THREAD_SPAWN":
            arr = self.stack.pop()
            name = self.stack.pop()
            args = list(arr) if isinstance(arr, list) else [arr]
            box: dict[str, Any] = {}
            vm2 = VM(self.prog, argv=list(self.argv), stdin=self.stdin, env=self.env,
                     shared=self.shared)

            def _worker() -> None:
                try:
                    vm2.call(str(name), args)
                    box["v"] = vm2.stack[-1] if vm2.stack else None
                    box["out"] = list(vm2.output)
                except Exception as e:
                    box["e"] = str(e)

            t = threading.Thread(target=_worker, daemon=True)
            t.start()
            hid = self._new_handle()
            self.shared["threads"][hid] = (t, box)
            self.stack.append(("ok", hid))
        elif code == "THREAD_JOIN":
            hid = self.stack.pop()
            ent = self.shared["threads"].pop(hid, None)
            if ent is None:
                raise VMRuntimeError(f"thread-join 要求线程句柄: {hid!r}", "handle",
                                     {"handle_id": hid, "found": VM.type_name(hid)})
            t, box = ent
            t.join()
            self.output.extend(box.get("out", []))
            if "e" in box:
                self.stack.append(("err", box["e"]))
            else:
                self.stack.append(("ok", box.get("v")))
        elif code == "HTTP_SERVE_ONCE":
            hname = self.stack.pop()
            port = self.stack.pop()
            if not isinstance(hname, str):
                raise VMRuntimeError(f"http-serve-once 要求 handler 函数名: {hname!r}", "type",
                                     {"expected": "string", "found": VM.type_name(hname)})
            try:
                reqs = self._http_serve("127.0.0.1", port, hname, 1)
                if reqs:
                    self.stack.append(("ok", reqs[0]))
                else:
                    self.stack.append(("err", "http-serve-once 没有收到有效请求"))
            except Exception as e:
                self.stack.append(("err", f"http-serve-once 失败: {e}"))
        elif code == "HTTP_SERVE":
            maxn = self.stack.pop()
            hname = self.stack.pop()
            port = self.stack.pop()
            if not isinstance(hname, str):
                raise VMRuntimeError(f"http-serve 要求 handler 函数名: {hname!r}", "type",
                                     {"expected": "string", "found": VM.type_name(hname)})
            if not isinstance(maxn, int):
                raise VMRuntimeError(f"http-serve 要求 max 为整数: {maxn!r}", "type",
                                     {"expected": "int", "found": VM.type_name(maxn)})
            try:
                reqs = self._http_serve("127.0.0.1", port, hname, maxn)
                self.stack.append(("ok", len(reqs)))
            except Exception as e:
                self.stack.append(("err", f"http-serve 失败: {e}"))
        elif code == "GT":
            b, a = self.stack.pop(), self.stack.pop()
            self.stack.append(a > b)
        elif code == "TO_BOOL":
            v = self.stack.pop()
            if isinstance(v, bool):
                self.stack.append(v)
            elif isinstance(v, (int, float)):
                self.stack.append(v != 0)
            elif isinstance(v, str):
                self.stack.append(len(v) > 0)
            elif v is None:
                self.stack.append(False)
            else:
                self.stack.append(True)
        elif code == "SORT":
            a = self.stack.pop()
            if not isinstance(a, list):
                raise VMRuntimeError(f"sort 要求数组: {a!r}", "type",
                                     {"expected": "array", "found": VM.type_name(a)})
            try:
                a = sorted(a)
            except TypeError:
                raise VMRuntimeError("sort 元素不可比较（需全为数字或全为字符串）", "state",
                                     {"constraint": "comparable-elements", "allowed": ["number", "string"]})
            self.stack.append(a)
        elif code == "ADD":
            b, a = self.stack.pop(), self.stack.pop()
            self.stack.append(a + b)
        elif code == "SUB":
            b, a = self.stack.pop(), self.stack.pop()
            self.stack.append(a - b)
        elif code == "MUL":
            b, a = self.stack.pop(), self.stack.pop()
            self.stack.append(a * b)
        elif code == "DIV":
            b, a = self.stack.pop(), self.stack.pop()
            if b == 0:
                raise VMRuntimeError("除零", "divzero")
            if isinstance(a, float) or isinstance(b, float):
                self.stack.append(a / b)
            else:
                self.stack.append(int(a / b))
        elif code == "MOD":
            b, a = self.stack.pop(), self.stack.pop()
            if b == 0:
                raise VMRuntimeError("取模除零", "divzero")
            self.stack.append(a - b * int(a / b))
        elif code == "EQ":
            b, a = self.stack.pop(), self.stack.pop()
            self.stack.append(a == b)
        elif code in ("BAND", "BOR", "BXOR", "SHL", "SHR"):
            b, a = self.stack.pop(), self.stack.pop()
            if not isinstance(a, int) or not isinstance(b, int):
                raise VMRuntimeError(
                    f"{code.lower()} 要求 int 参数，得到: {a!r} 与 {b!r}", "type",
                    {"expected": "int", "found": [VM.type_name(a), VM.type_name(b)]})
            if code == "BAND":
                self.stack.append(a & b)
            elif code == "BOR":
                self.stack.append(a | b)
            elif code == "BXOR":
                self.stack.append(a ^ b)
            elif code == "SHL":
                if b < 0:
                    raise VMRuntimeError(f"shl 位移量不能为负: {b}", "state",
                                         {"constraint": "non-negative", "shift": b})
                self.stack.append(a << b)
            else:
                if b < 0:
                    raise VMRuntimeError(f"shr 位移量不能为负: {b}", "state",
                                         {"constraint": "non-negative", "shift": b})
                self.stack.append(a >> b)
        elif code == "NOT":
            v = self.stack.pop()
            if not isinstance(v, bool):
                raise VMRuntimeError(f"not 要求 bool，得到: {v!r}", "type",
                                     {"expected": "bool", "found": VM.type_name(v)})
            self.stack.append(not v)
        elif code == "NE":
            b, a = self.stack.pop(), self.stack.pop()
            self.stack.append(a != b)
        elif code == "LT":
            b, a = self.stack.pop(), self.stack.pop()
            self.stack.append(a < b)
        elif code == "LE":
            b, a = self.stack.pop(), self.stack.pop()
            self.stack.append(a <= b)
        elif code == "GE":
            b, a = self.stack.pop(), self.stack.pop()
            self.stack.append(a >= b)
        elif code == "CONCAT":
            b, a = self.stack.pop(), self.stack.pop()
            self.stack.append(str(a) + str(b))
        elif code == "STRLEN":
            s = self.stack.pop()
            if not isinstance(s, str):
                raise VMRuntimeError(f"strlen 要求字符串: {s!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s)})
            self.stack.append(len(s))
        elif code == "STR_AT":
            i, s = self.stack.pop(), self.stack.pop()
            if not isinstance(s, str):
                raise VMRuntimeError(f"str-at 要求字符串: {s!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s)})
            if not isinstance(i, int) or i < 0 or i >= len(s):
                raise VMRuntimeError(f"str-at 索引越界: {i}", "bounds",
                                      {"index": i, "length": len(s)})
            self.stack.append(s[i])
        elif code == "SPLIT":
            sep, s = self.stack.pop(), self.stack.pop()
            if not isinstance(s, str) or not isinstance(sep, str):
                raise VMRuntimeError(f"str-split 要求两个字符串: {s!r} {sep!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(s), VM.type_name(sep)]})
            self.stack.append(s.split(sep))
        elif code == "STR_CONTAINS":
            needle, hay = self.stack.pop(), self.stack.pop()
            if not isinstance(hay, str) or not isinstance(needle, str):
                raise VMRuntimeError(f"str-contains 要求两个字符串: {hay!r} {needle!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(hay), VM.type_name(needle)]})
            self.stack.append(needle in hay)
        elif code == "LOG":
            msg, level = self.stack.pop(), self.stack.pop()
            if not isinstance(level, str):
                raise VMRuntimeError(f"log 等级要求字符串: {level!r}", "type",
                                     {"expected": "string", "found": VM.type_name(level)})
            order = {"debug": 0, "info": 1, "warn": 2, "error": 3}
            lv = level.lower()
            if lv not in order:
                raise VMRuntimeError(f"log 等级只能是 debug/info/warn/error: {level!r}", "state",
                                     {"constraint": "enum", "allowed": ["debug", "info", "warn", "error"], "got": level})
            thr_name = (self.env.get("JIG_LOG") or os.environ.get("JIG_LOG") or "info").lower()
            thr = order.get(thr_name, 1)
            if order[lv] >= thr:
                print(f"[{lv.upper()}] {self.display(msg)}", file=sys.stderr)
            self.stack.append(None)
        elif code == "ARG_PARSE":
            spec = self.stack.pop()
            if not (isinstance(spec, tuple) and len(spec) == 2 and spec[0] == "map"):
                raise VMRuntimeError(f"arg-parse 要求字典作为选项表: {spec!r}", "type",
                                     {"expected": "map", "found": VM.type_name(spec)})
            table = spec[1]
            for k, v in table.items():
                if not isinstance(k, str) or not isinstance(v, str):
                    raise VMRuntimeError(f"arg-parse 选项表要求字符串键值: {k!r}={v!r}", "type",
                                         {"expected": "string", "found": [VM.type_name(k), VM.type_name(v)]})
            out: dict[str, Any] = {}
            pos: list[str] = []
            items = list(self.argv)
            i, err = 0, None
            while i < len(items) and err is None:
                tok = items[i]
                if tok.startswith("--") and len(tok) > 2:
                    body = tok[2:]
                    if "=" in body:
                        name, val = body.split("=", 1)
                        has = True
                    else:
                        name, val, has = body, None, False
                    if name not in table:
                        err = f"未知选项: --{name}"
                        break
                    typ = table[name]
                    if typ == "bool":
                        if has and val.lower() not in ("1", "0", "true", "false", "yes", "no"):
                            err = f"选项 --{name} 的布尔值不合法: {val!r}"
                        else:
                            out[name] = True if not has else val.lower() in ("1", "true", "yes")
                    else:
                        if not has:
                            i += 1
                            if i >= len(items):
                                err = f"选项 --{name} 缺少值"
                                break
                            val = items[i]
                        try:
                            if typ == "int":
                                out[name] = int(val, 10)
                            elif typ == "float":
                                out[name] = float(val)
                            elif typ == "str":
                                out[name] = val
                            else:
                                err = f"选项 --{name} 的类型未知: {typ!r}"
                        except (TypeError, ValueError):
                            err = f"选项 --{name} 的值不符合 {typ}: {val!r}"
                    i += 1
                else:
                    pos.append(tok)
                    i += 1
            if err is not None:
                self.stack.append(("err", err))
            else:
                for k, t in table.items():
                    if k not in out and t == "bool":
                        out[k] = False
                out["_"] = pos
                self.stack.append(("ok", ("map", out)))
        elif code == "EPRINT":
            value = self.stack.pop()
            print(self.display(value), file=sys.stderr)
            self.stack.append(None)
        elif code == "STR_TRIM":
            s = self.stack.pop()
            if not isinstance(s, str):
                raise VMRuntimeError(f"str-trim 要求字符串: {s!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s)})
            self.stack.append(s.strip())
        elif code == "STR_LOWER":
            s = self.stack.pop()
            if not isinstance(s, str):
                raise VMRuntimeError(f"str-lower 要求字符串: {s!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s)})
            self.stack.append(s.lower())
        elif code == "STR_UPPER":
            s = self.stack.pop()
            if not isinstance(s, str):
                raise VMRuntimeError(f"str-upper 要求字符串: {s!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s)})
            self.stack.append(s.upper())
        elif code == "STARTS_WITH":
            prefix, hay = self.stack.pop(), self.stack.pop()
            if not isinstance(hay, str) or not isinstance(prefix, str):
                raise VMRuntimeError(f"str-starts-with 要求两个字符串: {hay!r} {prefix!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(hay), VM.type_name(prefix)]})
            self.stack.append(hay.startswith(prefix))
        elif code == "ENDS_WITH":
            suffix, hay = self.stack.pop(), self.stack.pop()
            if not isinstance(hay, str) or not isinstance(suffix, str):
                raise VMRuntimeError(f"str-ends-with 要求两个字符串: {hay!r} {suffix!r}", "type",
                                     {"expected": "string", "found": [VM.type_name(hay), VM.type_name(suffix)]})
            self.stack.append(hay.endswith(suffix))
        elif code == "TO_STR":
            v = self.stack.pop()
            if isinstance(v, bool):
                self.stack.append("true" if v else "false")
            elif v is None:
                self.stack.append("unit")
            elif isinstance(v, str):
                self.stack.append(v)
            else:
                self.stack.append(VM.display(v))   # 结构/result/map/函数值统一走 display
        elif code == "PARSE_INT":
            s = self.stack.pop()
            if not isinstance(s, str):
                raise VMRuntimeError(f"parse-int 要求字符串: {s!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s)})
            try:
                self.stack.append(("ok", int(s)))
            except ValueError:
                self.stack.append(("err", s))
        elif code == "PARSE_FLOAT":
            s = self.stack.pop()
            if not isinstance(s, str):
                raise VMRuntimeError(f"parse-float 要求字符串: {s!r}", "type",
                                     {"expected": "string", "found": VM.type_name(s)})
            try:
                self.stack.append(("ok", float(s)))
            except ValueError:
                self.stack.append(("err", s))
        elif code == "TO_INT":
            v = self.stack.pop()
            if isinstance(v, bool):
                self.stack.append(int(v))
            elif isinstance(v, int):
                self.stack.append(v)
            elif isinstance(v, float):
                self.stack.append(int(v))
            else:
                raise VMRuntimeError(f"to-int 要求数值: {v!r}", "type",
                                     {"expected": "number", "found": VM.type_name(v)})
        elif code == "TO_FLOAT":
            v = self.stack.pop()
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                raise VMRuntimeError(f"to-float 要求数值: {v!r}", "type",
                                     {"expected": "number", "found": VM.type_name(v)})
            self.stack.append(float(v))
        elif code == "BYTES_TO_STRING":
            v = self.stack.pop()
            if not (isinstance(v, tuple) and v[0] == "bytes"):
                raise VMRuntimeError(f"bytes-to-string 要求 bytes，得到: {v!r}", "type",
                                     {"expected": "bytes", "found": VM.type_name(v)})
            try:
                self.stack.append(v[1].decode("utf-8"))
            except UnicodeDecodeError:
                raise VMRuntimeError("bytes-to-string 要求 UTF-8 文本，该字节串不是合法 UTF-8", "encode",
                                     {"format": "utf-8", "stage": "decode"})
        elif code == "TO_BYTES":
            v = self.stack.pop()
            if not (isinstance(v, tuple) and v[0] == "bytes"):
                raise VMRuntimeError(f"to-bytes 要求 bytes，得到: {v!r}", "type",
                                     {"expected": "bytes", "found": VM.type_name(v)})
            self.stack.append(v)
        elif code == "HALT":
            self.calls.clear()
            self.pc = 10 ** 9
        else:
            raise VMRuntimeError(f"未知指令: {code}")

    def return_from(self) -> None:
        result = self.stack[-1] if self.stack else None
        if self.calls:
            self.func, self.pc, self.locals, self.stack = self.calls.pop()
            self.stack.append(result)
        else:
            self.stack = [result]

    @staticmethod
    def type_name(v: Any) -> str:
        """取运行时值的 Jig 类型标签，供 type 类错误的 detail 程序化解析。"""
        if v is None:
            return "unit"
        if isinstance(v, bool):
            return "bool"
        if isinstance(v, int):
            return "int"
        if isinstance(v, float):
            return "float"
        if isinstance(v, str):
            return "string"
        if isinstance(v, list):
            return "array"
        if isinstance(v, tuple):
            if v and v[0] in ("bytes", "map", "struct", "variant", "ok", "err", "fn"):
                return {"bytes": "bytes", "map": "map", "struct": "struct",
                        "variant": "variant", "ok": "result", "err": "result",
                        "fn": "function"}[v[0]]
            if v and v[0] in ("reader", "binreader", "socket", "thread", "chan",
                              "ffi-lib", "ffi-fn", "buf", "mmap", "view", "lock"):
                return "handle"
            return v[0] if v else "tuple"
        return "unknown"

    @staticmethod
    def display(v: Any) -> str:
        if v is None:
            return "unit"
        if isinstance(v, tuple) and v[0] == "bytes":
            return f"<bytes {len(v[1])}>"
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, tuple) and v[0] == "struct":
            return f"{v[1]}{v[2]}"
        if isinstance(v, tuple) and v[0] == "variant":
            if not v[3]:
                return f"{v[1]}.{v[2]}"
            inner = ", ".join(VM.display(x) for x in v[3])
            return f"{v[1]}.{v[2]}({inner})"
        if isinstance(v, tuple) and v[0] in ("ok", "err"):
            return f"{v[0]}({VM.display(v[1])})"
        if isinstance(v, tuple) and v[0] == "fn":
            return f"<fn {v[1]}>"
        if isinstance(v, tuple) and v[0] == "reader":
            return f"<reader {v[2]}>"
        if isinstance(v, tuple) and v[0] == "binreader":
            return f"<binreader {v[2]}>"
        if isinstance(v, tuple) and v[0] == "map":
            inner = ", ".join(f"{k}: {VM.display(x)}" for k, x in v[1].items())
            return f"map{{{inner}}}"
        return str(v)


def run(prog: dict[str, Any], entry: str | None = None,
        argv: list[str] | None = None, stdin: Any = None,
        env: dict[str, str] | None = None) -> tuple[Any, list[str]]:
    vm = VM(prog, argv, stdin, env)
    result = vm.run(entry, stdin=stdin, env=env)
    return result, vm.output
