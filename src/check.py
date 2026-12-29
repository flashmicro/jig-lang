"""v0.1 编译器第二层：签名检查 + 事实 dump。

输入第一层 AST，输出：
- diagnostics：结构化诊断（类型/未定义/字段/分支/签名）
- facts：签名表、结构体表、调用关系、位置信息（对应设计稿 dump schema）

类型集合：int / bool / unit / struct 名。
内置算子：+ - * : (int,int)->int；eq lt : (int,int)->bool。
"""

from __future__ import annotations

from typing import Any

from dump import SCHEMA_NAME, SCHEMA_VERSION
from errors import catalog as runtime_error_catalog, diagnostic_catalog


BUILTIN_OPS: dict[str, dict[str, Any]] = {
    "+": {"params": ["num", "num"], "returns": "num"},
    "-": {"params": ["num", "num"], "returns": "num"},
    "*": {"params": ["num", "num"], "returns": "num"},
    "div": {"params": ["num", "num"], "returns": "num"},
    "mod": {"params": ["int", "int"], "returns": "int"},
    "eq": {"params": ["any", "any"], "returns": "bool"},
    "ne": {"params": ["any", "any"], "returns": "bool"},
    "lt": {"params": ["num", "num"], "returns": "bool"},
    "le": {"params": ["num", "num"], "returns": "bool"},
    "ge": {"params": ["num", "num"], "returns": "bool"},
    "not": {"params": ["bool"], "returns": "bool"},
    # v0.32：大于（与 lt 同族，省掉 (lt b a) 反写的可读性税）
    "gt": {"params": ["num", "num"], "returns": "bool"},
}

