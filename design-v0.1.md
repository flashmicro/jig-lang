# AI 友好语言 v0.1 设计草案

- 定位：独立语言，纯 AI 生成/维护，不为人读可读性妥协。
- 后端：极简栈式虚拟机（自带字节码 + 解释器），不做 native/C 代码生成、不做优化。
- 类型：最小签名标注——函数参数/返回类型显式，局部类型可推断；含最小函数级泛型；无效果类型、无所有权。
- 状态：设计草案 v0.1，待靶测探针补充。

---

## 1. 设计目标与优先级

闭环：生成 → 解析/签名检查 → 结构化诊断 + 事实 dump → 最小测试反馈 → 修正。

优先级（高 → 低）：

1. 局部可判定：一段代码含义只由周围有限代码决定。
2. 语义显式：转换、错误、资源、副作用写在明处。
3. 静态事实可查询：签名/调用关系/位置可稳定 dump。
4. 最小可编译可测：单文件可跑，一条命令跑用例。
5. 确定性：同输入产物稳定，无 UB 陷阱、无环境隐式解析。
6. 诊断结构化：错误带码、位置、期望、相关路径。

明确放弃：语法糖、惯用法、宏、运算符重载、隐式转换、效果类型、所有权、宿主语言语法兼容。泛型仅做最小函数级参数化，不做约束/泛型结构体/高阶类型。

## 2. 词法与文法

### 2.1 词法

- 语言名 **Jig**（夹具），源码后缀 **`.jig`**；loader 不看后缀，历史 `.txt` 源码仍可编译。
- 前缀树形结构，S-expression 风格；无缩进语义、无中缀优先级陷阱。
- 注释：`;;` 到行尾。
- 标识符：字母/下划线开头，可含字母数字下划线；`?` `!` 后缀保留给布尔/变异约定，不做语法特例。
- 字面量：整数（十进制）、浮点（`1.5`）、布尔 `true`/`false`、`unit` 空值、双引号字符串（支持 `\\` `\"` 转义）。数组由 `(array e1 e2 ...)` 构造；索引 `(index arr i)`，可嵌套成多维数组。
- 分隔：括号 `()`，空白分隔；逗号不使用。

### 2.2 产生式（BNF 草案）

```text
module        ::= { toplevel }
toplevel      ::= fn-def | struct-def | export-decl | test-decl | import-decl
import-decl   ::= "(" "import" "\"" path "\"" [ "as" ident ] ")"

fn-def        ::= "(" "fn" ident [ "[" { ident } "]" ] "(" param-list ")" "->" type
                  block ")"
param-list    ::= { param }
param         ::= "(" ident ":" type ")"
block         ::= "(" "let" ident expr { stmt } expr ")"
                | "(" "begin" { stmt } expr ")"
stmt          ::= expr

struct-def    ::= "(" "struct" ident "(" field-list ")" ")"
field-list    ::= { field }
field         ::= "(" ident ":" type ")"

export-decl   ::= "(" "export" ident ")"
test-decl     ::= "(" "test" ident block ")"

type          ::= "int" | "float" | "bool" | "unit" | "string" | ident
                | "(" "array" type ")" | "(" "result" type type ")"
expr          ::= literal | ident | call | let-expr | if-expr | while-expr | field-access
call          ::= "(" callee { expr } ")"
callee        ::= ident | builtin-op | builtin-prim
builtin-op    ::= "+" | "-" | "*" | "div" | "mod" | "eq" | "ne" | "lt" | "le" | "ge"
builtin-prim  ::= "print" | "assert-eq" | "argv" | "concat" | "strlen" | "str-at"
                | "str-split" | "str-contains" | "str-trim"
                | "str-starts-with" | "str-ends-with"
                | "to-string" | "parse-int" | "parse-float" | "to-float" | "to-int"
                | "argc"
                | "push" | "arr-set" | "arr-len"
                | "map" | "map-get" | "map-set" | "map-has" | "arr-contains"
                | "read-line" | "read-file" | "write-file"
                | "list-dir" | "list-dir-recursive" | "remove-file" | "append-file"
                | "exec" | "get-env"
                | "mkdir" | "mkdir-p" | "rmdir" | "copy" | "symlink"
                | "exists" | "is-dir" | "is-file" | "cwd"
                | "path-join" | "basename" | "dirname"
                | "sha256" | "http-get" [ "(" headers ")" ] | "json-parse" | "json-stringify" | "yaml-frontmatter" | "yaml-docs" | "map-keys" | "str-compare"
                | "re-match" | "re-find-all" | "re-replace"
if-expr       ::= "(" "if" expr expr expr ")"
while-expr    ::= "(" "while" expr expr ")"
field-access  ::= "(" "." ident ident ")"
literal       ::= int | "-" int | "true" | "false" | "unit"
```

> 块结构统一：函数体与 test 块均为 `(begin { stmt } expr)`；`let` 是普通 stmt，不允许裸 let 序列直接作块。

### 2.3 表达式约定

- 函数调用前缀写法：`(add a b)`。
- 字段访问：`(. x p)` 表示 `p.x`。
- 分支：`(if cond then else)`，两分支必须存在，类型一致。
- 循环：`(while cond body)`，条件为 bool，结果为 unit。
- 局部绑定：`(let x e)`，类型由 `e` 推断；块内最后一表达式为返回值。
- 错误处理：v0.1 用显式返回值（结果类型/错误码），不做异常冒泡。

### 2.4 示例

```text
;; 函数签名显式：参数类型 + 返回类型
(fn add (a: int) (b: int) -> int
  (begin (+ a b)))

(export add)

(struct Point (x: int) (y: int))

(fn main () -> unit
  (let p (Point 3 4))
  (print (add (. x p) (. y p))))

(test add-two
  (begin (assert-eq (add 2 3) 5)))
```

## 3. 类型系统（最小集）

