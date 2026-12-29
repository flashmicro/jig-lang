"""v0.1 编译器第三层（上）：AST → 栈式字节码。

字节码指令（元组）：
  ("PUSH", value)
  ("LOAD", name)
  ("STORE", name)
  ("CALL", name, arity)
  ("RET",)
  ("JMP", offset)
  ("JIF", offset)
  ("NEW_STRUCT", name, arity)
  ("LD_FIELD", field)
  ("PRINT",)
  ("HALT",)
  ("ADD",) ("SUB",) ("MUL",) ("EQ",) ("LT",)
"""

from __future__ import annotations

from typing import Any


OP_ARITH = {"+": "ADD", "-": "SUB", "*": "MUL", "div": "DIV", "mod": "MOD",
            "eq": "EQ", "ne": "NE", "lt": "LT", "le": "LE", "ge": "GE",
            "not": "NOT"}

# 位运算（int 专用）：v0.27 加，供校验和/序列化等二进制处理用
OP_BITS = {"band": "BAND", "bor": "BOR", "bxor": "BXOR",
           "shl": "SHL", "shr": "SHR"}

# v0.32：系统能力原语 → opcode 一一对应（无操作数，参数已在栈上）
PRIM_OPS = {
    "sqlite-open": "SQLITE_OPEN",
    "sqlite-exec": "SQLITE_EXEC",
    "sqlite-query": "SQLITE_QUERY",
    "sqlite-close": "SQLITE_CLOSE",
    "http-serve-once": "HTTP_SERVE_ONCE",
    "http-serve": "HTTP_SERVE",
    "hex-decode": "HEX_DECODE",
    "sqlite-exec-params": "SQLITE_EXEC_PARAMS",
    "sqlite-query-params": "SQLITE_QUERY_PARAMS",
    "zip-list": "ZIP_LIST",
    "zip-read": "ZIP_READ",
    "zip-create": "ZIP_CREATE",
    "tar-list": "TAR_LIST",
    "tar-read": "TAR_READ",
    "tar-create": "TAR_CREATE",
    "sha1": "SHA1",
    "sha512": "SHA512",
    "hmac-sha256": "HMAC_SHA256",
    "arg-parse": "ARG_PARSE",
    "log": "LOG",
    "rand-seed": "RAND_SEED",
    "rand-int": "RAND_INT",
    "rand-float": "RAND_FLOAT",
    "csv-parse-line": "CSV_PARSE_LINE",
    "csv-escape": "CSV_ESCAPE",
    "gzip-compress": "GZIP_COMPRESS",
    "gzip-decompress": "GZIP_DECOMPRESS",
    "base64-encode": "BASE64_ENCODE",
    "base64-decode": "BASE64_DECODE",
    "md5": "MD5",
    "date-format": "DATE_FORMAT",
    "date-parse": "DATE_PARSE",
    "mmap-open": "MMAP_OPEN", "mmap-len": "MMAP_LEN", "mmap-close": "MMAP_CLOSE",
    "view-open": "VIEW_OPEN", "view-len": "VIEW_LEN", "view-slice": "VIEW_SLICE",
    "view-at": "VIEW_AT", "view-bytes": "VIEW_BYTES",
    "sock-connect": "SOCK_CONNECT", "sock-listen": "SOCK_LISTEN",
    "sock-accept": "SOCK_ACCEPT", "sock-send": "SOCK_SEND",
    "sock-recv": "SOCK_RECV", "sock-close": "SOCK_CLOSE",
    "sock-set-timeout": "SOCK_SET_TIMEOUT",
    "chan": "CHAN_NEW", "chan-send": "CHAN_SEND", "chan-recv": "CHAN_RECV",
    "chan-close": "CHAN_CLOSE",
    "thread-spawn": "THREAD_SPAWN", "thread-join": "THREAD_JOIN",
    "ffi-open": "FFI_OPEN", "ffi-close": "FFI_CLOSE", "ffi-sym": "FFI_SYM",
    "ffi-buf": "FFI_BUF", "buf-len": "BUF_LEN", "buf-addr": "BUF_ADDR",
    "buf-write": "BUF_WRITE", "buf-read": "BUF_READ",
    "buf-write-int": "BUF_WRITE_INT", "buf-read-int": "BUF_READ_INT",
}


