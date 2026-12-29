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