| 类别 | v0.1 内置 | 说明 |
| --- | --- | --- |
| 基础 | `int` `float` `bool` `unit` `string` | `unit` 表示无返回/空值；`num` 为 int/float 兼容占位 |
| 复合 | `struct`、`(array T)`、`(map K V)` | 命名字段；数组可变（`push`/`arr-set`/`arr-len`/`index`），可嵌套多维；字典键值对 |
| 错误 | `(result T E)` | `ok v` / `err e` 构造；`is-ok` 判断；`unwrap` 取成功值、`unwrap-err` 取错误值，取错侧抛运行时错误 |
| 泛型 | 函数级 `[T]` | 调用点结构化匹配实例化；不做约束/泛型结构体/高阶类型 |
| 解构 | struct/数组位置绑定 | `(let [a b] arr)`、`(let (Point x y) p)`；result/枚举全匹配未做 |

标注规则：

- 函数参数、返回类型必须写。
- 局部变量类型可推断。
- struct 字段类型必须写。
- 导出函数签名进 dump。
- 不做隐式类型转换；不匹配即签名错误。

## 4. 字节码指令集（栈式 VM）

栈式求值：操作数压栈，指令弹栈运算、结果压栈。

### 4.1 指令表

| 指令 | 操作数 | 语义 |
| --- | --- | --- |
| `PUSH` | literal | 压入常量 |
| `LOAD` | ident | 压入局部/参数值 |
| `STORE` | ident | 弹出值，写入局部绑定 |
| `CALL` | ident, arity | 调用函数，弹 arity 个实参，压返回值 |
| `RET` | — | 弹出当前帧返回值，回到调用者 |
| `JMP` | offset | 无条件跳转 |
| `JIF` | offset | 弹栈，为假跳转 |
| `LD_FIELD` | ident, field | 弹栈对象，压字段值 |
| `NEW_STRUCT` | ident, arity | 弹 arity 字段值，构造结构体 |
| `NEW_ARRAY` | arity | 弹 arity 元素值，构造数组 |
| `INDEX` | — | 弹索引、数组，压对应元素 |
| `OK` | — | 弹值，压 `("ok", v)` |
| `ERR` | — | 弹值，压 `("err", v)` |
| `IS_OK` | — | 弹结果，压 bool |
| `UNWRAP` | — | 弹结果，压成功值；失败抛错 |
| `CONCAT` | — | 弹两字符串，压拼接结果 |
| `STRLEN` | — | 弹字符串，压长度 int |
| `STR_AT` | — | 弹索引、字符串，压单字符字符串 |
| `TO_STR` | — | 弹任意值，压其字符串表示 |
| `PARSE_INT` | — | 弹字符串，成功压 `("ok", n)`，失败压 `("err", s)` |
| `PUSH_ARR` | — | 弹值、数组，末尾追加值，压 unit |
| `ARR_LEN` | — | 弹数组，压长度 int |
| `NEW_MAP` | — | 压空字典 `("map", {})` |
| `MAP_GET` | — | 弹键、字典，压对应值；缺键抛错 |
| `MAP_SET` | — | 弹值、键、字典，写入键值，压 unit |
| `MAP_HAS` | — | 弹键、字典，压 bool 键是否存在 |
| `ARR_CONTAINS` | — | 弹值、数组，压 bool 是否包含 |
| `READ_LINE` | — | 从 stdin 读一行；EOF 压 `("err","eof")`，否则压 `("ok", 行)` |
| `READ_FILE` | — | 弹路径，读全文；成功 `("ok", 文本)`，失败 `("err", 原因)` |
| `WRITE_FILE` | — | 弹内容、路径，写文件；成功 `("ok", unit)`，失败 `("err", 原因)` |
| `LIST_DIR` | — | 弹路径，压 `("ok", 排序后的文件名数组)`，失败 `("err", 原因)` |
| `LIST_DIR_REC` | — | 弹路径，压 `("ok", 递归相对路径数组)`：`/` 分隔、字典序、目录以 `/` 结尾、不跟随符号链接；非目录压 `("err", 原因)` |
| `REMOVE_FILE` | — | 弹路径，删除文件；成功 `("ok", unit)`，失败 `("err", 原因)` |
| `APPEND_FILE` | — | 弹内容、路径，追加写；成功 `("ok", unit)`，失败 `("err", 原因)` |
| `EXEC` | — | 弹 argv 字符串数组；返回 `("ok", map{code,stdout,stderr})`，非 0 退出码仍 ok；OSError 压 `("err", 原因)` |
| `GET_ENV` | — | 弹变量名；命中压 `("ok", 值)`，未设置压 `("err", "not-set")` |
| `MKDIR` / `MKDIR_P` | — | 弹路径，建单级目录 / 递归建目录（exist_ok）；成功 `("ok", unit)`，失败 `("err", 原因)` |
| `RMDIR` | — | 弹路径，删空目录；成功 `("ok", unit)`，失败 `("err", 原因)` |
| `COPY` | — | 弹目标、源路径，拷贝文件内容；成功 `("ok", unit)`，失败 `("err", 原因)` |
| `SYMLINK` | — | 弹链接名、目标，建符号链接；成功 `("ok", unit)`，失败 `("err", 原因)` |
| `EXISTS` / `IS_DIR` / `IS_FILE` | — | 弹路径，压 bool 存在性 / 是否目录 / 是否文件 |
| `CWD` | — | 压当前工作目录字符串 |
| `PATH_JOIN` | — | 弹字符串数组，压路径拼接结果 |
| `BASENAME` / `DIRNAME` | — | 弹路径，压文件名 / 父目录 |
| `SHA256` | — | 弹字符串，压 utf-8 字节的 sha256 hex 摘要 |
| `HTTP_GET` | arity | arity=1 弹 URL；arity=2 再弹请求头 map。默认 UA `ai-lang/0.1` 铺底后合并显式头；压 `("ok", body 文本)`，网络/HTTP/URL 错误压 `("err", 原因)` |
| `JSON_PARSE` | — | 弹 JSON 文本，压 `("ok", 值)`：object→map、array→array、null→unit；语法错误压 `("err", "msg @ 行:列")` |
| `YAML_FRONTMATTER` | — | 弹文档文本，压 `("ok", {fields: map, body: string})`：取文首 `---` 之间的 YAML 字段（标量/嵌套映射/块列表/列表项映射/流式 `[a, b]`/块标量 `|` `>` 含 `-` `+` 与显式缩进、列表项内嵌列表与空项 `-`），正文原样留存；缺分隔线、未闭合、锚点压 `("err", 原因)` |
| `JSON_STRINGIFY` | — | 弹任意值，压 `("ok", 紧凑 JSON)`（`ensure_ascii=false`）：map/struct→object、array→array、unit→null；NaN/Infinity、循环引用压 `("err", 原因)` |
| `RE_MATCH` | — | 弹 text、pattern，压 `("ok", [整段, 分组1, …])`；无匹配 `("ok", [])`；pattern 错 `("err", 原因)` |
| `RE_FIND_ALL` | — | 弹 text、pattern，压 `("ok", [[整段, 分组…], …])`；无匹配 `("ok", [])` |
| `RE_REPLACE` | — | 弹 text、替换串、pattern，压 `("ok", 全量替换结果)`，替换串支持 `\1` 反引 |
| `ARR_SET` | — | 弹值、索引、数组，就地写元素，压 unit；越界抛错 |
| `PARSE_FLOAT` / `TO_FLOAT` | — | 字符串→`result<float,string>`；数值→float |
| `TO_INT` | — | `any`→int 窄化：int 原样、float 向零截断、bool→0/1；其它类型抛运行时错误（`map-get`/`index` 取出的 `any` 进整数运算前必用） |
| `DIV` / `MOD` | — | 整除 / 取模；除零抛错 |
| `NE` / `LE` / `GE` | — | 不等 / 小于等于 / 大于等于，压 bool |
| `DECL` | name | 若当前帧没有该名则建一个空 cell（自递归 lambda 先立位） |
| `MAKE_CLOSURE` | name, free… | 把当前帧里 free 各名的 cell 打进环境，压闭包值 `("fn", name, env)` |
| `PUSH_FN` | name | 压顶层函数值 `("fn", name, None)`（无环境） |
| `NOT` | — | 弹 bool，压取反；非 bool 抛 `not 要求 bool` |
| `NOW` | — | 压 `time.time()`（Unix 秒，float） |
| `SLEEP_MS` | — | 弹非负 int 毫秒，睡对应时长，压 unit；负数抛错 |
| `READ_LINES` | — | 弹路径，压 `("ok", 行数组)`：按 `\n` 切、去行尾 `\r`、末尾空行不产生空串（全量进内存）；读失败压 `("err", 原因)` |
| `READ_FILE_BYTES` | — | 弹路径，压 `("ok", bytes 值)` / `("err", 原因)` |
| `WRITE_FILE_BYTES` | — | 弹 bytes、路径，二进制写；成功 `("ok", unit)`，失败 `("err", 原因)` |
| `SHA256_FILE` | — | 弹路径，压 `("ok", 整文件 sha256 hex)` / `("err", 原因)` |
| `BYTES_FROM_STRING` | — | 弹字符串，压其 UTF-8 字节的 bytes 值 |
| `BYTES_LEN` | — | 弹 bytes，压字节数 int |
| `BYTES_SLICE` | — | 弹 end、start、bytes，压切片；两端钳制到 `[0,len]` |
| `BYTES_AT` | — | 弹索引、bytes，压 0~255 的 int；越界抛运行时错误（不钳制） |
| `BYTES_CONCAT` | — | 弹两 bytes，压拼接结果 |
| `OPEN_READ` | — | 弹路径，打开 UTF-8 文本流；压 `("ok", ("reader", id, path))`，打不开压 `("err", 原因)` |
| `READER_NEXT` | — | 弹句柄，读下一行（去行尾 `\n`/`\r`）；EOF 压 `("err","eof")`；句柄已关/不存在抛运行时错误 |
| `READER_CLOSE` | — | 弹句柄并关闭（重复关不报错），压 unit |
| `BAND` / `BOR` / `BXOR` | — | 弹两 int，按位与/或/异或，压 int |
| `SHL` / `SHR` | — | 弹位移量、值，左移/右移（逻辑右移），压 int；位移量为负抛错 |
| `TO_BYTES` | — | 弹任意值，bytes 原样返回，其它类型抛运行时错误（`map-get`/`index` 取出的 `any` 喂 bytes 原语前必用） |
| `BYTES_TO_STRING` | — | 弹 bytes，按 UTF-8 解码压 string；非法 UTF-8 抛运行时错误 |
| `CALL_VALUE` | arity | 弹 arity 个实参、再弹函数值，按名字进调用帧；非函数值抛错 |
| `PRINT` | — | 弹栈输出 |
| `HALT` | — | 停止 |