def pattern_names(pat: dict[str, Any]) -> list[str]:
    """绑定模式里引入的名字。"""
    k = pat.get("kind")
    if k == "ident":
        return [pat["name"]]
    if k in ("array", "struct"):
        return list(pat.get("vars", []))
    return []


def free_in(node: Any, bound: set[str], out: set[str]) -> None:
    """收集表达式里的自由标识符（ident-ref），bound 里的名字不算。
    列表按语句序列处理：`let` 之后的名字进入后续语句的作用域。"""
    if isinstance(node, list):
        b = set(bound)
        for item in node:
            free_in(item, b, out)
            if isinstance(item, dict) and item.get("kind") == "let":
                b |= set(pattern_names(item["pattern"]))
        return
    if not isinstance(node, dict):
        return
    k = node.get("kind")
    if k == "ident-ref":
        if node["name"] not in bound:
            out.add(node["name"])
        return
    if k == "lambda":
        free_in(node["body"], set(bound) | {p["name"] for p in node["params"]}, out)
        return
    if k == "match":
        free_in(node["expr"], bound, out)
        for arm in node["arms"]:
            arm_bound = set(bound)
            arm_bound.update(arm["vars"])
            free_in(arm["body"], arm_bound, out)
        return
    if k == "try":
        free_in(node["expr"], bound, out)
        return
    for key, v in node.items():
        if key == "loc":
            continue
        free_in(v, bound, out)


