"""v0.1 编译器第一层：词法分析 + S-expression 解析 → AST。

仅实现解析，不做签名检查、字节码生成。
AST 节点用 dict 表示，带 kind、位置、子节点字段。

文法（靶样例实际写法）：
  module  ::= { toplevel }
  fn      ::= "(" "fn" ident [ "(" [ param { param } ] ")" ] "->" type block ")"
  param   ::= "(" ident ":" type ")"
  struct  ::= "(" "struct" ident { field } ")"
  field   ::= "(" ident ":" type ")"
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


TOKEN_RE = re.compile(
    r"""
    \s+                         |
    ;[^\n]*                     |
    ->                          |
    "(?:[^"\\]|\\.)*"           |
    \(                          |
    \)                          |
    \[                          |
    \]                          |
    -?[0-9]+\.[0-9]+            |
    -?[0-9]+                    |
    [A-Za-z_][A-Za-z0-9_-]*(\.[A-Za-z_][A-Za-z0-9_-]*)* |
    [+\-*]                      |
    \.                          |
    :                           |
    true|false|unit             |
    eq|lt
    """,
    re.VERBOSE,
)


@dataclass
class Token:
    kind: str
    value: str
    start: int
    end: int


def tokenize(src: str) -> list[Token]:
    tokens: list[Token] = []
    pos, n = 0, len(src)
    while pos < n:
        m = TOKEN_RE.match(src, pos)
        if not m:
            raise ParseError(f"无法识别的字符: {src[pos]!r} @ {pos}", pos, pos + 1)
        text = m.group(0)
        if text.isspace() or text.startswith(";"):
            pos = m.end()
            continue
        start, end = m.start(), m.end()
        if text == "(":
            kind = "lparen"
        elif text == ")":
            kind = "rparen"
        elif text == "[":
            kind = "lbracket"
        elif text == "]":
            kind = "rbracket"
        elif text == ".":
            kind = "dot"
        elif text == ":":
            kind = "colon"
        elif text == "->":
            kind = "arrow"
        elif text in ("true", "false"):
            kind = "bool"
        elif text == "unit":
            kind = "unit"
        elif text.startswith('"'):
            kind = "string"
        elif re.fullmatch(r"-?[0-9]+\.[0-9]+", text):
            kind = "float"
        elif re.fullmatch(r"-?[0-9]+", text):
            kind = "int"
        elif text in ("+", "-", "*", "eq", "lt"):
            kind = "op"
        else:
            kind = "ident"
        tokens.append(Token(kind, text, start, end))
        pos = m.end()
    return tokens


class ParseError(Exception):
    def __init__(self, message: str, start: int, end: int, code: str = "E_PARSE"):
        super().__init__(message)
        self.message = message
        self.start, self.end, self.code = start, end, code

    def diag(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "loc": {"start": self.start, "end": self.end},
            "message": self.message,
        }


@dataclass
class Parser:
    tokens: list[Token]
    pos: int = 0

    def peek(self) -> Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def next(self) -> Token:
        t = self.peek()
        if t is None:
            raise ParseError("意外的输入结束", 0, 0)
        self.pos += 1
        return t

    def expect(self, kind: str) -> Token:
        t = self.next()
        if t.kind != kind:
            raise ParseError(f"期望 {kind}, 得到 {t.kind}({t.value})", t.start, t.end)
        return t

    # -- 顶层 ---------------------------------------------------------------

    def parse_module(self) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        while self.peek() is not None:
            items.append(self.parse_toplevel())
        return {"kind": "module", "items": items}

    def parse_toplevel(self) -> dict[str, Any]:
        self.expect("lparen")
        head = self.next()
        if head.kind == "ident" and head.value == "fn":
            return self.parse_fn(head)
        if head.kind == "ident" and head.value == "struct":
            return self.parse_struct(head)
        if head.kind == "ident" and head.value == "enum":
            return self.parse_enum(head)
        if head.kind == "ident" and head.value == "export":
            name = self.expect("ident")
            self.expect("rparen")
            return {"kind": "export", "name": name.value, "loc": [head.start, name.end]}
        if head.kind == "ident" and head.value == "test":
            return self.parse_test(head)
        if head.kind == "ident" and head.value == "import":
            tpath = self.expect("string")
            alias = None
            if self.peek() and self.peek().kind == "ident" and self.peek().value == "as":
                self.next()
                alias = self.expect("ident").value
            self.expect("rparen")
            return {"kind": "import", "path": tpath.value[1:-1], "alias": alias,
                    "loc": [head.start, tpath.end]}
        if head.kind == "ident" and head.value == "needs":
            caps: list[str] = []
            while self.peek() and self.peek().kind == "ident":
                caps.append(self.next().value)
            self.expect("rparen")
            if not caps:
                raise ParseError("needs 至少声明一项能力", head.start, head.end)
            return {"kind": "needs", "caps": caps, "loc": [head.start, head.end]}
        raise ParseError(f"未知顶层形式: {head.value}", head.start, head.end)

    # -- 函数 ---------------------------------------------------------------

    def parse_fn(self, kw: Token) -> dict[str, Any]:
        name = self.expect("ident")
        tparams: list[str] = []
        if self.peek() and self.peek().kind == "lbracket":
            self.next()
            while self.peek() and self.peek().kind != "rbracket":
                tparams.append(self.expect("ident").value)
            self.expect("rbracket")
        params: list[dict[str, Any]] = []
        # 参数区：空 () 表示无参；否则每个参数自带 (a: T)
        if self.peek() and self.peek().kind == "lparen":
            nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            if nxt and nxt.kind == "rparen":
                self.next(); self.next()  # 空 ()
            else:
                while self.peek() and self.peek().kind == "lparen":
                    params.append(self.parse_param())
        self.expect("arrow")
        ret_type = self.parse_type()
        body = self.parse_block()
        self.expect("rparen")
        return {
            "kind": "fn", "name": name.value, "params": params,
            "tparams": tparams, "returns": ret_type, "body": body,
            "loc": [kw.start, name.end],
        }

    def parse_param(self) -> dict[str, Any]:
        self.expect("lparen")
        name = self.expect("ident")
        if self.peek() and self.peek().kind == "colon":
            self.expect("colon")
            ptype = self.parse_type()
        else:
            ptype = {"kind": "type", "name": "?", "loc": [name.start, name.end]}
        self.expect("rparen")
        return {"kind": "param", "name": name.value, "type": ptype, "loc": [name.start, name.end]}

    def parse_test(self, kw: Token) -> dict[str, Any]:
        name = self.expect("ident")
        body = self.parse_block()
        self.expect("rparen")
        return {"kind": "test", "name": name.value, "body": body, "loc": [kw.start, name.end]}

    # -- 结构体 -------------------------------------------------------------

    def parse_struct(self, kw: Token) -> dict[str, Any]:
        name = self.expect("ident")
        fields: list[dict[str, Any]] = []
        while self.peek() and self.peek().kind == "lparen":
            fields.append(self.parse_field())
        self.expect("rparen")
        return {"kind": "struct", "name": name.value, "fields": fields, "loc": [kw.start, name.end]}

    def parse_enum(self, kw: Token) -> dict[str, Any]:
        name = self.expect("ident")
        variants: list[dict[str, Any]] = []
        while self.peek() and self.peek().kind == "lparen":
            self.expect("lparen")
            vname = self.expect("ident")
            fields: list[dict[str, Any]] = []
            # 带载荷变体：(rect w: float h: float)；无载荷：(red)
            while self.peek() and self.peek().kind == "ident":
                pname = self.next()
                self.expect("colon")
                ptype = self.parse_type()
                fields.append({"name": pname.value, "type": ptype,
                               "loc": [pname.start, ptype["loc"][1]]})
            self.expect("rparen")
            variants.append({"name": vname.value, "fields": fields,
                             "loc": [vname.start, vname.end]})
        self.expect("rparen")
        return {"kind": "enum", "name": name.value, "variants": variants,
                "loc": [kw.start, name.end]}

    def parse_field(self) -> dict[str, Any]:
        self.expect("lparen")
        fname = self.expect("ident")
        if self.peek() and self.peek().kind == "colon":
            self.expect("colon")
            ftype = self.parse_type()
        else:
            ftype = {"kind": "type", "name": "?", "loc": [fname.start, fname.end]}
        self.expect("rparen")
        return {"kind": "field", "name": fname.value, "type": ftype, "loc": [fname.start, fname.end]}

    # -- 类型 ---------------------------------------------------------------

    def parse_type(self) -> dict[str, Any]:
        t = self.peek()
        if t and t.kind == "lparen":
            self.next()
            head = self.expect("ident")
            if head.value == "array":
                elem = self.parse_type()
                self.expect("rparen")
                return {"kind": "type", "name": f"array<{elem['name']}>", "loc": [t.start, head.end]}
            if head.value == "result":
                ok_t = self.parse_type()
                err_t = self.parse_type()
                self.expect("rparen")
                return {"kind": "type", "name": f"result<{ok_t['name']},{err_t['name']}>", "loc": [t.start, head.end]}
            if head.value == "func":
                # (func (t1 t2) -> r) ⇒ func<t1,t2>->r ；无参写 (func () -> r)
                self.expect("lparen")
                pt: list[str] = []
                while self.peek() and self.peek().kind != "rparen":
                    pt.append(self.parse_type()["name"])
                self.expect("rparen")
                self.expect("arrow")
                rt = self.parse_type()["name"]
                self.expect("rparen")
                return {"kind": "type", "name": "func<" + ",".join(pt) + ">->" + rt,
                        "loc": [t.start, head.end]}
            if head.value == "map":
                # v0.23：键值类型保留成 map<K,V>；裸 map 仍表示"未参数化"
                k_t = self.parse_type()
                v_t = self.parse_type()
                self.expect("rparen")
                return {"kind": "type", "name": f"map<{k_t['name']},{v_t['name']}>",
                        "loc": [t.start, head.end]}
            raise ParseError(f"未知复合类型: {head.value}", head.start, head.end, code="E_SIGNATURE")
        t = self.next()
        if t.kind in ("ident", "unit", "bool", "int", "float", "string"):
            return {"kind": "type", "name": t.value, "loc": [t.start, t.end]}
        raise ParseError(f"期望类型, 得到 {t.value}", t.start, t.end, code="E_SIGNATURE")

    # -- 模式（解构绑定） ---------------------------------------------------

    def parse_match_arm(self) -> dict[str, Any]:
        """解析一个 match 分支：`(ok v) body` / `(err e) body`，或枚举变体臂 `(red) body` / `(rect w h) body`。

        绑定变量可选，可为多个；result 臂单变量，枚举多载荷臂按字段顺序绑定。
        """
        self.expect("lparen")
        tag = self.expect("ident")
        vars: list[str] = []
        while self.peek() and self.peek().kind == "ident":
            vars.append(self.next().value)
        self.expect("rparen")
        body = self.parse_expr()
        return {"kind": tag.value, "vars": vars, "body": body,
                "loc": [tag.start, tag.end]}

    def parse_pattern(self) -> dict[str, Any]:
        t = self.peek()
        if t.kind == "ident":
            self.next()
            return {"kind": "ident", "name": t.value, "loc": [t.start, t.end]}
        if t.kind == "lbracket":
            self.next()
            vars_: list[str] = []
            while self.peek() and self.peek().kind != "rbracket":
                vars_.append(self.expect("ident").value)
            self.expect("rbracket")
            return {"kind": "array", "vars": vars_, "loc": [t.start, t.end]}
        if t.kind == "lparen":
            self.next()
            head = self.expect("ident").value
            vars_ = []
            while self.peek() and self.peek().kind != "rparen":
                vars_.append(self.expect("ident").value)
            self.expect("rparen")
            return {"kind": "struct", "name": head, "vars": vars_, "loc": [t.start, t.end]}
        raise ParseError(f"期望绑定模式, 得到 {t.value}", t.start, t.end)

    # -- 块 -----------------------------------------------------------------

    def parse_block(self) -> dict[str, Any]:
        t = self.peek()
        if t is None:
            raise ParseError("块意外结束", 0, 0)
        # begin 为可选分组关键字，不改变块结构
        if t.kind == "ident" and t.value == "begin":
            self.next()
        stmts: list[dict[str, Any]] = []
        while self.peek() and self.peek().kind != "rparen":
            stmts.append(self.parse_expr())
        if not stmts:
            raise ParseError("块至少需要一个表达式", t.start, t.end)
        return {"kind": "block", "stmts": stmts, "loc": [t.start, stmts[-1]["loc"][1]]}

    # -- 表达式 -------------------------------------------------------------

    def parse_expr(self) -> dict[str, Any]:
        t = self.peek()
        if t is None:
            raise ParseError("表达式意外结束", 0, 0)
        if t.kind == "lparen":
            self.next()
            if self.peek() and self.peek().kind == "lparen":
                # ((expr) args)：头部本身是复合表达式，按"调用一个函数值"处理
                head_expr = self.parse_expr()
                dargs: list[dict[str, Any]] = []
                while self.peek() and self.peek().kind != "rparen":
                    dargs.append(self.parse_expr())
                self.expect("rparen")
                return {"kind": "direct-call", "callee": head_expr, "args": dargs,
                        "loc": [head_expr["loc"][0], head_expr["loc"][1]]}
            head = self.next()
            if head.kind == "ident" and head.value == "if":
                cond, then, else_ = self.parse_expr(), self.parse_expr(), self.parse_expr()
                self.expect("rparen")
                return {"kind": "if", "cond": cond, "then": then, "else": else_, "loc": [head.start, head.end]}
            if head.kind == "ident" and head.value == "while":
                cond = self.parse_expr()
                body = self.parse_expr()
                self.expect("rparen")
                return {"kind": "while", "cond": cond, "body": body, "loc": [head.start, head.end]}
            if head.kind == "ident" and head.value == "lambda":
                params: list[dict[str, Any]] = []
                if self.peek() and self.peek().kind == "lparen":
                    nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
                    if nxt and nxt.kind == "rparen":
                        self.next(); self.next()      # 无参 ()
                    else:
                        while self.peek() and self.peek().kind == "lparen":
                            params.append(self.parse_param())
                self.expect("arrow")
                ret = self.parse_type()
                body = self.parse_block()
                self.expect("rparen")
                return {"kind": "lambda", "params": params, "returns": ret,
                        "body": body, "loc": [head.start, head.end]}
            if head.kind == "ident" and head.value == "let":
                pattern = self.parse_pattern()
                value = self.parse_expr()
                self.expect("rparen")
                return {"kind": "let", "pattern": pattern, "value": value, "loc": [head.start, head.end]}
            if head.kind == "ident" and head.value == "try":
                # (try e)：e 是 result；ok 取值，err 立即从当前函数返回
                expr = self.parse_expr()
                self.expect("rparen")
                return {"kind": "try", "expr": expr, "loc": [head.start, head.end]}
            if head.kind == "ident" and head.value == "match":
                # (match e (ok v) then) (err e) else  —— result 穷尽分支
                scrutinee = self.parse_expr()
                arms: list[dict[str, Any]] = []
                while self.peek() and self.peek().kind == "lparen":
                    arm = self.parse_match_arm()
                    arms.append(arm)
                self.expect("rparen")
                return {"kind": "match", "expr": scrutinee, "arms": arms,
                        "loc": [head.start, head.end]}
            if head.kind == "ident" and head.value == "begin":
                stmts = []
                while self.peek() and self.peek().kind != "rparen":
                    stmts.append(self.parse_expr())
                self.expect("rparen")
                return {"kind": "block", "stmts": stmts, "loc": [head.start, head.end]}
            if head.kind == "dot":
                field = self.expect("ident")
                obj = self.parse_expr()
                self.expect("rparen")
                return {"kind": "field-access", "field": field.value, "object": obj, "loc": [head.start, field.end]}
            if head.kind in ("ident", "op"):
                args: list[dict[str, Any]] = []
                while self.peek() and self.peek().kind != "rparen":
                    args.append(self.parse_expr())
                self.expect("rparen")
                return {"kind": "call", "callee": head.value, "args": args, "loc": [head.start, head.end]}
            raise ParseError(f"未知表达式形式: {head.value}", head.start, head.end)

        if t.kind in ("int", "float", "bool", "unit", "string"):
            self.next()
            return {"kind": "literal", "literal": t.kind, "value": t.value, "loc": [t.start, t.end]}
        if t.kind == "ident":
            self.next()
            return {"kind": "ident-ref", "name": t.value, "loc": [t.start, t.end]}
        raise ParseError(f"无法解析表达式: {t.value}", t.start, t.end)


def parse(src: str) -> dict[str, Any]:
    return Parser(tokenize(src)).parse_module()


def parse_diag(src: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    try:
        return parse(src), []
    except ParseError as e:
        return None, [e.diag()]