算术/比较：`ADD` `SUB` `MUL` `DIV` `MOD` `EQ` `NE` `LT` `LE` `GE`（弹两栈顶，结果压栈）。

### 4.2 帧与栈

- 每函数一帧：局部绑定表 + 操作数栈。
- 调用链通过返回地址栈维护；v0.1 不做尾调用优化。
- 位置表：每条字节码可映射回源码区间，供诊断与 VM 错误定位。

### 4.3 执行模型

- 入口：`main`；`argv` 内置原语按 int 索引取命令行参数（字符串）。
- `print` 逐行写真实 stdout；`main` 返回 int 作为退出码，返回 unit/None 退出码 0。
- 执行入口：`python3 run.py <源文件> [参数 ...]`；有签名诊断不执行，写 stderr 退出码 1；解析失败退出码 2。
- 无外部 FFI；除零、索引/越界、unwrap 失败抛结构化运行时错误，不进入未定义行为。
- 内置算子/原语名保留，用户函数不得与之重名（如 `div` `eq` `print`）。

### 4.4 多文件链接（最小）

- 顶层 `(import "路径")`，路径相对当前文件；loader 递归解析、按绝对路径去重、检测循环导入。
- 带 `as 别名` 的导入：被导入模块 fn/struct 重命名为 `别名.原名`，模块内自调用同步加前缀，调用点写 `别名.函数`；无别名则扁平合并。依赖文件在前、主文件在后，主文件同名定义可覆盖库。
- 链接失败（缺文件/循环/被导入文件解析错）统一 `E_LOAD`，退出码 2。

## 5. 事实 dump 格式

机器可读 JSON，供 AI 生成前后查询。已锁定：schema 名 `jig/facts`（v0.27 起；此前为 `ai-friendly-lang/facts`），`version` 为整数，字段语义变更时升版本号。序列化 `ensure_ascii=false`、2 空格缩进、字段顺序固定。CLI：`python3 cli.py <源文件>` 输出 facts JSON。