# 内置无类型标注的原语/测试原语，按已知签名处理
KNOWN_PRIMS: dict[str, dict[str, Any]] = {
    "sqlite-open": {"params": ["string"], "returns": "result<int,string>"},
    "sqlite-exec": {"params": ["int", "string"], "returns": "result<int,string>"},
    "sqlite-query": {"params": ["int", "string"], "returns": "result<array<map>,string>"},
    "sqlite-close": {"params": ["int"], "returns": "result<unit,string>"},
    "zip-list": {"params": ["string"], "returns": "result<array<string>,string>"},
    "zip-read": {"params": ["string", "string"], "returns": "result<bytes,string>"},
    "zip-create": {"params": ["string", "map"], "returns": "result<unit,string>"},
    "tar-list": {"params": ["string"], "returns": "result<array<string>,string>"},
    "tar-read": {"params": ["string", "string"], "returns": "result<bytes,string>"},
    "tar-create": {"params": ["string", "map"], "returns": "result<unit,string>"},
    "sha1": {"params": ["any"], "returns": "string"},
    "sha512": {"params": ["any"], "returns": "string"},
    "hmac-sha256": {"params": ["any", "any"], "returns": "string"},
    "arg-parse": {"params": ["map"], "returns": "result<map,string>"},
    "log": {"params": ["string", "any"], "returns": "unit"},
    "rand-seed": {"params": ["int"], "returns": "unit"},
    "rand-int": {"params": ["int", "int"], "returns": "int"},
    "rand-float": {"params": [], "returns": "float"},
    "csv-parse-line": {"params": ["string"], "returns": "array<string>"},
    "csv-escape": {"params": ["string"], "returns": "string"},
    "gzip-compress": {"params": ["any"], "returns": "bytes"},
    "gzip-decompress": {"params": ["bytes"], "returns": "result<bytes,string>"},
    "base64-encode": {"params": ["any"], "returns": "string"},
    "base64-decode": {"params": ["string"], "returns": "result<bytes,string>"},
    "md5": {"params": ["any"], "returns": "string"},
    "date-format": {"params": ["num", "string"], "returns": "string"},
    "date-parse": {"params": ["string", "string"], "returns": "result<num,string>"},
    # any 为通配参数，匹配任意类型
    "print": {"params": ["any"], "returns": "unit"},
    # 写一行到 stderr（与 print 同构；移植要复刻 argparse / SystemExit 的错误行时必备）
    "eprint": {"params": ["any"], "returns": "unit"},
    "assert-eq": {"params": ["any", "any"], "returns": "unit"},
    "argv": {"params": ["int"], "returns": "string"},
    # 参数个数：等价 C 的 argc（不含程序名，与 argv 的口径一致），用来做越界保护
    "argc": {"params": [], "returns": "int"},
    "concat": {"params": ["string", "string"], "returns": "string"},
    "strlen": {"params": ["string"], "returns": "int"},
    "str-at": {"params": ["string", "int"], "returns": "string"},
    "str-split": {"params": ["string", "string"], "returns": "array<string>"},
    "str-contains": {"params": ["string", "string"], "returns": "bool"},
    "str-trim": {"params": ["string"], "returns": "string"},
    # 大小写转换（Python str.lower/upper 语义，Unicode 感知；不做 locale 处理）
    "str-lower": {"params": ["string"], "returns": "string"},
    "str-upper": {"params": ["string"], "returns": "string"},
    "str-starts-with": {"params": ["string", "string"], "returns": "bool"},
    "str-ends-with": {"params": ["string", "string"], "returns": "bool"},
    "to-string": {"params": ["any"], "returns": "string"},
    # v0.32：any→bool 收窄。bool 原样；num 非零为真；string 非空为真；unit 为假；其它容器恒真
    "to-bool": {"params": ["any"], "returns": "bool"},
    "parse-int": {"params": ["string"], "returns": "result<int,string>"},
    "parse-float": {"params": ["string"], "returns": "result<float,string>"},
    "to-float": {"params": ["num"], "returns": "float"},
    # any→bytes 收窄：bytes 原样，其它抛运行时错误（map/数组取出后回来用）
    "to-bytes": {"params": ["any"], "returns": "bytes"},
    # bytes→string：UTF-8 解码，非 UTF-8 抛运行时错误（bytes-from-string 的逆）
    "bytes-to-string": {"params": ["bytes"], "returns": "string"},
    # 收窄 any→int：int 原样、float 向零截断、bool 转 0/1；其它类型抛运行时错误
    "to-int": {"params": ["any"], "returns": "int"},
    "push": {"params": ["any", "any"], "returns": "unit"},
    "arr-set": {"params": ["any", "int", "any"], "returns": "unit"},
    "arr-len": {"params": ["any"], "returns": "int"},
    "map": {"params": [], "returns": "map"},
    "map-get": {"params": ["any", "any"], "returns": "any"},
    "map-set": {"params": ["any", "any", "any"], "returns": "unit"},
    "map-has": {"params": ["any", "any"], "returns": "bool"},
    # 字典键枚举（插入序）；值侧可用 map-get 组合出来，故不单列 map-values
    "map-keys": {"params": ["any"], "returns": "array<string>"},
    # 字符串字面比较：-1 / 0 / 1（按码位字典序），std 库排序依赖它
    "str-compare": {"params": ["string", "string"], "returns": "int"},
    "arr-contains": {"params": ["any", "any"], "returns": "bool"},
    "read-line": {"params": [], "returns": "result<string,string>"},
    "read-file": {"params": ["string"], "returns": "result<string,string>"},
    "write-file": {"params": ["string", "string"], "returns": "result<unit,string>"},
    "list-dir": {"params": ["string"], "returns": "result<array<string>,string>"},
    # 递归遍历：返回相对路径（以 / 分隔、字典序），目录以 / 结尾；不跟随符号链接
    "list-dir-recursive": {"params": ["string"], "returns": "result<array<string>,string>"},
    "remove-file": {"params": ["string"], "returns": "result<unit,string>"},
    "append-file": {"params": ["string", "string"], "returns": "result<unit,string>"},
    "exec": {"params": ["array<string>"], "returns": "result<map,string>"},
    "get-env": {"params": ["string"], "returns": "result<string,string>"},
    "mkdir": {"params": ["string"], "returns": "result<unit,string>"},
    "mkdir-p": {"params": ["string"], "returns": "result<unit,string>"},
    "rmdir": {"params": ["string"], "returns": "result<unit,string>"},
    "copy": {"params": ["string", "string"], "returns": "result<unit,string>"},
    "symlink": {"params": ["string", "string"], "returns": "result<unit,string>"},
    # 独占文件锁：句柄是整数 id，进程退出即释放（不要用 exec 拿锁，子进程退出会立刻放锁）
    "lock-acquire": {"params": ["string"], "returns": "result<int,string>"},
    "lock-release": {"params": ["int"], "returns": "unit"},
    # 原子写：同目录临时文件 → fsync → 继承原权限 → rename → fsync 目录；断电不留半个文件
    "write-file-atomic": {"params": ["string", "string"], "returns": "result<unit,string>"},
    # v0.30：文件 mtime（Unix 秒，带小数，等价 os.stat().st_mtime）
    "file-mtime": {"params": ["string"], "returns": "result<float,string>"},
    # v0.30：定点小数格式化（等价 Python f"{x:.Nf}"，含 half-even 舍入）
    "fmt-float": {"params": ["float", "int"], "returns": "string"},
    # v0.30：读文本，非法字节按 ignore 丢弃（等价 read_bytes().decode("utf-8", errors="ignore")，保留 CR）
    "read-text-lossy": {"params": ["string"], "returns": "result<string,string>"},
    # v0.30：字符串数组升序（等价 sorted()，按码位比较）
    "sort-strings": {"params": ["array<string>"], "returns": "array<string>"},
    # v0.30：JSON 序列化（等价 json.dumps(v, ensure_ascii=False[, indent=n])）
    "json-dumps": {"params": ["any"], "returns": "string"},
    "json-dumps-indent": {"params": ["any", "int"], "returns": "string"},
    # v0.30：是否为普通文件（等价 os.path.isfile，跟随符号链接）
    "is-file": {"params": ["string"], "returns": "bool"},
    # v0.30：正则全部命中的起始偏移（等价 re.finditer 的 m.start()）
    "re-find-positions": {"params": ["string", "string"], "returns": "result<array<int>,string>"},
    # v0.30：文件字节数（等价 os.stat().st_size，跟随符号链接）
    "file-size": {"params": ["string"], "returns": "result<int,string>"},
    # v0.30：符号链接与 .. 归一化到真实绝对路径（等价 os.path.realpath）
    "realpath": {"params": ["string"], "returns": "result<string,string>"},
    "exists": {"params": ["string"], "returns": "bool"},
    "is-dir": {"params": ["string"], "returns": "bool"},
    "is-file": {"params": ["string"], "returns": "bool"},
    "cwd": {"params": [], "returns": "string"},
    "path-join": {"params": ["array<string>"], "returns": "string"},
    "basename": {"params": ["string"], "returns": "string"},
    "dirname": {"params": ["string"], "returns": "string"},
    "sha256": {"params": ["any"], "returns": "string"},
    # 墙钟时间（秒，带小数）；sleep-ms 单位写在名字里，避免秒/毫秒的经典歧义
    # 二进制通道：bytes 是独立值类型，不与 string 隐式互转（读文本用 read-file，读任意字节用它）
    # 按行读：返回行数组（去掉行尾 \n，末尾空行不产生空串）；仍是全量进内存，不是游标
    "read-lines": {"params": ["string"], "returns": "result<array<string>,string>"},
    "read-file-bytes": {"params": ["string"], "returns": "result<bytes,string>"},
    "write-file-bytes": {"params": ["string", "bytes"], "returns": "result<unit,string>"},
    # 整文件摘要（对文件字节直接算，不必先读成字符串，二进制也能算）
    "sha256-file": {"params": ["string"], "returns": "result<string,string>"},
    "bytes-from-string": {"params": ["string"], "returns": "bytes"},
    "bytes-len": {"params": ["bytes"], "returns": "int"},
    # 切片两端钳制到 [0, len]（与标准库越界钳制约定一致），返回新 bytes
    "bytes-slice": {"params": ["bytes", "int", "int"], "returns": "bytes"},
    # 单字节取值给 0~255 的 int（与 str-at 一致：越界抛错，不做钳制）
    "bytes-at": {"params": ["bytes", "int"], "returns": "int"},
    "bytes-concat": {"params": ["bytes", "bytes"], "returns": "bytes"},
    # 游标式流读：句柄只暴露整数 id，真文件对象留在 VM；next 走 err("eof") 表示读完（与 read-line 同口径）
    "open-read": {"params": ["string"], "returns": "result<reader,string>"},
    "reader-next": {"params": ["reader"], "returns": "result<string,string>"},
    "reader-close": {"params": ["reader"], "returns": "unit"},
    # 单行上限（1 MiB）：超长的行整行跳过并走 err，游标停在下一行行首
    "reader-line-limit": {"params": [], "returns": "int"},
    # 流式二进制读：按块读，别再说"读大文件只能整读"
    "open-read-bytes": {"params": ["string"], "returns": "result<binreader,string>"},
    "binreader-chunk": {"params": ["binreader", "int"], "returns": "result<bytes,string>"},
    "binreader-close": {"params": ["binreader"], "returns": "unit"},
    "now": {"params": [], "returns": "float"},
    # 确定性环境：clock-set 注入虚拟时钟秒数；clock-advance 推进虚拟时钟毫秒
    "clock-set": {"params": ["float"], "returns": "unit"},
    "clock-advance": {"params": ["int"], "returns": "unit"},
    "sleep-ms": {"params": ["int"], "returns": "unit"},
    # 位运算：int 上的按位与/或/异或、左移、算术右移（序列化/校验和必需）
    "band": {"params": ["int", "int"], "returns": "int"},
    "bor": {"params": ["int", "int"], "returns": "int"},
    "bxor": {"params": ["int", "int"], "returns": "int"},
    "shl": {"params": ["int", "int"], "returns": "int"},
    "shr": {"params": ["int", "int"], "returns": "int"},
    # 1 参 = 仅 URL；2 参 = URL + 请求头 map（http-get 在 check 里单列，可变形参个数）
    # JSON 反序列化：object→map、array→array、null→unit，失败走 err(带行列)
    "json-parse": {"params": ["string"], "returns": "result<any,string>"},
    # 正则：pattern 在前、text 在后；先编译后匹配，编译/执行错误走 err
    "re-match": {"params": ["string", "string"], "returns": "result<array<string>,string>"},
    "re-find-all": {"params": ["string", "string"],
                    "returns": "result<array<array<string>>,string>"},
    "re-replace": {"params": ["string", "string", "string"], "returns": "result<string,string>"},
    # YAML frontmatter：取文首 --- 之间的字段，返回 {fields: map, body: string}
    "yaml-frontmatter": {"params": ["string"], "returns": "result<map,string>"},
    # 多文档 YAML 流：按 --- / ... 切分，逐文档解析成 array（锚点不跨文档）
    "yaml-docs": {"params": ["string"], "returns": "result<array<any>,string>"},
    # JSON 序列化：紧凑格式、ensure_ascii=false；NaN/Infinity 与循环引用走 err
    "json-stringify": {"params": ["any"], "returns": "result<string,string>"},
    # ---- v0.32：系统能力（句柄只暴露整数 id，类型侧统一 any 放行，运行期校验）----
    "mmap-open": {"params": ["string"], "returns": "result<any,string>"},
    "mmap-len": {"params": ["any"], "returns": "int"},
    "mmap-close": {"params": ["any"], "returns": "unit"},
    # 零拷贝视图：view-open 在 mmap 上开窗，view-slice 再开子窗，全程不复制字节
    "view-open": {"params": ["any", "int", "int"], "returns": "result<any,string>"},
    "view-len": {"params": ["any"], "returns": "int"},
    "view-slice": {"params": ["any", "int", "int"], "returns": "any"},
    "view-at": {"params": ["any", "int"], "returns": "int"},
    "view-bytes": {"params": ["any"], "returns": "bytes"},
    # socket：阻塞式，握手超时 5s，可用 sock-set-timeout 改收发超时
    "sock-connect": {"params": ["string", "int"], "returns": "result<any,string>"},
    "sock-listen": {"params": ["string", "int"], "returns": "result<any,string>"},
    "sock-accept": {"params": ["any"], "returns": "result<any,string>"},
    "sock-send": {"params": ["any", "any"], "returns": "result<int,string>"},
    "sock-recv": {"params": ["any", "int"], "returns": "result<bytes,string>"},
    "http-serve-once": {"params": ["int", "string"], "returns": "result<map,string>"},
    "http-serve": {"params": ["int", "string", "int"], "returns": "result<int,string>"},
    "hex-decode": {"params": ["string"], "returns": "result<bytes,string>"},
    "sqlite-exec-params": {"params": ["int", "string", "array<any>"], "returns": "result<int,string>"},
    "sqlite-query-params": {"params": ["int", "string", "array<any>"], "returns": "result<array<map>,string>"},
    "sock-close": {"params": ["any"], "returns": "unit"},
    "sock-set-timeout": {"params": ["any", "int"], "returns": "unit"},
    # 通道与线程：chan cap<=0 为无界；thread-spawn 在新 VM 里跑具名函数，join 取返回值
    "chan": {"params": ["int"], "returns": "any"},
    "chan-send": {"params": ["any", "any"], "returns": "result<unit,string>"},
    "chan-recv": {"params": ["any"], "returns": "result<any,string>"},
    "chan-close": {"params": ["any"], "returns": "unit"},
    "thread-spawn": {"params": ["string", "array<any>"], "returns": "result<any,string>"},
    "thread-join": {"params": ["any"], "returns": "result<any,string>"},
    # ---- v0.32：FFI（ctypes）。类型串：int / long / double / str / ptr / void ----
    "ffi-open": {"params": ["string"], "returns": "result<any,string>"},
    "ffi-close": {"params": ["any"], "returns": "unit"},
    "ffi-sym": {"params": ["any", "string", "string", "array<any>"], "returns": "result<any,string>"},
    "ffi-buf": {"params": ["int"], "returns": "any"},
    "buf-len": {"params": ["any"], "returns": "int"},
    "buf-addr": {"params": ["any"], "returns": "int"},
    "buf-write": {"params": ["any", "int", "any"], "returns": "unit"},
    "buf-read": {"params": ["any", "int", "int"], "returns": "bytes"},
    "buf-write-int": {"params": ["any", "int", "int"], "returns": "unit"},
    "buf-read-int": {"params": ["any", "int", "int"], "returns": "int"},
}