def lambda_free(node: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    free_in(node["body"], {p["name"] for p in node["params"]}, out)
    return out


class Codegen:
    def __init__(self, ast: dict[str, Any]):
        self.ast = ast
        self.functions: dict[str, list[Any]] = {}
        self.structs: dict[str, dict[str, str]] = {}
        self.enums: dict[str, list[str]] = {}
        self.variant_owner: dict[str, str] = {}
        self.exports: set[str] = set()
        self.tmp = 0
        self.fn_names: set[str] = set()
        self.local_names: set[str] = set()
        self.lam = 0

    def gen(self) -> dict[str, Any]:
        for item in self.ast["items"]:
            if item["kind"] == "fn":
                self.fn_names.add(item["name"])
        for item in self.ast["items"]:
            if item["kind"] == "struct":
                self.structs[item["name"]] = {f["name"]: f["type"]["name"] for f in item["fields"]}
            elif item["kind"] == "enum":
                vmap: dict[str, int] = {}
                for v in item["variants"]:
                    vmap[v["name"]] = len(v["fields"])
                    self.variant_owner[v["name"]] = item["name"]
                self.enums[item["name"]] = vmap
            elif item["kind"] == "export":
                self.exports.add(item["name"])
        for item in self.ast["items"]:
            if item["kind"] == "fn":
                self.functions[item["name"]] = self.gen_fn(item)
            elif item["kind"] == "test":
                self.functions["$test_" + item["name"]] = self.gen_block(item["body"])
        return {
            "functions": self.functions,
            "structs": self.structs,
            "enums": self.enums,
            "exports": sorted(self.exports),
            "entry": "main" if "main" in self.functions else None,
        }

    def gen_fn(self, node: dict[str, Any]) -> list[Any]:
        saved, self.local_names = self.local_names, {p["name"] for p in node["params"]}
        instrs: list[Any] = []
        # 帧栈底→顶为实参 p0,p1,...；STORE 弹栈顶，故按逆序绑定
        for p in reversed(node["params"]):
            instrs.append(("STORE", p["name"]))
        instrs.extend(self.gen_block(node["body"]))
        instrs.append(("RET",))
        self.local_names = saved
        return instrs

    def gen_block(self, node: dict[str, Any]) -> list[Any]:
        instrs: list[Any] = []
        for stmt in node["stmts"]:
            instrs.extend(self.gen_expr(stmt))
        return instrs

    def gen_let(self, node: dict[str, Any]) -> list[Any]:
        pat = node["pattern"]
        instrs: list[Any] = []
        # 自递归 lambda：先立 cell，lambda 捕获到的就是它自己
        if pat["kind"] == "ident" and node["value"]["kind"] == "lambda" \
                and pat["name"] in lambda_free(node["value"]):
            instrs.append(("DECL", pat["name"]))
            self.local_names.add(pat["name"])
        instrs.extend(self.gen_expr(node["value"]))
        if pat["kind"] == "ident":
            self.local_names.add(pat["name"])   # 局部名遮蔽同名顶层函数时按变量取
            instrs.append(("STORE", pat["name"]))
            return instrs
        temp = f"$let{self.tmp}"
        self.tmp += 1
        instrs.append(("STORE", temp))
        if pat["kind"] == "array":
            for i, v in enumerate(pat["vars"]):
                instrs.append(("LOAD", temp))
                instrs.append(("PUSH", i))
                instrs.append(("INDEX",))
                instrs.append(("STORE", v))
        elif pat["kind"] == "struct":
            fields = list(self.structs.get(pat["name"], {}).keys())
            for field, v in zip(fields, pat["vars"]):
                instrs.append(("LOAD", temp))
                instrs.append(("LD_FIELD", field))
                instrs.append(("STORE", v))
        return instrs

    def gen_expr(self, node: dict[str, Any]) -> list[Any]:
        kind = node["kind"]
        if kind == "literal":
            return [("PUSH", self.literal_value(node))]
        if kind == "ident-ref":
            if node["name"] in self.fn_names and node["name"] not in self.local_names:
                return [("PUSH_FN", node["name"])]
            return [("LOAD", node["name"])]
        if kind == "try":
            return self.gen_try(node)
        if kind == "match":
            return self.gen_match(node)
        if kind == "let":
            return self.gen_let(node)
        if kind == "block":
            return self.gen_block(node)
        if kind == "if":
            return self.gen_if(node)
        if kind == "while":
            return self.gen_while(node)
        if kind == "field-access":
            instrs = self.gen_expr(node["object"])
            instrs.append(("LD_FIELD", node["field"]))
            return instrs
        if kind == "direct-call":
            instrs: list[Any] = list(self.gen_expr(node["callee"]))
            for a in node["args"]:
                instrs.extend(self.gen_expr(a))
            instrs.append(("CALL_VALUE", len(node["args"])))
            return instrs
        if kind == "lambda":
            # 只有真正来自外层的名字才进环境；顶层函数名走 PUSH_FN，不当捕获
            captured = tuple(sorted(n for n in lambda_free(node) if n not in self.fn_names))
            name = f"$lambda{self.lam}"
            self.lam += 1
            self.functions[name] = self.gen_fn(node)
            return [("MAKE_CLOSURE", name, captured)]
        if kind == "call":
            return self.gen_call(node)
        return []

    def literal_value(self, node: dict[str, Any]) -> Any:
        if node["literal"] == "int":
            return int(node["value"])
        if node["literal"] == "float":
            return float(node["value"])
        if node["literal"] == "bool":
            return node["value"] == "true"
        if node["literal"] == "string":
            raw = node["value"][1:-1]
            raw = (raw.replace("\\n", "\n").replace("\\t", "\t").replace("\\r", "\r")
                       .replace('\\"', '"').replace("\\\\", "\\"))
            return raw
        return None  # unit

    def gen_match(self, node: dict[str, Any]) -> list[Any]:
        """穷尽分支匹配：result(ok/err) 或 enum 变体。按臂标签分派代码生成。"""
        arms = node["arms"]
        if any(a["kind"] in self.variant_owner for a in arms):
            return self._gen_match_enum(node, arms)
        return self._gen_match_result(node, arms)

    def _gen_match_result(self, node: dict[str, Any], arms: list[dict[str, Any]]) -> list[Any]:
        """(match e (ok v) then) (err e) else 生成穷尽分支字节码。

        布局：
            <e> STORE r
            ;; ok 臂
            LOAD r; IS_OK; JIF <跳过 ok 臂到 err 判断>
            LOAD r; RESULT_OK; STORE v_ok; <then>; JMP <exit>
            ;; err 臂
            LOAD r; RESULT_ERR; STORE v_err; <else>
        变量名可能与外层冲突，用临时名绑定后在臂内 STORE 到目标名。
        """
        r = f"$match{self.tmp}"
        self.tmp += 1
        by_kind = {a["kind"]: a for a in arms}
        ok_arm = by_kind.get("ok")
        err_arm = by_kind.get("err")

        instrs: list[Any] = list(self.gen_expr(node["expr"]))
        instrs.append(("STORE", r))

        then_instrs: list[Any] = []
        if ok_arm is not None:
            then_instrs.append(("LOAD", r))
            then_instrs.append(("RESULT_OK",))
            if ok_arm["vars"]:
                then_instrs.append(("STORE", ok_arm["vars"][0]))
            then_instrs.extend(self.gen_expr(ok_arm["body"]))
        else:
            then_instrs.append(("PUSH", None))

        else_instrs: list[Any] = []
        if err_arm is not None:
            else_instrs.append(("LOAD", r))
            else_instrs.append(("RESULT_ERR",))
            if err_arm["vars"]:
                else_instrs.append(("STORE", err_arm["vars"][0]))
            else_instrs.extend(self.gen_expr(err_arm["body"]))
        else:
            else_instrs.append(("PUSH", None))

        # ok 判断：IS_OK 为假跳到 err 臂
        instrs.append(("LOAD", r))
        instrs.append(("IS_OK",))
        instrs.append(("JIF", len(then_instrs) + 1))
        instrs.extend(then_instrs)
        instrs.append(("JMP", len(else_instrs)))
        instrs.extend(else_instrs)
        return instrs

    def _gen_match_enum(self, node: dict[str, Any], arms: list[dict[str, Any]]) -> list[Any]:
        """枚举变体穷尽匹配（可带载荷）。线性判别标签，末臂兜底。

        有载荷臂判别通过后解包载荷绑定到臂变量；无载荷臂直接进 body。
        非末臂块：
            LOAD r; VARIANT_TAG; PUSH tag; EQ; JIF <跳过本臂>
            [LOAD r; VARIANT_FIELD j; STORE var_j] <body>; JMP <链尾出口>
        末臂：<body>（check 层已保证穷尽）。
        """
        r = f"$match{self.tmp}"
        self.tmp += 1
        bodies: list[list[Any]] = []
        for arm in arms:
            prologue: list[Any] = []
            enum_name = self.variant_owner[arm["kind"]]
            for j, var in enumerate(arm["vars"]):
                prologue += [("LOAD", r), ("VARIANT_FIELD", j), ("STORE", var)]
            bodies.append(prologue + self.gen_expr(arm["body"]))

        instrs: list[Any] = list(self.gen_expr(node["expr"]))
        instrs.append(("STORE", r))

        n = len(arms)
        tail = len(bodies[-1])
        blocks: list[list[Any]] = []
        for i in range(n - 2, -1, -1):
            body = bodies[i]
            block: list[Any] = [
                ("LOAD", r),
                ("VARIANT_TAG",),
                ("PUSH", arms[i]["kind"]),
                ("EQ",),
                ("JIF", len(body) + 1),
            ]
            block.extend(body)
            block.append(("JMP", tail))
            blocks.append(block)
            tail = 5 + len(body) + 1 + tail
        blocks.reverse()
        for b in blocks:
            instrs.extend(b)
        instrs.extend(bodies[-1])
        return instrs

    def gen_try(self, node: dict[str, Any]) -> list[Any]:
        """(try e)：e 是 result<T,E>；ok 取 T，err 立即 RET 把 E 交回调用方。

        字节布局（偏移一律相对 JIF/JMP 之后的下一条）：
            <e> STORE t; LOAD t; IS_OK
            JIF 3                 ; 假 → 落到 err 段
            LOAD t; UNWRAP        ; ok：拿 T
            JMP 2                 ; 跳过 err 段
            LOAD t; RET           ; err：把整个 result 原样交回调用方
        """
        tmp = f"$try{self.tmp}"
        self.tmp += 1
        instrs: list[Any] = list(self.gen_expr(node["expr"]))
        instrs.append(("STORE", tmp))
        instrs.append(("LOAD", tmp))
        instrs.append(("IS_OK",))
        instrs.append(("JIF", 3))
        instrs.append(("LOAD", tmp))
        instrs.append(("UNWRAP",))
        instrs.append(("JMP", 2))
        instrs.append(("LOAD", tmp))
        instrs.append(("RET",))
        return instrs

    def gen_if(self, node: dict[str, Any]) -> list[Any]:
        then_instrs = self.gen_expr(node["then"])
        else_instrs = self.gen_expr(node["else"])
        instrs: list[Any] = []
        instrs.extend(self.gen_expr(node["cond"]))
        # JIF 相对跳转：条件为假时跳过 then + JMP
        instrs.append(("JIF", len(then_instrs) + 1))
        instrs.extend(then_instrs)
        # JMP 相对跳转：跳过 else
        instrs.append(("JMP", len(else_instrs)))
        instrs.extend(else_instrs)
        return instrs

    def gen_while(self, node: dict[str, Any]) -> list[Any]:
        cond_instrs = self.gen_expr(node["cond"])
        body_instrs = self.gen_expr(node["body"])
        c, b = len(cond_instrs), len(body_instrs)
        instrs: list[Any] = []
        instrs.extend(cond_instrs)
        # 条件为假：跳过 body 和回跳 JMP 到 exit
        instrs.append(("JIF", b + 1))
        instrs.extend(body_instrs)
        # 回跳相对偏移：回到循环起点
        instrs.append(("JMP", -(c + b + 2)))
        return instrs

    def gen_logic(self, callee: str, args: list[dict[str, Any]]) -> list[Any]:
        """and / or：短路求值，左结合折成 2 元。

        and: <a> JIF(nb+1) <b> JMP 1 PUSH false   —— a 假则跳过 b，结果 false
        or : <a> JIF 2 PUSH true JMP nb <b>       —— a 真则跳过 b，结果 true
        偏移一律相对 JIF/JMP 之后的下一条指令（与 VM 的 pc += offset 一致）。
        """
        instrs: list[Any] = list(self.gen_expr(args[0]))
        for arg in args[1:]:
            nb = self.gen_expr(arg)
            if callee == "and":
                instrs.append(("JIF", len(nb) + 1))
                instrs.extend(nb)
                instrs.append(("JMP", 1))
                instrs.append(("PUSH", False))
            else:
                instrs.append(("JIF", 2))
                instrs.append(("PUSH", True))
                instrs.append(("JMP", len(nb)))
                instrs.extend(nb)
        return instrs

    def gen_call(self, node: dict[str, Any]) -> list[Any]:
        callee = node["callee"]
        if callee == "call":
            # (call f a b)：显式按函数值调用，不参与名字分发
            instrs: list[Any] = []
            for a in node["args"]:
                instrs.extend(self.gen_expr(a))
            instrs.append(("CALL_VALUE", len(node["args"]) - 1))
            return instrs
        if callee in ("and", "or"):
            return self.gen_logic(callee, node["args"])
        if callee in OP_ARITH:
            instrs: list[Any] = []
            for a in node["args"]:
                instrs.extend(self.gen_expr(a))
            instrs.append((OP_ARITH[callee],))
            return instrs
        if callee in OP_BITS:
            instrs = []
            for a in node["args"]:
                instrs.extend(self.gen_expr(a))
            instrs.append((OP_BITS[callee],))
            return instrs
        instrs = []
        for a in node["args"]:
            instrs.extend(self.gen_expr(a))
        arity = len(node["args"])
        if callee == "array":
            instrs.append(("NEW_ARRAY", arity))
        elif callee == "index":
            instrs.append(("INDEX",))
        elif callee == "ok":
            instrs.append(("OK",))
        elif callee == "err":
            instrs.append(("ERR",))
        elif callee == "is-ok":
            instrs.append(("IS_OK",))
        elif callee == "unwrap":
            instrs.append(("UNWRAP",))
        elif callee == "unwrap-err":
            instrs.append(("UNWRAP_ERR",))
        elif callee == "concat":
            instrs.append(("CONCAT",))
        elif callee == "strlen":
            instrs.append(("STRLEN",))
        elif callee == "str-at":
            instrs.append(("STR_AT",))
        elif callee == "str-split":
            instrs.append(("SPLIT",))
        elif callee == "str-contains":
            instrs.append(("STR_CONTAINS",))
        elif callee == "eprint":
            instrs.append(("EPRINT",))
        elif callee == "str-trim":
            instrs.append(("STR_TRIM",))
        elif callee == "lock-acquire":
            instrs.append(("LOCK_ACQUIRE",))
        elif callee == "lock-release":
            instrs.append(("LOCK_RELEASE",))
        elif callee == "write-file-atomic":
            instrs.append(("WRITE_FILE_ATOMIC",))
        elif callee == "str-lower":
            instrs.append(("STR_LOWER",))
        elif callee == "str-upper":
            instrs.append(("STR_UPPER",))
        elif callee == "str-starts-with":
            instrs.append(("STARTS_WITH",))
        elif callee == "str-ends-with":
            instrs.append(("ENDS_WITH",))
        elif callee == "to-string":
            instrs.append(("TO_STR",))
        elif callee == "parse-int":
            instrs.append(("PARSE_INT",))
        elif callee == "parse-float":
            instrs.append(("PARSE_FLOAT",))
        elif callee == "to-int":
            instrs.append(("TO_INT",))
        elif callee == "to-float":
            instrs.append(("TO_FLOAT",))
        elif callee == "to-bytes":
            instrs.append(("TO_BYTES",))
        elif callee == "bytes-to-string":
            instrs.append(("BYTES_TO_STRING",))
        elif callee == "push":
            instrs.append(("PUSH_ARR",))
        elif callee == "arr-set":
            instrs.append(("ARR_SET",))
        elif callee == "arr-len":
            instrs.append(("ARR_LEN",))
        elif callee == "map":
            instrs.append(("NEW_MAP", arity))
        elif callee == "to-bool":
            instrs.append(("TO_BOOL",))
        elif callee == "gt":
            instrs.append(("GT",))
        elif callee == "sort":
            instrs.append(("SORT",))
        elif callee in PRIM_OPS:
            instrs.append((PRIM_OPS[callee],))
        elif callee == "ffi-call":
            # 第一个参数是函数句柄，其余才是调用实参
            instrs.append(("FFI_CALL", max(0, arity - 1)))
        elif callee == "map-get":
            instrs.append(("MAP_GET",))
        elif callee == "map-set":
            instrs.append(("MAP_SET",))
        elif callee == "map-has":
            instrs.append(("MAP_HAS",))
        elif callee == "map-keys":
            instrs.append(("MAP_KEYS",))
        elif callee == "str-compare":
            instrs.append(("STR_COMPARE",))
        elif callee == "arr-contains":
            instrs.append(("ARR_CONTAINS",))
        elif callee == "read-line":
            instrs.append(("READ_LINE",))
        elif callee == "read-file":
            instrs.append(("READ_FILE",))
        elif callee == "write-file":
            instrs.append(("WRITE_FILE",))
        elif callee == "list-dir":
            instrs.append(("LIST_DIR",))
        elif callee == "list-dir-recursive":
            instrs.append(("LIST_DIR_REC",))
        elif callee == "remove-file":
            instrs.append(("REMOVE_FILE",))
        elif callee == "append-file":
            instrs.append(("APPEND_FILE",))
        elif callee == "exec":
            instrs.append(("EXEC",))
        elif callee == "get-env":
            instrs.append(("GET_ENV",))
        elif callee == "mkdir":
            instrs.append(("MKDIR",))
        elif callee == "mkdir-p":
            instrs.append(("MKDIR_P",))
        elif callee == "rmdir":
            instrs.append(("RMDIR",))
        elif callee == "copy":
            instrs.append(("COPY",))
        elif callee == "symlink":
            instrs.append(("SYMLINK",))
        elif callee == "file-mtime":
            instrs.append(("FILE_MTIME",))
        elif callee == "fmt-float":
            instrs.append(("FMT_FLOAT",))
        elif callee == "read-text-lossy":
            instrs.append(("READ_TEXT_LOSSY",))
        elif callee == "sort-strings":
            instrs.append(("SORT_STRINGS",))
        elif callee == "json-dumps":
            instrs.append(("JSON_DUMPS",))
        elif callee == "json-dumps-indent":
            instrs.append(("JSON_DUMPS_INDENT",))
        elif callee == "is-file":
            instrs.append(("IS_FILE",))
        elif callee == "re-find-positions":
            instrs.append(("RE_FIND_POSITIONS",))
        elif callee == "file-size":
            instrs.append(("FILE_SIZE",))
        elif callee == "realpath":
            instrs.append(("REALPATH",))
        elif callee == "exists":
            instrs.append(("EXISTS",))
        elif callee == "is-dir":
            instrs.append(("IS_DIR",))
        elif callee == "fmt-float":
            instrs.append(("FMT_FLOAT",))
        elif callee == "read-text-lossy":
            instrs.append(("READ_TEXT_LOSSY",))
        elif callee == "sort-strings":
            instrs.append(("SORT_STRINGS",))
        elif callee == "json-dumps":
            instrs.append(("JSON_DUMPS",))
        elif callee == "json-dumps-indent":
            instrs.append(("JSON_DUMPS_INDENT",))
        elif callee == "is-file":
            instrs.append(("IS_FILE",))
        elif callee == "cwd":
            instrs.append(("CWD",))
        elif callee == "path-join":
            instrs.append(("PATH_JOIN",))
        elif callee == "basename":
            instrs.append(("BASENAME",))
        elif callee == "dirname":
            instrs.append(("DIRNAME",))
        elif callee == "sha256":
            instrs.append(("SHA256",))
        elif callee == "read-lines":
            instrs.append(("READ_LINES",))
        elif callee == "read-file-bytes":
            instrs.append(("READ_FILE_BYTES",))
        elif callee == "write-file-bytes":
            instrs.append(("WRITE_FILE_BYTES",))
        elif callee == "sha256-file":
            instrs.append(("SHA256_FILE",))
        elif callee == "bytes-from-string":
            instrs.append(("BYTES_FROM_STRING",))
        elif callee == "bytes-len":
            instrs.append(("BYTES_LEN",))
        elif callee == "bytes-slice":
            instrs.append(("BYTES_SLICE",))
        elif callee == "bytes-at":
            instrs.append(("BYTES_AT",))
        elif callee == "bytes-concat":
            instrs.append(("BYTES_CONCAT",))
        elif callee == "open-read":
            instrs.append(("OPEN_READ",))
        elif callee == "reader-next":
            instrs.append(("READER_NEXT",))
        elif callee == "reader-close":
            instrs.append(("READER_CLOSE",))
        elif callee == "reader-line-limit":
            instrs.append(("READER_LINE_LIMIT",))
        elif callee == "open-read-bytes":
            instrs.append(("OPEN_READ_BYTES",))
        elif callee == "binreader-chunk":
            instrs.append(("BINREADER_CHUNK",))
        elif callee == "binreader-close":
            instrs.append(("BINREADER_CLOSE",))
        elif callee == "now":
            instrs.append(("NOW",))
        elif callee == "clock-set":
            instrs.append(("CLOCK_SET",))
        elif callee == "clock-advance":
            instrs.append(("CLOCK_ADVANCE",))
        elif callee == "sleep-ms":
            instrs.append(("SLEEP_MS",))
        elif callee == "http-get":
            instrs.append(("HTTP_GET", arity))
        elif callee == "json-parse":
            instrs.append(("JSON_PARSE",))
        elif callee == "yaml-frontmatter":
            instrs.append(("YAML_FRONTMATTER",))
        elif callee == "yaml-docs":
            instrs.append(("YAML_DOCS",))
        elif callee == "json-stringify":
            instrs.append(("JSON_STRINGIFY",))
        elif callee == "re-match":
            instrs.append(("RE_MATCH",))
        elif callee == "re-find-all":
            instrs.append(("RE_FIND_ALL",))
        elif callee == "re-replace":
            instrs.append(("RE_REPLACE",))
        elif callee in self.structs:
            instrs.append(("NEW_STRUCT", callee, arity))
        elif callee in self.variant_owner:
            instrs.append(("NEW_VARIANT", self.variant_owner[callee], callee, arity))
        else:
            if callee in self.local_names and callee not in self.fn_names:
                # (f x) 直呼：名字不是原语/算子/顶层函数/struct，就当局部函数值调
                instrs.insert(0, ("LOAD", callee))
                instrs.append(("CALL_VALUE", arity))
            else:
                instrs.append(("CALL", callee, arity))
        return instrs


def codegen(ast: dict[str, Any]) -> dict[str, Any]:
    return Codegen(ast).gen()