### 5.1 schema（已锁定，version 2）

```json
{
  "schema": "jig/facts",
  "version": 1,
  "module": "<file>",
  "functions": [
    {
      "name": "add",
      "params": [{"name": "a", "type": "int"}],
      "returns": "int",
      "exported": true,
      "loc": {"start": 0, "end": 42}
    }
  ],
  "structs": [
    {
      "name": "Point",
      "fields": [{"name": "x", "type": "int"}],
      "loc": {"start": 0, "end": 30}
    }
  ],
  "calls": [
    {"caller": "main", "callee": "add", "loc": {"start": 0, "end": 10}}
  ],
  "diagnostics": [
    {
      "code": "E_TYPE_MISMATCH",
      "loc": {"start": 0, "end": 10},
      "message": "expected int, found bool",
      "expected": "int",
      "found": "bool",
      "related": [{"loc": {"start": 0, "end": 5}, "note": "definition of add"}]
    }
  ]
}
```

### 5.2 诊断字段约定

- `code`：稳定错误码，可被 AI 按类别匹配。
- `loc`：源码区间，统一为 `{"start": n, "end": n}` 对象。
- `expected` / `found`：类型或签名不匹配时填充。
- `related`：相关定义位置与备注。
- `schema` / `version`：固定 schema 名与版本；格式不兼容变更时递增 `version`。

## 6. 编译器分层（实现顺序）

1. 词法 + 解析 → AST。
2. 签名检查：参数/返回/字段类型核对，产结构化诊断。
3. 事实 dump：签名表、调用关系、位置。
4. 字节码生成：AST → 栈式指令。
5. VM 解释器：执行 + 测试反馈。

每步独立可回归；类型增强、后端优化按探针证据追加，不一次性铺开。

## 7. 待确认与缺口

### 走查已确认并回填（2026-12-25）

- 负数字面量：词法支持 `-` 前缀整数（BNF `literal` 已补）。
- 内置算子集：`+ - * eq lt` 作为 call 首元素合法形式，与自定义调用区分（BNF `callee` 已补）。
- 块结构：统一 `(begin { stmt } expr)`，`let` 为 stmt，不允许裸 let 序列。
- 结构体构造分流：`(Point 3 4)` 与普通调用同形，签名检查按"是否 struct 名"分流到 `NEW_STRUCT`（检查器规则，非文法缺口）。
- test 块与 assert：test 块按 unit 求值；`assert-eq` 为内置测试原语，失败产结构化诊断。

### 仍待确认

- 已落地：argv/while/字符串工具/算术比较/stdout 退出码/类型转换/可变数组/字典/判断原语/stdin 与文件读写/多文件 import/目录遍历删除追加写/浮点/多维数组/函数级泛型/struct 与数组解构/导入别名/子进程 exec/环境变量 get-env/用户态 fs 与路径（mkdir/mkdir-p/rmdir/copy/symlink/exists/is-dir/is-file/cwd/path-join/basename/dirname）/sha256/http-get/json-parse/json-stringify/yaml-frontmatter/list-dir-recursive/to-int 窄化与 YAML 块标量/`argc` 参数个数与 YAML 列表项嵌套列表/YAML 锚点·别名·合并键、多文档 `yaml-docs`、流式映射与跨行流式集合/标准库独立成 `lib/` 顶层目录（math·string·array·map 等）+ `map-keys`·`str-compare` 原语/函数值一等公民：`lambda` 匿名函数、`(func ...)` 函数类型、`(call f ...)` 调用、`PUSH_FN`·`CALL_VALUE` 指令、`arr-map`·`arr-filter`·`arr-reduce` 三个高阶库函数/闭包：局部变量改 cell 按引用捕获、`MAKE_CLOSURE`·`DECL` 指令、自递归 lambda、闭包可装进 struct/array/map/(f x) 直呼函数值与 `((expr) args)` 复合头部调用（解析顺序：原语/算子 → 顶层函数 → 局部函数值）/语言定名 Jig、后缀 `.jig`/`and`/`or`/`not`（短路、多参折二元）、`now`/`sleep-ms`、`bytes` 二进制通道（`read-file-bytes`/`write-file-bytes`/`sha256-file`/`bytes-from-string`/`bytes-len`/`bytes-slice`，`read-file` 遇非 UTF-8 改走 err）、`read-lines`、`(map K V)` 参数保留、`compat` 的 `array<>` 递归与 `func<>` 合一（标准库集合函数泛型化）/`bytes-at`（单字节取值 0~255，越界抛错）与 `bytes-concat`（拼接）/游标式流读：`open-read`/`reader-next`/`reader-close` 指令，句柄只暴露整数 id，大文件顺序扫一遍不再全量驻留/流式二进制读 `open-read-bytes`/`binreader-chunk`/`binreader-close`（句柄 tag 区分 reader/binreader，不可混用）与 `reader-next` 的 1 MiB 单行上限（超长行整行跳过并压 err，`reader-line-limit` 可查）。
- 特权边界：语言层只暴露用户态原语，不封装 mount/chroot/loop/modprobe/grub-install 等特权操作；exec 可调外部命令，但类型层不提供特权语义入口。
- 仍未做：result/枚举全模式匹配分支、泛型约束与泛型结构体/高阶类型、嵌套命名空间与选择性导入、效果类型、所有权、浮点取模、优化、FFI；二进制 IO 已由 `bytes` 通道覆盖（`bytes-at`/`bytes-concat` 于 v0.24 补齐），流式读由 v0.25 的文本行游标（`open-read`/`reader-next`）与 v0.26 的二进制块游标（`open-read-bytes`/`binreader-chunk`）覆盖，仍无随机寻址（seek）。
- 脚本移植缺口：HTML/YAML 解析（JSON 反序列化、递归目录遍历、错误通道取值、自定义 HTTP 请求头、正则已落地）。字符串字面量已解码 `\n \t \r \" \\`；split/contains/trim/starts-with/ends-with 已落地。
- dump 已锁定 JSON（schema 名 `jig/facts`，version 2；v0.27 随语言改名升版）。
- 结果类型为显式 `ok/err`（`result<T,E>`）；仅做 struct/数组位置解构，未做 sum 类型分支匹配。
- 测试原语清单（`assert-eq` 起步，其余按靶测加）。