# -- 能力声明（needs） -----------------------------------------------------
# 副作用原语按能力分档；纯计算/输出类不进表。模块顶部 `(needs cap ...)`
# 显式声明所需能力，签名检查阶段扫描调用，用到未声明能力即编译期诊断。
# 设计取向：不引入效果类型系统，只做"声明 vs 调用"的静态比对（最小可判定）。
CAPABILITIES: dict[str, str] = {
    # 只读文件 / 目录遍历
    "read-file": "fs-read", "read-lines": "fs-read", "read-text-lossy": "fs-read",
    "read-file-bytes": "fs-read", "read-line": "fs-read", "read-file-bytes": "fs-read",
    "open-read": "fs-read", "reader-next": "fs-read", "reader-close": "fs-read",
    "open-read-bytes": "fs-read", "binreader-chunk": "fs-read", "binreader-close": "fs-read",
    "list-dir": "fs-read", "list-dir-recursive": "fs-read", "exists": "fs-read",
    "is-dir": "fs-read", "is-file": "fs-read", "file-mtime": "fs-read",
    "file-size": "fs-read", "realpath": "fs-read", "cwd": "fs-read",
    "basename": "fs-read", "dirname": "fs-read", "path-join": "fs-read",
    "sha256-file": "fs-read",
    # 写 / 删 / 改文件
    "write-file": "fs-write", "write-file-atomic": "fs-write", "append-file": "fs-write",
    "write-file-bytes": "fs-write", "mkdir": "fs-write", "mkdir-p": "fs-write",
    "rmdir": "fs-write", "copy": "fs-write", "symlink": "fs-write",
    "remove-file": "fs-write", "lock-acquire": "fs-write", "lock-release": "fs-write",
    # 子进程
    "exec": "process",
    # 环境变量
    "get-env": "env",
    # 网络
    "http-get": "net", "sock-connect": "net", "sock-listen": "net",
    "sock-accept": "net", "sock-send": "net", "sock-recv": "net", "sock-close": "net",
    "sock-set-timeout": "net", "http-serve-once": "net", "http-serve": "net",
    # 线程 / 通道（并发副作用）
    "thread-spawn": "thread", "thread-join": "thread", "chan": "thread",
    "chan-send": "thread", "chan-recv": "thread", "chan-close": "thread",
    # FFI（任意原生代码执行，最高危）
    "ffi-open": "ffi", "ffi-close": "ffi", "ffi-sym": "ffi",
    "ffi-buf": "ffi", "buf-len": "ffi", "buf-addr": "ffi", "buf-write": "ffi",
    "buf-read": "ffi", "buf-write-int": "ffi", "buf-read-int": "ffi",
    # 持久化存储
    "sqlite-open": "storage", "sqlite-exec": "storage", "sqlite-query": "storage",
    "sqlite-close": "storage", "sqlite-exec-params": "storage", "sqlite-query-params": "storage",
}

# 能力档位的展示顺序与说明，供诊断 suggestion 与 facts 输出。
CAPABILITY_INFO: dict[str, str] = {
    "fs-read": "只读文件 / 目录遍历",
    "fs-write": "写 / 删 / 改文件与目录",
    "process": "启动子进程 exec",
    "env": "读取环境变量",
    "net": "网络访问（HTTP / socket）",
    "thread": "线程与通道并发",
    "storage": "sqlite 持久化存储",
    "ffi": "原生 FFI 调用（高危）",
}