## 8. v0.35 补充：AI 闭环加固（能力声明 / 诊断建议 / 运行时边界）

围绕"AI 自主生成→检查→修复→运行"闭环，在不引入效果类型、所有权、宏的前提下补齐：

- **能力声明 `(needs cap ...)`**：模块顶部显式声明副作用能力档位（`fs-read` / `fs-write` / `process` / `env` / `net` / `thread` / `storage` / `ffi`）。签名检查阶段扫描调用，用到未声明能力即报 `E_CAPABILITY`，编译期卡死；未声明的能力名同样诊断。已声明能力写入 facts 的 `capabilities` 字段。纯计算与 `print` 输出不属能力。
- **诊断修复建议**：结构化诊断新增 `suggestion` 字段——类型不符/参数个数不符给出目标类型与实参方向；未定义符号按编辑距离给最相近候选名。facts schema 升至 version 3。
- **运行时有界性**：VM 增加指令步数上限（默认 2,000,000）与调用深度上限（默认 256），超限转 `VMRuntimeError`（死循环 / 无限递归），不再挂住 runner；上限可经构造参数覆盖。
- **测试批量执行**：`run.py --test <源文件>` 逐条跑全部 `(test ...)` 块，每个用例独立 VM 隔离状态与步数，输出 `jig/test-results` JSON（total/failed/results）；有用例失败退出码 1。

## 9. v0.36 补充：result 穷尽匹配与 any 窄化前置

- **`match` 穷尽匹配**：表达式 `(match e (ok v) then) (err e) else`，被匹配值必须是 `result<Ok,Err>`。检查阶段保证 `ok`/`err` 两分支齐备、不重复；绑定变量分别窄化为 `Ok` / `Err` 类型；两臂返回类型须兼容。缺分支/重复分支报 `E_MATCH_EXHAUSTIVE`，两臂类型不一致报 `E_BRANCH_TYPE`。字节码新增 `RESULT_OK` / `RESULT_ERR` 指令（不解包抛错，直接取右值）。别名导入下 match 臂内调用同步加前缀。
- **any 窄化前置**：未确定类型的 `any` 直接进入数值/布尔算子时，检查期报 `E_ANY_UNNARROWED`，提示先用 `to-int`/`to-float`/`to-bool` 显式窄化；`eq`/`ne` 比较 any 不误报。窄化后放行。

## 10. v0.37 补充：确定性环境注入（虚拟时钟 + 固定种子）

- **虚拟时钟**：VM 可注入虚拟时钟（构造参数 `clock` 或语言侧 `clock-set` 设秒数、`clock-advance` 推进毫秒）。注入后 `now` 读虚拟时钟；`sleep-ms` 只推进虚拟时钟、不真实睡眠。未注入时保持真实墙钟，既有行为不变。
- **固定随机种子**：VM 构造参数 `seed` 不为 None 时固定 `random.Random` 种子；`--test` 批量执行时每个用例独立 VM 并以 `seed=0` 起，随机序列可复现、用例间互不污染。程序内仍可用 `rand-seed` 显式播种覆盖。
- 确定性目标：同一份程序在固定时钟/种子下两次运行结果一致，便于 AI 自动生成测试与自动修复。

## 11. v0.38 补充：自定义枚举（enum）与变体穷尽匹配

- **枚举定义**：顶层 `(enum Color (red) (green) (blue))`，登记枚举名与变体列表；枚举名与结构体名冲突、变体名跨枚举重名均在检查期报 `E_SIGNATURE`。
- **变体值**：调用形式构造变体值，运行时表示 `("variant", 枚举名, 变体名, 载荷)`，展示与 JSON 序列化见 §12。
- **穷尽匹配**：`match` 的被匹配值可以是 `result<Ok,Err>` 或某个 enum 类型。必须覆盖该枚举全部变体，缺/重/未知变体报 `E_MATCH_EXHAUSTIVE`；各臂返回类型兼容，否则 `E_BRANCH_TYPE`。
- **代码生成**：枚举匹配按标签线性判别（`VARIANT_TAG` 取变体名，`EQ` 与字面量比较），末臂兜底；`result` 匹配沿用 `IS_OK`/`RESULT_OK`/`RESULT_ERR` 路径。

## 12. v0.39 补充：枚举变体带载荷

- **带载荷变体**：定义 `(circle r: float)`，单个命名载荷及类型标注；构造 `(circle 3.0)` 在检查期校验实参个数与类型。无载荷变体仍写 `(point)`。
- **臂解包绑定**：有载荷臂 `(circle r) body` 把载荷绑定到 `r`，窄化为载荷类型；带载荷臂未绑变量报 `E_TYPE_MISMATCH`，无载荷臂绑变量同样拦截。
- **运行时值**：四元组 `("variant", enum, variant, payload)`；展示 `Shape.circle(3.0)`，无载荷为 `Shape.point`；JSON 序列化为 `{"enum", "tag", "payload"}`，无载荷省略 `payload`。
- **facts**：`enums.variants` 为对象列表 `{name, payload}`，schema 升至 v5。

## 13. v0.40 补充：API 签名目录与候选补全

- **原语签名目录**：facts 新增 `primitives` 段，合并 `BUILTIN_OPS`（kind=`op`）与 `KNOWN_PRIMS`（kind=`prim`），每项 `{name, kind, params, returns}`，供 AI 程序化检索可用符号与签名。
- **候选结构化**：未定义符号（`E_UNDEFINED`）按编辑距离返回距离 ≤3 的前 3 个候选，写入诊断 `related: [{name, signature, distance}]`；`signature` 为签名摘要（函数 `func<params>->returns`，原语 `(params) -> returns`，结构/枚举标 `struct`/`enum`）。`suggestion` 文本并列 top 候选。
- 候选池覆盖：局部变量、用户函数、结构体、枚举、内置算子与原语。facts schema 升至 v6。

## 14. v0.41 补充：枚举变体多载荷

- **多字段变体**：定义 `(rect w: float h: float)`，任意多个命名字段；构造逐参校验个数与类型。
- **臂多变量绑定**：`(rect w h) body` 按字段顺序逐一绑定并窄化；绑定个数不符、带载荷未绑、无载荷误绑报 `E_TYPE_MISMATCH`。
- **运行时值**：载荷存为列表 `("variant", enum, variant, [v1, v2, ...])`；`VARIANT_FIELD i` 取第 i 个；展示 `Shape.rect(3.0, 4.0)`，无载荷 `Shape.point`；JSON `payload` 为列表。
- facts `enums.variants[].fields` 为 `{name, type}` 列表，schema 升至 v7。

## 15. v0.42 补充：跨模块符号来源标注

- **来源标注**：loader 给顶层 `fn`/`struct`/`enum` 打 `source`（来源文件名）；facts `functions`/`structs`/`enums` 每项输出 `source`，本模块为入口文件名、导入为库文件名。
- **候选带来源**：`E_UNDEFINED` 候选 `related` 项新增 `source`；库函数标来源库文件，内置算子/原语为 `null`。
- 跨模块符号经扁平合并已在符号表与候选池中，本轮补齐来源可检索性。facts schema 升至 v8。

## 16. v0.43 补充：可注入文件系统后端与内存测试隔离

- **后端抽象**：`fsbackend.py` 定义 `HostFS`（真实宿主 OS，行为不变）与 `MemFS`（字典存 bytes、集合存目录）两套实现；VM 持有 `self.fs`，构造参数 `fs=` 可注入，默认 `HostFS()`。
- **原语下沉**：读文本/字节/有损读、写文本/字节/追加、原子写、列目录/递归、建目录/删目录、删文件、拷贝、符号链接、存在性/文件/目录/大小/修改时间/真实路径/当前目录、文件锁，全部改走后端接口；VM 内不再直接调 `os`/`open`/`shutil`。
- **内存后端语义**：路径归一化为绝对 posix 形式；原子写简化为直接覆盖；文件锁 no-op 成功；符号链接、mtime 等宿主专属能力抛 `OSError`，由指令转 `err` 结果，不崩溃。
- **测试隔离**：`run.py --test` 每条用例注入全新 `MemFS()`，配合既有虚拟时钟与固定种子，用例之间文件系统互不污染、不碰宿主磁盘，结果可复现。
- 未纳入后端：`exec` 子进程、环境变量、`path-join`/`basename`/`dirname` 纯路径字符串处理、`mmap`/归档解析（依赖宿主 fd 或纯字符串，保持原状）。

## 17. v0.44 补充：运行时错误结构化（类别码 + 机读字段）

- **异常基类**：`VMRuntimeError(message, code="runtime", detail=None)`，`code` 限定在 `type / bounds / handle / undefined / divzero / encode / state / runtime` 八类；`to_dict()` 输出 `{code, message, detail?}`。
- **打标范围**：本轮先给边界最清晰的高频路径打标——数组/字符串/bytes/argv 越界（`bounds`，detail 带 index/length）、map 缺键与未定义函数/局部变量（`undefined`，detail 带 name/key）、除零/取模除零（`divzero`）、类型不符（`type`）、map 键值不成对与调用过深（`state`）；其余抛错点暂归兜底 `runtime`，可后续逐类补标。
- **出口结构化**：普通执行捕获 `VMRuntimeError` 后向 stderr 输出 `{"schema":"jig/runtime-error", code, message, detail?}`，退出码 1；`--test` 结果里 `error` 由字符串改为 `to_dict()` 对象，与编译期 facts 诊断对齐，便于 AI 程序化解析错误类别并自动重试。
- 语言级 result 的 `err` 侧（原语内部捕获宿主/库异常、线程/通道错误）仍保留字符串消息，不并入致命运行时错误通道。

## 18. v0.45 补充：运行时错误关键词兜底归类

- **推断兜底**：`VMRuntimeError` 的 `code` 参数改为可选（`None` 表示未指定）；未显式指定时基类按消息关键词归入 `bounds / undefined / divzero / handle / encode / state / type`，都不命中才归 `runtime`；显式传入的类别码优先于推断。
- **规则顺序**：除零 → 越界 → 未定义/缺键 → 句柄/已关闭 → 编码解析 → 状态时序 → 类型不符 → 兜底。句柄、编码、状态各有独立关键词表，避免被"要求/得到"等类型词误吞。
- **覆盖**：剩余约 150 处抛错点无需逐点改写即获得类别码；越界/缺键/未定义/除零等已显式打标并带 detail 的路径保持不变。
- 推断仅作辅助标签，完整 `message` 始终保留；宿主/外部操作失败（sqlite/ffi/buf 分配等）归入 `runtime`，不硬塞编码类。

## 19. v0.46 补充：错误类别元数据入 facts 并附修复建议

- **单一来源**：新增 `errors.py`，定义八类运行时错误的 `code / description / suggestion`；vm 基类与 check facts 共用，避免两处漂移。
- **运行时错误带建议**：`to_dict()` 在 `code/message/detail?` 之外按类别附 `suggestion` 通用修复建议；普通执行与 `--test` 出口随之带上。
- **facts 对照表**：facts 新增 `runtime_errors` 数组（固定顺序八类，含 code/description/suggestion），供 AI 在生成前后查询可用错误类别与修复方向；schema 升至 v9。
- 类别元数据与编译期 `diagnostics` 并列：前者是静态目录，后者是本次检查的具体诊断。

## 20. v0.47 补充：编译期诊断码目录入 facts

- **对称目录**：`errors.py` 新增十个编译期诊断码 `E_PARSE / E_SIGNATURE / E_FIELD_MISSING / E_TYPE_MISMATCH / E_UNDEFINED / E_BRANCH_TYPE / E_CAPABILITY / E_MATCH_EXHAUSTIVE / E_ANY_UNNARROWED / E_LOAD` 的描述与建议；facts 新增 `diagnostic_errors` 数组，与 `runtime_errors` 并列。
- **目录分工**：`primitives` 是可用 API 目录，`diagnostic_errors` 是编译期诊断码目录，`runtime_errors` 是运行时错误类别目录；三者共同构成 AI 查询的静态元数据。
- 实际诊断产出的 `code` 均可在 `diagnostic_errors` 目录中查到；schema 升至 v10。

## 21. v0.48 补充：高频 type/handle 错误的结构化 detail