class Checker:
    def __init__(self, ast: dict[str, Any]):
        self.ast = ast
        self.diagnostics: list[dict[str, Any]] = []
        self.fns: dict[str, dict[str, Any]] = {}
        self.structs: dict[str, dict[str, Any]] = {}
        self.enums: dict[str, dict[str, Any]] = {}
        self.variant_owner: dict[str, str] = {}
        self.calls: list[dict[str, Any]] = []
        self.exports: set[str] = set()
        self.locals: dict[str, str] = {}
        # lambda 作用域跟踪：depth>0 时禁止引用外层局部变量（闭包未实现）
        self.lambda_depth = 0
        self.outer_names: set[str] = set()
        # 能力声明：模块顶部 `(needs cap ...)` 登记；used_caps 记录实际调用到的能力
        self.declared_caps: set[str] = set()
        self.declare_loc: dict[str, list[int]] = {}
        self.used_caps: dict[str, list[Any]] = {}
        self.unknown_needs: list[dict[str, Any]] = []

    # -- 诊断辅助 -----------------------------------------------------------

    def diag(self, code: str, loc: list[int], message: str,
             expected: str | None = None, found: str | None = None,
             related: list[dict[str, Any]] | None = None,
             suggestion: str | None = None) -> None:
        d: dict[str, Any] = {"code": code, "loc": {"start": loc[0], "end": loc[1]}, "message": message}
        if expected is not None:
            d["expected"] = expected
        if found is not None:
            d["found"] = found
        if related:
            d["related"] = related
        if suggestion is not None:
            d["suggestion"] = suggestion
        self.diagnostics.append(d)

    # -- 入口 ---------------------------------------------------------------

    def check(self) -> dict[str, Any]:
        for item in self.ast["items"]:
            if item["kind"] == "needs":
                self.register_needs(item)
        for item in self.ast["items"]:
            if item["kind"] == "struct":
                self.register_struct(item)
            elif item["kind"] == "enum":
                self.register_enum(item)
        for item in self.ast["items"]:
            if item["kind"] == "fn":
                self.register_fn(item)
            elif item["kind"] == "export":
                self.exports.add(item["name"])
        for item in self.ast["items"]:
            if item["kind"] == "fn":
                self.check_fn(item)
            elif item["kind"] == "test":
                self.check_test(item)
        self.check_capabilities()
        return self.facts()

    def register_needs(self, node: dict[str, Any]) -> None:
        for cap in node["caps"]:
            if cap not in CAPABILITY_INFO:
                self.unknown_needs.append({"loc": node["loc"], "cap": cap})
                self.diag("E_CAPABILITY", node["loc"], f"未知能力名: {cap}",
                          suggestion="可选能力: " + ", ".join(sorted(CAPABILITY_INFO)))
                continue
            self.declared_caps.add(cap)
            self.declare_loc.setdefault(cap, node["loc"])

    def check_capabilities(self) -> None:
        """比对实际调用到的能力与模块声明；用到未声明能力即编译期诊断。"""
        for cap, locs in self.used_caps.items():
            if cap not in self.declared_caps:
                loc = locs[0]
                declared = sorted(self.declared_caps)
                decl_note = f"模块已声明: {', '.join(declared)}" if declared else "模块未声明任何能力"
                self.diag(
                    "E_CAPABILITY", loc,
                    f"使用了未声明的能力 {cap}（{CAPABILITY_INFO.get(cap, '')}）",
                    related=[{"loc": {"start": 0, "end": 0}, "note": decl_note}],
                    suggestion=f"在模块顶部增加 (needs {cap})；"
                               f"同一能力的其它调用点一并纳入。可选能力: "
                               + ", ".join(sorted(CAPABILITY_INFO)),
                )

    def register_struct(self, node: dict[str, Any]) -> None:
        if node["name"] in self.enums:
            self.diag("E_SIGNATURE", node["loc"], f"结构体名与枚举冲突: {node['name']}")
        fields: dict[str, str] = {}
        for f in node["fields"]:
            if f["type"]["name"] == "?":
                self.diag("E_FIELD_MISSING", f["loc"], f"字段 {f['name']} 缺少类型标注")
            fields[f["name"]] = f["type"]["name"]
        self.structs[node["name"]] = {"fields": fields, "loc": node["loc"],
                                      "source": node.get("source")}

    def register_enum(self, node: dict[str, Any]) -> None:
        name = node["name"]
        if name in self.structs:
            self.diag("E_SIGNATURE", node["loc"], f"枚举名与结构体冲突: {name}")
        variants: dict[str, dict[str, Any]] = {}
        seen: set[str] = set()
        for v in node["variants"]:
            if v["name"] in seen:
                self.diag("E_SIGNATURE", v["loc"], f"枚举 {name} 变体重复: {v['name']}")
                continue
            if v["name"] in self.variant_owner:
                self.diag("E_SIGNATURE", v["loc"],
                          f"变体名 {v['name']} 已属于 {self.variant_owner[v['name']]}")
                continue
            fields = [{"name": f["name"], "type": f["type"]["name"]}
                      for f in v["fields"]]
            for f in v["fields"]:
                if f["type"]["name"] == "?":
                    self.diag("E_SIGNATURE", f["loc"],
                              f"变体 {name}.{v['name']} 载荷字段 {f['name']} 缺少类型标注")
            seen.add(v["name"])
            variants[v["name"]] = {"fields": fields, "loc": v["loc"]}
            self.variant_owner[v["name"]] = name
        self.enums[name] = {"variants": variants, "loc": node["loc"],
                            "source": node.get("source")}

    def register_fn(self, node: dict[str, Any]) -> None:
        params = [p["type"]["name"] for p in node["params"]]
        for p in node["params"]:
            if p["type"]["name"] == "?":
                self.diag("E_SIGNATURE", p["loc"], f"参数 {p['name']} 缺少类型标注")
        self.fns[node["name"]] = {
            "params": params,
            "returns": node["returns"]["name"],
            "tparams": node.get("tparams", []),
            "loc": node["loc"],
            "source": node.get("source"),
        }

    # -- 函数 / 测试 --------------------------------------------------------

    def check_fn(self, node: dict[str, Any]) -> None:
        self.current_fn = node["name"]
        self.locals = {}
        self.lambda_depth = 0
        self.outer_names = set()
        for p in node["params"]:
            self.locals[p["name"]] = p["type"]["name"]
        body_type = self.check_block(node["body"])
        ret = node["returns"]["name"]
        if not self.compat(ret, body_type):
            self.diag("E_TYPE_MISMATCH", node["body"]["loc"],
                      "函数返回类型不匹配", expected=ret, found=body_type,
                      related=[{"loc": {"start": node["loc"][0], "end": node["loc"][1]}, "note": f"定义 {node['name']}"}])

    def check_test(self, node: dict[str, Any]) -> None:
        self.locals = {}
        self.check_block(node["body"])

    def check_block(self, node: dict[str, Any]) -> str:
        last = "unit"
        for stmt in node["stmts"]:
            last = self.check_expr(stmt)
        return last

    def check_block_node(self, node: dict[str, Any]) -> str:
        return self.check_block(node)

    def check_pattern(self, pat: dict[str, Any], vt: str) -> None:
        kind = pat["kind"]
        if kind == "ident":
            self.locals[pat["name"]] = vt
            return
        if kind == "array":
            if not vt.startswith("array<"):
                self.diag("E_TYPE_MISMATCH", pat["loc"], "数组解构要求数组值",
                          expected="array<_>", found=vt)
                elem = "_"
            else:
                elem = vt[len("array<"):-1]
            for v in pat["vars"]:
                self.locals[v] = elem
            return
        if kind == "struct":
            if vt not in self.structs:
                self.diag("E_TYPE_MISMATCH", pat["loc"], "结构体解构要求结构体值",
                          expected=pat["name"], found=vt)
                for v in pat["vars"]:
                    self.locals[v] = "_"
                return
            fields = list(self.structs[vt]["fields"].values())
            if len(pat["vars"]) != len(fields):
                self.diag("E_TYPE_MISMATCH", pat["loc"],
                          f"解构字段数不符: 期望 {len(fields)}, 得到 {len(pat['vars'])}",
                          expected=str(len(fields)), found=str(len(pat["vars"])))
            for v, f in zip(pat["vars"], fields):
                self.locals[v] = f

    # -- 表达式 -------------------------------------------------------------

    def check_expr(self, node: dict[str, Any]) -> str:
        kind = node["kind"]
        if kind == "literal":
            return {"int": "int", "float": "float", "bool": "bool", "unit": "unit", "string": "string"}[node["literal"]]
        if kind == "ident-ref":
            name = node["name"]
            if name in self.locals:
                return self.locals[name]
            if name in self.structs:
                return name
            if name in self.fns:
                sig = self.fns[name]
                if sig["tparams"]:
                    return "func"
                return "func<" + ",".join(sig["params"]) + ">->" + sig["returns"]
            # 裸标识符引用未定义局部变量（调用场景由 call 处理）
            self.diag("E_UNDEFINED", node["loc"], f"未定义标识符: {name}",
                      related=self._candidates(name), suggestion=self._candidate(name))
            return "unit"
        if kind == "block":
            return self.check_block(node)
        if kind == "let":
            v = node["value"]
            pat = node["pattern"]
            if pat["kind"] == "ident" and v["kind"] == "lambda":
                # 先按显式签名登记绑定名，让 lambda 体内能引用自己（自递归）
                self.locals[pat["name"]] = (
                    "func<" + ",".join(p["type"]["name"] for p in v["params"]) + ">->"
                    + v["returns"]["name"])
            t = self.check_expr(v)
            self.check_pattern(node["pattern"], t)
            return t
        if kind == "try":
            inner_t = self.check_expr(node["expr"])
            if not self.is_result(inner_t):
                self.diag("E_TYPE_MISMATCH", node["loc"], "try 需要一个结果值",
                          expected="result<_,_>", found=inner_t)
                return "unit"
            fn_ret = self.fns.get(self.current_fn, {}).get("returns", "")
            if not self.is_result(fn_ret):
                self.diag("E_TYPE_MISMATCH", node["loc"], "try 只能用在返回 result 的函数里",
                          expected="result<_,_>", found=fn_ret,
                          related=[{"loc": {"start": 0, "end": 0}, "note": "改用 (if (is-ok r) … (err …)) 或让函数返回 result"}])
                return self.result_ok(inner_t)
            if not self.compat(self.result_err(fn_ret), self.result_err(inner_t)):
                self.diag("E_TYPE_MISMATCH", node["loc"], "try 的错误类型与函数返回类型不一致",
                          expected=self.result_err(fn_ret), found=self.result_err(inner_t))
            return self.result_ok(inner_t)
        if kind == "match":
            return self.check_match(node)
        if kind == "if":
            cond = self.check_expr(node["cond"])
            then = self.check_expr(node["then"])
            else_ = self.check_expr(node["else"])
            if cond != "bool":
                self.diag("E_TYPE_MISMATCH", node["cond"]["loc"], "if 条件必须为 bool",
                          expected="bool", found=cond)
            if not self.compat(then, else_):
                self.diag("E_BRANCH_TYPE", node["loc"], "if 两分支类型不一致",
                          expected=then, found=else_)
            return then
        if kind == "while":
            cond = self.check_expr(node["cond"])
            self.check_expr(node["body"])
            if cond != "bool":
                self.diag("E_TYPE_MISMATCH", node["cond"]["loc"], "while 条件必须为 bool",
                          expected="bool", found=cond)
            return "unit"
        if kind == "field-access":
            obj_type = self.check_expr(node["object"])
            if obj_type not in self.structs:
                self.diag("E_FIELD_MISSING", node["loc"], f"对象不是结构体: {obj_type}")
                return "unit"
            fields = self.structs[obj_type]["fields"]
            if node["field"] not in fields:
                self.diag("E_FIELD_MISSING", node["loc"],
                          f"结构体 {obj_type} 无字段 {node['field']}",
                          related=[{"loc": self.structs[obj_type]["loc"], "note": f"定义 {obj_type}"}])
                return "unit"
            return fields[node["field"]]
        if kind == "lambda":
            return self.check_lambda(node)
        if kind == "direct-call":
            return self.check_direct_call(node)
        if kind == "call":
            return self.check_call(node)
        return "unit"

    def check_match(self, node: dict[str, Any]) -> str:
        """穷尽分支匹配。被匹配值可以是 result<Ok,Err> 或某个 enum 类型。

        - result：ok / err 两分支都必须存在且不得重复，绑定变量分别窄化；
        - enum：必须覆盖该枚举的全部变体，变体无载荷、不绑定变量；
        - 各臂返回类型必须兼容，返回公共类型。
        """
        scrut_t = self.check_expr(node["expr"])
        if self.is_result(scrut_t):
            return self._check_match_result(node, scrut_t)
        if scrut_t in self.enums:
            return self._check_match_enum(node, scrut_t)
        self.diag("E_TYPE_MISMATCH", node["loc"], "match 需要匹配一个 result 或 enum 值",
                  expected="result<_,_> 或 enum 名", found=scrut_t,
                  suggestion="用 (try e) 或 if 处理非 result / 非 enum 值。")
        return "unit"

    def _check_match_result(self, node: dict[str, Any], scrut_t: str) -> str:
        ok_t = self.result_ok(scrut_t)
        err_t = self.result_err(scrut_t)

        tags = [a["kind"] for a in node["arms"]]
        missing = [t for t in ("ok", "err") if t not in tags]
        dup = {t for t in tags if tags.count(t) > 1}
        if missing:
            self.diag("E_MATCH_EXHAUSTIVE", node["loc"],
                      f"match 缺少分支: {', '.join(missing)}",
                      suggestion="result 必须同时覆盖 ok 与 err 两个分支。")
        if dup:
            self.diag("E_MATCH_EXHAUSTIVE", node["loc"],
                      f"match 分支重复: {', '.join(sorted(dup))}",
                      suggestion="每个标签在 match 中只能出现一次。")

        arm_types: list[str] = []
        for arm in node["arms"]:
            saved_locals = dict(self.locals)
            bind_t = ok_t if arm["kind"] == "ok" else err_t
            if arm["vars"]:
                self.locals[arm["vars"][0]] = bind_t
            body_t = self.check_expr(arm["body"])
            self.locals = saved_locals
            arm_types.append(body_t)

        self._check_arm_compat(node["loc"], arm_types)
        return arm_types[0] if arm_types else "unit"

    def _check_match_enum(self, node: dict[str, Any], enum_name: str) -> str:
        variants = self.enums[enum_name]["variants"]
        vnames = list(variants.keys())
        tags = [a["kind"] for a in node["arms"]]
        missing = [v for v in vnames if v not in tags]
        dup = {t for t in tags if tags.count(t) > 1}
        unknown = [t for t in tags if t not in variants]
        if missing:
            self.diag("E_MATCH_EXHAUSTIVE", node["loc"],
                      f"match 缺少 {enum_name} 分支: {', '.join(missing)}",
                      suggestion=f"枚举 {enum_name} 必须覆盖全部变体: {', '.join(vnames)}。")
        if dup:
            self.diag("E_MATCH_EXHAUSTIVE", node["loc"],
                      f"match 分支重复: {', '.join(sorted(dup))}",
                      suggestion="每个变体在 match 中只能出现一次。")

        arm_types: list[str] = []
        for arm in node["arms"]:
            if arm["kind"] in unknown:
                self.diag("E_MATCH_EXHAUSTIVE", arm["loc"],
                          f"{enum_name} 没有变体 {arm['kind']}",
                          related=[{"loc": self.enums[enum_name]["loc"],
                                    "note": f"定义 {enum_name}"}],
                          suggestion=f"合法变体: {', '.join(vnames)}。")
                body_t = self.check_expr(arm["body"])
                arm_types.append(body_t)
                continue
            field_types = [f["type"] for f in variants[arm["kind"]]["fields"]]
            saved_locals = dict(self.locals)
            if not field_types:
                if arm["vars"]:
                    self.diag("E_TYPE_MISMATCH", arm["loc"],
                              f"变体 {enum_name}.{arm['kind']} 无载荷，不能绑定变量 {', '.join(arm['vars'])}",
                              suggestion="无载荷变体臂写成 (变体名) body。")
            else:
                if not arm["vars"]:
                    self.diag("E_TYPE_MISMATCH", arm["loc"],
                              f"变体 {enum_name}.{arm['kind']} 带载荷，需要绑定 {len(field_types)} 个变量",
                              suggestion=f"写成 ({arm['kind']} " + " ".join("v" for _ in field_types)
                                         + f") body，取载荷 {', '.join(field_types)}。")
                elif len(arm["vars"]) != len(field_types):
                    self.diag("E_TYPE_MISMATCH", arm["loc"],
                              f"变体 {enum_name}.{arm['kind']} 绑定变量个数不符: "
                              f"期望 {len(field_types)}, 得到 {len(arm['vars'])}",
                              expected=str(len(field_types)), found=str(len(arm["vars"])))
                else:
                    for v, t in zip(arm["vars"], field_types):
                        self.locals[v] = t
            body_t = self.check_expr(arm["body"])
            self.locals = saved_locals
            arm_types.append(body_t)

        self._check_arm_compat(node["loc"], arm_types)
        return arm_types[0] if arm_types else "unit"

    def _check_arm_compat(self, node_loc: list[int], arm_types: list[str]) -> None:
        if len(arm_types) >= 2:
            head, *rest = arm_types
            for other in rest:
                if not self.compat(head, other):
                    self.diag("E_BRANCH_TYPE", node_loc, "match 各分支返回类型不一致",
                              expected=head, found=other,
                              suggestion="各分支应返回兼容类型，或在臂内统一转换。")
                    break


    def check_lambda(self, node: dict[str, Any]) -> str:
        """匿名函数：可捕获外层局部变量（v0.20 闭包），参数遮蔽同名外层变量；
        lambda 内部 let 不泄漏到外层（退出时恢复整个 locals）。"""
        saved_locals = dict(self.locals)
        ptypes: list[str] = []
        for p in node["params"]:
            if p["type"]["name"] == "?":
                self.diag("E_SIGNATURE", p["loc"], f"lambda 参数 {p['name']} 缺少类型标注")
            ptypes.append(p["type"]["name"])
            self.locals[p["name"]] = p["type"]["name"]
        body_type = self.check_block(node["body"])
        ret = node["returns"]["name"]
        if not self.compat(ret, body_type):
            self.diag("E_TYPE_MISMATCH", node["body"]["loc"], "lambda 返回类型不匹配",
                      expected=ret, found=body_type)
        self.locals = saved_locals
        return "func<" + ",".join(ptypes) + ">->" + ret

    def check_direct_call(self, node: dict[str, Any]) -> str:
        """((expr) args)：被调用者是一个函数值表达式。"""
        ft = self.check_expr(node["callee"])
        arg_types = [self.check_expr(a) for a in node["args"]]
        sig = self.func_sig(ft)
        if sig is None:
            if ft not in ("func", "any", "_"):
                self.diag("E_TYPE_MISMATCH", node["loc"], "被调用者不是函数值",
                          expected="func<...>->...", found=ft)
                return "unit"
            return "any"
        params, ret = sig
        self.check_args(node["loc"], "调用", params, arg_types)
        return ret

    def check_call(self, node: dict[str, Any]) -> str:
        callee = node["callee"]
        arg_types = [self.check_expr(a) for a in node["args"]]
        self.calls.append({"caller": self.current_fn, "callee": callee, "loc": node["loc"]})
        # 能力登记：副作用原语按所属能力记录调用位置，供 needs 比对。
        cap = CAPABILITIES.get(callee)
        if cap is not None:
            self.used_caps.setdefault(cap, []).append(node["loc"])

        if callee == "ok":
            if len(arg_types) != 1:
                self.diag("E_TYPE_MISMATCH", node["loc"], "ok 需要一个参数", expected="1", found=str(len(arg_types)))
                return "result<unit,_>"
            return f"result<{arg_types[0]},_>"
        if callee == "err":
            if len(arg_types) != 1:
                self.diag("E_TYPE_MISMATCH", node["loc"], "err 需要一个参数", expected="1", found=str(len(arg_types)))
                return "result<_,unit>"
            return f"result<_,{arg_types[0]}>"
        if callee == "is-ok":
            if len(arg_types) != 1 or not self.is_result(arg_types[0]):
                self.diag("E_TYPE_MISMATCH", node["loc"], "is-ok 需要一个结果值",
                          expected="result<_,_>", found=arg_types[0] if arg_types else "none")
            return "bool"
        if callee == "unwrap":
            if len(arg_types) != 1 or not self.is_result(arg_types[0]):
                self.diag("E_TYPE_MISMATCH", node["loc"], "unwrap 需要一个结果值",
                          expected="result<_,_>", found=arg_types[0] if arg_types else "none")
                return "unit"
            return self.result_ok(arg_types[0])
        if callee == "unwrap-err":
            if len(arg_types) != 1 or not self.is_result(arg_types[0]):
                self.diag("E_TYPE_MISMATCH", node["loc"], "unwrap-err 需要一个结果值",
                          expected="result<_,_>", found=arg_types[0] if arg_types else "none")
                return "unit"
            return self.result_err(arg_types[0])
        if callee == "call":
            if not arg_types:
                self.diag("E_TYPE_MISMATCH", node["loc"], "call 至少需要一个函数值参数",
                          expected=">=1", found="0")
                return "unit"
            fn_t, rest = arg_types[0], arg_types[1:]
            sig = self.func_sig(fn_t)
            if sig is None:
                if fn_t not in ("func", "any", "_"):
                    self.diag("E_TYPE_MISMATCH", node["loc"], "call 第一个参数必须是函数值",
                              expected="func<...>->...", found=fn_t)
                return "any"
            params, ret = sig
            self.check_args(node["loc"], "call", params, rest)
            return ret
        if callee == "ffi-call":
            if not arg_types:
                self.diag("E_TYPE_MISMATCH", node["loc"], "ffi-call 至少需要函数句柄",
                          expected=">=1", found="0")
            return "any"
        if callee == "map":
            if len(arg_types) % 2 != 0:
                self.diag("E_TYPE_MISMATCH", node["loc"],
                          "map 构造需要偶数个参数（键值成对）",
                          expected="2n", found=str(len(arg_types)))
            return "map"
        if callee == "sort":
            if len(arg_types) != 1:
                self.diag("E_TYPE_MISMATCH", node["loc"], "sort 需要一个数组参数",
                          expected="1", found=str(len(arg_types)))
                return "any"
            t = arg_types[0]
            if t in ("any", "_"):
                return "any"
            if t.startswith("array<"):
                return t
            self.diag("E_TYPE_MISMATCH", node["loc"], "sort 第一个参数必须是数组",
                      expected="array<_>", found=t)
            return "any"
        if callee == "array":
            if not arg_types:
                # 元素类型未知（不是 array<unit>）：让 (let out (array)) 能被任何 array<T> 接住
                return "array<_>"
            elem = arg_types[0]
            for i, a in enumerate(arg_types[1:], start=2):
                if a != elem:
                    self.diag("E_TYPE_MISMATCH", node["loc"],
                              f"数组第 {i} 个元素类型不符", expected=elem, found=a)
            return f"array<{elem}>"
        if callee == "index":
            if len(arg_types) != 2:
                self.diag("E_TYPE_MISMATCH", node["loc"], "index 需要数组和索引两个参数",
                          expected="2", found=str(len(arg_types)))
                return "unit"
            arr_t, idx_t = arg_types
            if arr_t in ("any", "_"):
                # 动态值（如 json-parse 的结果）放行，返回 any，由运行时校验
                if idx_t != "int":
                    self.diag("E_TYPE_MISMATCH", node["loc"], "数组索引必须是 int",
                              expected="int", found=idx_t)
                return "any"
            if not arr_t.startswith("array<"):
                self.diag("E_TYPE_MISMATCH", node["loc"], "index 第一个参数必须是数组",
                          expected="array<_>", found=arr_t)
                return "unit"
            if idx_t != "int":
                self.diag("E_TYPE_MISMATCH", node["loc"], "数组索引必须是 int",
                          expected="int", found=idx_t)
            return arr_t[len("array<"):-1]
        if callee == "http-get":
            if len(arg_types) not in (1, 2):
                self.diag("E_TYPE_MISMATCH", node["loc"],
                          f"http-get 接受 1 或 2 个参数: 期望 1~2, 得到 {len(arg_types)}",
                          expected="1~2", found=str(len(arg_types)))
                return "result<string,string>"
            if not self.compat("string", arg_types[0]):
                self.diag("E_TYPE_MISMATCH", node["loc"],
                          "http-get 第 1 个参数必须是字符串 URL",
                          expected="string", found=arg_types[0])
            if len(arg_types) == 2 and not self.compat("map", arg_types[1]):
                self.diag("E_TYPE_MISMATCH", node["loc"],
                          "http-get 第 2 个参数必须是请求头字典",
                          expected="map", found=arg_types[1])
            return "result<string,string>"
        if callee in ("and", "or"):
            if len(arg_types) < 2:
                self.diag("E_TYPE_MISMATCH", node["loc"],
                          f"{callee} 至少需要 2 个参数", expected=">=2", found=str(len(arg_types)))
                return "bool"
            for i, a in enumerate(arg_types):
                if a != "bool":
                    self.diag("E_TYPE_MISMATCH", node["loc"],
                              f"{callee} 第 {i + 1} 个参数必须是 bool",
                              expected="bool", found=a)
            return "bool"
        if callee in ("map-get", "map-set", "map-has", "map-keys"):
            recv = arg_types[0] if arg_types else "map"
            kt, vt = self.map_parts(recv)
            if callee == "map-keys":
                if len(arg_types) != 1:
                    self.diag("E_TYPE_MISMATCH", node["loc"], "map-keys 需要一个字典参数",
                              expected="1", found=str(len(arg_types)))
                # 键在 VM 里统一字符串化，所以枚举结果恒为 array<string>
                return "array<string>"
            if callee == "map-get":
                self.check_args(node["loc"], callee, [recv, kt], arg_types)
                return vt
            if callee == "map-has":
                self.check_args(node["loc"], callee, [recv, kt], arg_types)
                return "bool"
            self.check_args(node["loc"], callee, [recv, kt, vt], arg_types)
            return "unit"
        if callee in BUILTIN_OPS:
            sig = BUILTIN_OPS[callee]
            self._check_any_narrow(callee, sig["params"], arg_types, node["loc"])
            self.check_args(node["loc"], callee, sig["params"], arg_types)
            return sig["returns"]
        if callee in KNOWN_PRIMS:
            sig = KNOWN_PRIMS[callee]
            self.check_args(node["loc"], callee, sig["params"], arg_types)
            return sig["returns"]
        if callee in self.structs:
            fields = self.structs[callee]["fields"]
            field_types = list(fields.values())
            self.check_args(node["loc"], callee, field_types, arg_types)
            return callee
        if callee in self.variant_owner:
            enum_name = self.variant_owner[callee]
            field_types = [f["type"] for f in self.enums[enum_name]["variants"][callee]["fields"]]
            if not field_types:
                if len(arg_types) != 0:
                    self.diag("E_TYPE_MISMATCH", node["loc"],
                              f"枚举变体 {enum_name}.{callee} 无载荷，不接受实参",
                              expected="0", found=str(len(arg_types)))
            else:
                self.check_args(node["loc"], callee, field_types, arg_types)
            return enum_name
        if callee in self.fns:
            sig = self.fns[callee]
            if sig["tparams"]:
                subst: dict[str, str] = {}
                for decl_t, arg_t in zip(sig["params"], arg_types):
                    self.unify(decl_t, arg_t, sig["tparams"], subst)
                decl_params = [self.subst(t, subst) for t in sig["params"]]
                self.check_args(node["loc"], callee, decl_params, arg_types)
                return self.subst(sig["returns"], subst)
            self.check_args(node["loc"], callee, sig["params"], arg_types)
            return sig["returns"]

        # (f x) 直呼函数值：保守解析顺序——原语/算子/顶层函数都排前面，最后才看局部
        if callee in self.locals and callee not in self.fns:
            lt = self.locals[callee]
            sig = self.func_sig(lt)
            if sig is None and lt not in ("func", "any", "_"):
                self.diag("E_TYPE_MISMATCH", node["loc"],
                          f"局部变量 {callee} 不是函数值，不能直接调用",
                          expected="func<...>->...", found=lt)
                return "unit"
            if sig is None:
                return "any"
            params, ret = sig
            self.check_args(node["loc"], callee, params, arg_types)
            return ret

        self.diag("E_UNDEFINED", node["loc"], f"调用未定义函数: {callee}",
                  related=self._candidates(callee), suggestion=self._candidate(callee))
        return "unit"

    # -- 候选名 / 修复建议 ---------------------------------------------------

    # 数值类算子：any 进入前需显式窄化到 int/float
    _NUM_OPS = {"+", "-", "*", "div", "mod", "lt", "le", "ge", "gt"}
    _BOOL_OPS = {"not"}

    def _check_any_narrow(self, callee: str, params: list[str],
                           args: list[str], loc: list[int]) -> None:
        """any 直接进入强类型算子时，前置提示先窄化（避免留到运行时才抛错）。

        eq/ne 接受 any 比较，不提示；数值算子建议 to-int/to-float，布尔算子建议 to-bool。
        """
        if callee in ("eq", "ne"):
            return
        advice = "to-bool" if callee in self._BOOL_OPS else "to-int/to-float"
        for i, (p, a) in enumerate(zip(params, args)):
            if a == "any" and p in ("int", "float", "num", "bool"):
                self.diag("E_ANY_UNNARROWED", loc,
                          f"{callee} 第 {i + 1} 个实参是未确定类型的 any，"
                          f"直接参与 {callee} 运算会在运行时抛错",
                          found=a, expected=p,
                          suggestion=f"先用 {advice} 显式窄化后再参与 {callee} 运算。")

    @staticmethod
    def _lev(a: str, b: str) -> int:
        if a == b:
            return 0
        if not a:
            return len(b)
        if not b:
            return len(a)
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a, start=1):
            cur = [i]
            for j, cb in enumerate(b, start=1):
                cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                               prev[j - 1] + (ca != cb)))
            prev = cur
        return prev[-1]

    def _sig_of(self, name: str) -> str | None:
        """取符号的签名摘要，供候选补全展示；局部变量无签名返回 None。"""
        if name in self.fns:
            s = self.fns[name]
            return "func<" + ",".join(s["params"]) + ">->" + s["returns"]
        if name in self.structs:
            return "struct"
        if name in self.enums:
            return "enum"
        if name in BUILTIN_OPS:
            s = BUILTIN_OPS[name]
            return "(" + ",".join(s["params"]) + ") -> " + s["returns"]
        if name in KNOWN_PRIMS:
            s = KNOWN_PRIMS[name]
            return "(" + ",".join(s["params"]) + ") -> " + s["returns"]
        return None

    def _source_of(self, name: str) -> str | None:
        for table in (self.fns, self.structs, self.enums):
            if name in table:
                return table[name].get("source")
        return None

    def _candidates(self, name: str) -> list[dict[str, Any]]:
        """为未定义名找最相近的已定义符号（局部/函数/结构体/枚举/内置原语），
        返回距离 ≤3 的前 3 个结构化候选，带签名摘要与来源。"""
        pool = (list(self.locals) + list(self.fns) + list(self.structs)
                + list(self.enums) + list(BUILTIN_OPS) + list(KNOWN_PRIMS))
        pool = [n for n in pool if n and not n[0].isupper()]
        if not pool:
            return []
        scored = sorted((self._lev(name, n), n) for n in pool)
        out: list[dict[str, Any]] = []
        for dist, cand in scored:
            if dist > 3 or len(out) >= 3:
                break
            out.append({"name": cand, "signature": self._sig_of(cand),
                        "source": self._source_of(cand), "distance": dist})
        return out

    def _candidate(self, name: str) -> str | None:
        """候选提示文本：取 top 候选拼成一句话（结构化列表见诊断 related）。"""
        cands = self._candidates(name)
        if not cands:
            return None
        parts = [f"{c['name']}" + (f" {c['signature']}" if c["signature"] else "")
                 for c in cands]
        return "是否想写: " + ", ".join(parts) + "？否则需先定义该符号或导入对应模块。"

    @staticmethod
    def is_result(t: str) -> bool:
        return t.startswith("result<")

    @staticmethod
    def result_ok(t: str) -> str:
        # result<Ok,Err> -> Ok
        # 必须用 split_types：嵌套 result<result<int,string>,string> 里
        # Ok 本身带逗号，裸 split(",", 1) 会切出 "result<int" 这种坏类型。
        parts = Checker.split_types(t[len("result<"):-1])
        return parts[0] if parts else "any"

    @staticmethod
    def result_err(t: str) -> str:
        parts = Checker.split_types(t[len("result<"):-1])
        return parts[1] if len(parts) > 1 else "any"

    @staticmethod
    def unify(decl: str, arg: str, tparams: list[str], subst: dict[str, str]) -> None:
        if decl in tparams:
            if decl not in subst:
                subst[decl] = arg
            return
        if decl.startswith("func<") and arg.startswith("func<"):
            fp_, fa_ = Checker.func_sig(decl) or (None, None)
            ap_, aa_ = Checker.func_sig(arg) or (None, None)
            dp, dr, ap, ar = fp_, fa_, ap_, aa_
            if dp is None or ap is None or len(dp) != len(ap):
                return
            for d, a in zip(dp, ap):
                Checker.unify(d, a, tparams, subst)
            Checker.unify(dr, ar, tparams, subst)
            return
        if decl.startswith("array<") and arg.startswith("array<"):
            Checker.unify(decl[len("array<"):-1], arg[len("array<"):-1], tparams, subst)
            return
        if decl.startswith("result<") and arg.startswith("result<"):
            d_parts = Checker.split_types(decl[len("result<"):-1])
            a_parts = Checker.split_types(arg[len("result<"):-1])
            if len(d_parts) == 2 and len(a_parts) == 2:
                Checker.unify(d_parts[0], a_parts[0], tparams, subst)
                Checker.unify(d_parts[1], a_parts[1], tparams, subst)

    @staticmethod
    def subst(t: str, subst: dict[str, str]) -> str:
        if t in subst:
            return subst[t]
        if t.startswith("func<"):
            parts = Checker.func_sig(t)
            if parts is not None:
                ps, r = parts
                return "func<" + ",".join(Checker.subst(x, subst) for x in ps) + ">->" + Checker.subst(r, subst)
        if t.startswith("array<"):
            return f"array<{Checker.subst(t[len('array<'):-1], subst)}>"
        if t.startswith("result<"):
            parts = Checker.split_types(t[len("result<"):-1])
            if len(parts) == 2:
                return f"result<{Checker.subst(parts[0], subst)},{Checker.subst(parts[1], subst)}>"
            return t
        return t

    @staticmethod
    def split_types(s: str) -> list[str]:
        """按顶层逗号切分类型列表（忽略 <> 内的逗号）。"""
        out: list[str] = []
        buf: list[str] = []
        depth = 0
        for ch in s:
            if ch == "<":
                depth += 1
            elif ch == ">":
                depth -= 1
            if ch == "," and depth == 0:
                out.append("".join(buf))
                buf = []
            else:
                buf.append(ch)
        if buf:
            out.append("".join(buf))
        return out

    @staticmethod
    def map_parts(t: str) -> tuple[str, str]:
        """map<K,V> → (K, V)；不是参数化 map 时退回 (any, any)。"""
        if not t.startswith("map<") or not t.endswith(">"):
            return "any", "any"
        inner = t[len("map<"):-1]
        parts = Checker.split_types(inner)
        if len(parts) != 2:
            return "any", "any"
        return parts[0], parts[1]

    @staticmethod
    def func_sig(t: str) -> tuple[list[str], str] | None:
        """func<a,b>->r → ([a, b], r)；不是函数类型返回 None。"""
        if not t.startswith("func<"):
            return None
        i = t.find(">->")
        if i < 0:
            return None
        inner = t[len("func<"):i]
        return (Checker.split_types(inner) if inner else []), t[i + 3:]

    @staticmethod
    def compat(p: str, a: str) -> bool:
        if p in ("any", "_") or a in ("any", "_"):
            return True          # any 是"未知"，两个方向都通融
        NUMS = ("int", "float", "num")
        if p in NUMS and a in NUMS:
            return True          # 数值系互通（int/float 可隐式互转）
        if p == a:
            return True
        if p.startswith("result<") and a.startswith("result<"):
            return (Checker.compat(Checker.result_ok(p), Checker.result_ok(a))
                    and Checker.compat(Checker.result_err(p), Checker.result_err(a)))
        if p.startswith("array<") or a.startswith("array<"):
            if not (p.startswith("array<") and a.startswith("array<")):
                return False
            pi, ai = p[len("array<"):-1], a[len("array<"):-1]
            if ai == "_" or pi == "_":
                return True          # 空字面量/未知元素，按通配处理
            return Checker.compat(pi, ai)
        if p.startswith("map<") or a.startswith("map<"):
            # 裸 map 与任何 map<K,V> 互通；两侧都有参数则逐位比
            if p == "map" or a == "map":
                return True
            pk, pv = Checker.map_parts(p)
            ak, av = Checker.map_parts(a)
            return Checker.compat(pk, ak) and Checker.compat(pv, av)
        if p.startswith("func<") or a.startswith("func<") or p == "func" or a == "func":
            fp = Checker.func_sig(p)
            fa = Checker.func_sig(a)
            if fp is None or fa is None:
                # 无签名的 "func"（泛型函数的值）与任何函数类型互通，调用侧退化为 any
                return p == a or (p == "func" and a.startswith("func")) \
                    or (a == "func" and p.startswith("func"))
            ps, pr = fp
            as_, ar = fa
            # 参数按协变放宽（any 为通配），返回同向兼容；不做逆变，够用且不误报
            if len(ps) != len(as_):
                return False
            return (all(Checker.compat(x, y) for x, y in zip(ps, as_))
                    and Checker.compat(pr, ar))
        return False

    def check_args(self, loc: list[int], callee: str,
                   params: list[str], args: list[str]) -> None:
        if len(params) != len(args):
            self.diag("E_TYPE_MISMATCH", loc,
                      f"{callee} 参数个数不符: 期望 {len(params)}, 得到 {len(args)}",
                      expected=f"{len(params)}", found=f"{len(args)}",
                      suggestion=f"为 {callee} 提供 {len(params)} 个实参"
                                 f"（当前 {len(args)} 个）。")
            return
        for i, (p, a) in enumerate(zip(params, args)):
            if not self.compat(p, a):
                self.diag("E_TYPE_MISMATCH", loc,
                          f"{callee} 第 {i + 1} 个参数类型不符",
                          expected=p, found=a,
                          related=[{"loc": self.fns.get(callee, {}).get("loc", loc), "note": f"定义 {callee}"}],
                          suggestion=f"第 {i + 1} 个参数应为 {p}，实际为 {a}；"
                                     f"检查实参类型或用显式转换收窄。")

    # -- facts 输出 ---------------------------------------------------------

    current_fn: str | None = None

    def facts(self) -> dict[str, Any]:
        functions = []
        for item in self.ast["items"]:
            if item["kind"] != "fn":
                continue
            sig = self.fns[item["name"]]
            functions.append({
                "name": item["name"],
                "params": [{"name": p["name"], "type": p["type"]["name"]} for p in item["params"]],
                "tparams": sig["tparams"],
                "returns": sig["returns"],
                "exported": item["name"] in self.exports,
                "source": sig.get("source"),
                "loc": {"start": sig["loc"][0], "end": sig["loc"][1]},
            })
        structs = [
            {"name": name, "fields": [{"name": k, "type": v} for k, v in s["fields"].items()],
             "source": s.get("source"),
             "loc": {"start": s["loc"][0], "end": s["loc"][1]}}
            for name, s in self.structs.items()
        ]
        enums = [
            {"name": name, "source": s.get("source"),
             "variants": [{"name": v, "fields": info["fields"]}
                          for v, info in s["variants"].items()],
             "loc": {"start": s["loc"][0], "end": s["loc"][1]}}
            for name, s in self.enums.items()
        ]
        primitives = []
        for pkind, table in (("op", BUILTIN_OPS), ("prim", KNOWN_PRIMS)):
            for name, sig in sorted(table.items()):
                primitives.append({"name": name, "kind": pkind,
                                   "params": list(sig["params"]),
                                   "returns": sig["returns"]})
        calls = [
            {"caller": c["caller"], "callee": c["callee"],
             "loc": {"start": c["loc"][0], "end": c["loc"][1]}}
            for c in self.calls
        ]
        capabilities = [
            {"name": cap, "description": CAPABILITY_INFO[cap],
             "loc": {"start": self.declare_loc[cap][0], "end": self.declare_loc[cap][1]}}
            for cap in sorted(self.declared_caps)
        ]
        return {
            "schema": SCHEMA_NAME,
            "version": SCHEMA_VERSION,
            "module": "<file>",
            "functions": functions,
            "structs": structs,
            "enums": enums,
            "primitives": primitives,
            "calls": calls,
            "capabilities": capabilities,
            "runtime_errors": runtime_error_catalog(),
            "diagnostic_errors": diagnostic_catalog(),
            "diagnostics": self.diagnostics,
        }


def check(ast: dict[str, Any]) -> dict[str, Any]:
    c = Checker(ast)
    return c.check()