- **类型不符带 expected/found**：新增 `VM.type_name(v)` 取运行时值的 Jig 类型标签（unit/int/float/bool/string/array/bytes/map/result/function/handle/…）；高频 type 抛错点在 `detail` 中附 `{"expected": <类型>, "found": <实际类型>}`，覆盖数组下标/写入/长度、map 取值与键、字符串/bytes 下标、布尔取反、to-int/to-float、bytes-to-string 等路径。
- **句柄错误带标识**：非句柄传入附 `{"expected": "handle", "found": <类型>}`；句柄种类不符附 `expected/found/handle_id`；已关闭或不存在的句柄附 `handle_id`。
- **detail 结构约定**：`bounds` 带 index/length，`undefined` 带 name/key，`type` 带 expected/found，`handle` 带 handle_id；其余类别暂不强制。字段随 `to_dict()` 一并输出到普通执行 stderr 与 `--test` 结果。
- 未改动 facts schema：detail 属运行时出口，不进静态目录。

## 22. v0.49 补充：核心数据结构与字符串/bytes 路径的 type detail 扩面

- **扩面范围**：在 v0.48 高频点基础上，把核心数据结构与基础字符串/bytes 原语的 type 抛错点统一补成 expected/found——map-set/has/keys、map 取值、arr-contains、sort、arg-parse 选项表、strlen/split/contains/starts/ends/trim/lower/upper、parse-int/parse-float、bytes-from-string/len/slice/concat、to-bytes、call 函数值、字段访问结构体等。
- **多值约定**：单值 `found` 为类型字符串；两个及以上实参的原语，`found` 为类型标签数组（按实参顺序），`expected` 为共同期望类型。
- **未覆盖批次**：FS/归档/编码/sqlite/网络/FFI 等外围原语的类型不符仍走类别码 + message，未逐一补 expected/found；handle/encode/state/bounds 类别维持 v0.48 约定。

## 23. v0.50 补充：外围原语 type/handle detail 收尾

- **外围 type 补面**：时间/随机、归档（zip/tar）、sqlite 参数与 SQL/数组、虚拟时钟/睡眠、FS 读写与锁、buf/bytes 写入、正则匹配/替换、HTTP 头与 URL、JSON/YAML 解析、路径拼接、算术位运算、日志等级、arg-parse 键值等外围路径，统一补 `expected/found`；联合期望类型用 `|` 连接（如 `string|bytes`、`string|number|bool|bytes|unit`），字符串数组用 `array<string>`。
- **外围 handle 补标识**：sqlite 库、ffi 库/函数、buf、mmap/view、socket、通道、线程、锁等句柄错误附 `handle_id` 与 `found` 类型；句柄 id 为对应句柄表的整数键。
- **仍不强制 detail 的类别**：encode（解析/编解码失败）、state（时序/取值范围/枚举/成对参数）、divzero、runtime（宿主外部失败/未知指令/步数深度上限）仍以类别码 + message 为准；bounds 越界保持 index/length。模块级辅助函数同样经运行时延迟解析取类型标签。
- 覆盖统计：VM 内 206 处运行时抛错，154 处附结构化 detail；type 116、handle 30、bounds 5、undefined 3、state 2、divzero 2。

## 24. v0.51 补充：运行时类别码与编译期诊断码对照索引

两类错误通道并列在 facts 中：`diagnostic_errors`（编译期 `E_*` 静态诊断）与 `runtime_errors`（运行时类别码）。下表按问题主题对齐，供人或 AI 在生成、检查、修复时定位对应码。

### 24.1 运行时类别 → 编译期诊断码

| 运行时 code | 含义 | detail 字段 | 可能对应的编译期码 |
| --- | --- | --- | --- |
| `type` | 实参/算子/取值类型不符 | `expected` / `found`（单值或多值数组） | `E_TYPE_MISMATCH`、`E_ANY_UNNARROWED`、`E_BRANCH_TYPE`、`E_FIELD_MISSING` |
| `bounds` | 下标/偏移越界 | `index` / `length` | 无（运行期长度/下标，静态不可知） |
| `handle` | 句柄无效、已关闭或不存在 | `handle_id` / `found` | `E_CAPABILITY`（副作用档位未声明的前置拦截） |
| `undefined` | 未定义函数/变量/缺键 | `name` 或 `key` | `E_UNDEFINED` |
| `divzero` | 除零 / 取模基数为零 | — | 无 |
| `encode` | 字符串/编解码/解析失败 | — | `E_PARSE`（源码解析侧）；外部输入解析无编译期码 |
| `state` | 调用时序/取值范围/枚举/成对参数不合法 | — | `E_MATCH_EXHAUSTIVE`（穷尽匹配侧） |
| `runtime` | 兜底：宿主外部失败、未知指令、步数/深度上限 | — | `E_LOAD`（多文件链接侧） |

### 24.2 编译期诊断码 → 运行时类别

| 编译期 code | 含义 | 失败阶段 | 漏过静态检查后可能落到的运行时 code |
| --- | --- | --- | --- |
| `E_PARSE` | 语法/词法/形式不合法 | 解析 | `runtime`（输入侧为 `encode`） |
| `E_SIGNATURE` | 签名/命名冲突、标注缺失、变体重复 | 签名检查 | `type` / `undefined` |
| `E_FIELD_MISSING` | 结构体字段不存在或对象非结构体 | 类型检查 | `type` |
| `E_TYPE_MISMATCH` | 实参/分支/算子类型不一致（带 expected/found） | 类型检查 | `type` |
| `E_UNDEFINED` | 未定义函数/变量/标识符 | 符号检查 | `undefined` |
| `E_BRANCH_TYPE` | if/match 各分支返回类型不兼容 | 类型检查 | `type` |
| `E_CAPABILITY` | 用到未在 `(needs ...)` 声明的副作用档位 | 能力检查 | `handle` / `state` |
| `E_MATCH_EXHAUSTIVE` | result/enum 匹配缺臂、重复或不穷尽 | 穷尽检查 | `state` / `undefined`（unwrap/取缺键） |
| `E_ANY_UNNARROWED` | `any` 进入运算前未显式收窄 | 窄化检查 | `type` |
| `E_LOAD` | import 打不开、循环导入或链接失败 | 加载链接 | `runtime` |

### 24.3 使用约定

- 编译期码在 `cli.py` 输出的 `diagnostics` 中逐条给出；运行时码在 `run.py` stderr 与 `--test` 结果中以 `jig/runtime-error` 对象给出。
- 对照表是主题级映射，不是一一对应：同一主题在编译期被拦截时不产生运行时错误；静态放行后到运行期才暴露时，按实际取值归类。
- 机器可读目录以 facts 内 `diagnostic_errors` / `runtime_errors` 为准，本表为人工索引，二者描述/建议字段保持单一来源（`errors.py`）。

## 25. v0.52：state / encode 类结构化 detail 细化

在 type/handle/bounds/undefined 既有 detail 约定之外，把 `state` 与 `encode` 两类运行时错误补上可机读字段，便于 AI 程序化解析约束名、取值与编解码格式。

### 25.1 state 类 detail 约定

统一以 `constraint` 标识约束名，再附约束相关取值；类别仍为 `state`。

| constraint | 含义 | 附加字段 |
|---|---|---|
| `even-pairs` | map 构造键值成对、参数须为偶数 | `count`（实参个数） |
| `lo<hi` | 随机区间下界须小于上界 | `lo`、`hi` |
| `enum` | 取值须落在合法枚举内 | `allowed`（合法值数组）、`got`（实际值） |
| `comparable-elements` | 数组元素须同类型可比较 | `allowed`（允许的元素类型） |
| `non-negative` | 数值/位移/小数位数须非负 | `value`（普通数值）或 `shift`（位移量） |
| `call-depth` | 调用深度达到上限 | `limit`（深度上限） |
| `channel-open` | 通道已关闭，不可再发送 | 无附加字段 |
| `builtin-not-callable-value` | 内置名不可作为函数值传参 | 无附加字段 |

### 25.2 encode 类 detail 约定

统一以 `format` 标识编解码格式，`stage` 标识所处阶段；类别仍为 `encode`。

| format | stage | 触发点 |
|---|---|---|
| `date` | `encode` | 日期格式化（`date-format`）失败 |
| `csv` | `parse` | CSV 行解析失败（`csv-parse-line`） |
| `json` | `encode` | JSON 序列化（`json-dumps` / `json-dumps-indent`）失败 |
| `utf-8` | `decode` | 字节串不是合法 UTF-8（`bytes-to-string`） |

### 25.3 归类与拆分调整

- 闭包捕获失败（自由变量不在当前作用域）改归 `undefined`，detail 带 `name`；原 state 兜底仅作用于未显式归类的同类残留。
- 类型不符与取值约束拆开：同一参数先判类型（不符走 `type`，带 `expected`/`found`），再判非负等取值约束（违例走 `state`，带 `constraint`/`value`）。典型点：`sleep-ms`、`fmt-float`。
- result 侧 `err` 字符串消息、宿主外部失败（ffi-call/ffi-buf、未知指令、步数上限）维持 `runtime`，不并入本批 detail 约定。

## 26. v0.53：测试套件与最小 CI

把已有测试机制落成可执行资产，并加一条无第三方依赖的 CI，消除"无测试用例、无 CI 证据"的工程化短板。

### 26.1 测试套件（`tests/`）

- 顶层 `(test <name> <body>)` 由 codegen 生成为 `$test_<name>` 函数；断言原语 `assert-eq` 比较两值，不等即抛结构化运行时错误并记入 `vm.asserts`。
- `run.py --test` 逐条跑用例：每条独立 VM，固定 `seed=0`、独立步数与调用帧、注入 `MemFS`；输出 `jig/test-results`（`total` / `failed` / 每条 `asserts`），有失败退出码 1。
- 覆盖范围：标准库七模块（math/string/array/map/float-math/fmt/json）核心函数，以及核心语义——`result`（ok/err/is-ok/unwrap/match 穷尽）、`enum` 无载荷与多载荷变体、match 分派、固定种子可复现、MemFS 读写往返与缺键隔离。

### 26.2 CI（`.github/workflows/ci.yml`）

- 触发：push / PR 到 `main`；环境 ubuntu-latest + Python 3.12，无 `pip install`。
- 三步：全模块导入；`lib/` 与 `tests/` 经 `cli.py` 静态 0 诊断；`tests/` 经 `run.py --test` 全绿。任一非零退出码即失败。
- 运行时错误归类/码表仍以 facts 目录与 §24/§25 约定为准；致命运行时错误不进入 result 的 `err` 侧，故不在套件中断言抛错分支。

## 27. v0.55：代码镜像（prog 快照）

把 codegen 产出的纯数据 `prog` 固化成 JSON 镜像文件，运行时跳过 parse / check / codegen 直接载入建 VM 执行。对应 SBCL core image 的"代码快照"一档；**仅固化已编译代码与纯数据表，不含活对象堆转储**。

### 27.1 镜像结构（`jig/image`，schema version 1）

- `schema` / `version`：加载时校验，不符或缺 `functions` 抛 `LoadError`（退出码 2）。
- `entry` / `functions` / `structs` / `enums` / `exports`：还原后的 prog 主体。
- `meta.source`：来源文件名；不写易变时间戳，保证同一源码两次构建的镜像可复现。

### 27.2 命令

- `jig build <源.jig> [-o 镜像.jigimg]`：load → check（有诊断不生成镜像，退出 1）→ codegen → 落盘；默认输出同目录 `<名>.jigimg`。
- `jig run-image <镜像.jigimg> [args...]`，或 `jig <镜像.jigimg>` 按 `.jigimg` 后缀识别；载入后跳过前端直接 `VM(prog).run()`。
- 底层入口：`run.py build` / `run.py --image`；镜像模块 `src/image.py`（`dump_image` / `load_image`）。

### 27.3 边界与定位

- **不固化活资源**：文件句柄、线程、通道、锁、FFI 句柄、缓冲、数据库连接等绑定 Python 进程的运行中途状态不可跨进程转储，加载时由 VM 重建为空。
- **不是原生单文件**：受"放弃 native/C 后端"约束，镜像加载后仍由 Python VM 解释字节码，不生成机器码。
- **性能定位**：镜像只省前端 parse/check/codegen 一段；实测进程级仅省约 1%~5%，Python 解释器启动、模块导入、VM 解释执行三笔固定成本都省不掉。价值在编译产物固化/分发、批量省重复前端编译、锁定编译结果，而非启动提速。

