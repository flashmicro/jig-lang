# 编译器全链路：解析 → 签名检查 → 字节码 → VM

## 文件

- `parse.py`：词法分析（tokenize）+ S-expression 解析（Parser），输出 dict AST。
- `check.py`：符号表登记、类型核对、结构化诊断、事实 dump。
- `codegen.py`：AST → 栈式字节码（相对跳转）。
- `vm.py`：栈式字节码解释器，含调用栈、结构体值、内置原语、argv。
- `dump.py`：facts 序列化，固定 schema 名 `jig/facts`、version 2，JSON 缩进。
- `loader.py`：多文件链接，递归解析 `import`、去重、循环检测，合并为单模块 AST。
- `cli.py`：命令行入口，`python3 cli.py <源文件>` 输出 facts JSON。
- `run.py`：执行入口，`python3 run.py <源文件> [参数 ...]`，调 main、接真实 stdout 与退出码。

## 运行

```bash
python3 cli.py src.jig         # 解析 + 类型检查，输出 facts JSON
python3 run.py src.jig arg...  # 编译并执行 main
```

## 第一层（parse.py）

- 顶层：`fn` / `struct` / `export` / `test` / `import`。
- 函数签名：参数 `(a: T)`、返回类型 `-> T`；空 `()` 无参；缺类型标注容错为 `?`。
- 表达式：字面量、标识符、调用、`if`、`while`、`let`、`begin` 块、字段访问 `(. x p)`。

## 第二层（check.py）

- 类型集：`int` / `float` / `bool` / `unit` / `string` / `bytes` / struct 名 / `(array T)` / `(map K V)` / `(result T E)` / `(func (T...) -> R)`；`num` 匹配 int/float；`any`/`_` 为通配，`(array)` 空字面量推断成 `array<_>`。
- 内置算子：`+ - * div` 接受 `num`；`mod` 仅 int；`eq ne` 任意相等；`lt le ge` 接受 `num`；`not` 仅 bool；`and`/`or` 至少 2 参、逐个 bool、短路；`ok err is-ok unwrap unwrap-err` 走结果类型。
- 泛型函数：`(fn id [T] (x: T) -> T ...)`，调用点按实参结构化匹配实例化；`unify`/`subst` 支持裸类型参数、`array<>`、`map<>`、`func<>` 逐位合一；facts 函数带 `tparams`。
- 解构绑定：`(let [a b] arr)` 数组位置解构；`(let (Point x y) p)` 结构体位置解构。
- 诊断码：`E_TYPE_MISMATCH` / `E_UNDEFINED` / `E_FIELD_MISSING` / `E_BRANCH_TYPE` / `E_SIGNATURE` / `E_PARSE`。
- facts 顶层：`schema` / `version` / `module` / `functions` / `structs` / `calls` / `diagnostics`；`loc` 统一为 `{start,end}` 对象。

## 第三层（codegen.py + vm.py）

- 帧：locals dict + 操作数栈 + 调用栈（含保存调用方栈）。
- 结构体值：`("struct", name, {field: value})`。
- 内置原语：`print` 输出；`assert-eq` 记录断言，不等则抛运行时错误；`argv` 按 int 索引取参数字符串。
- test 块编译为 `$test_<name>` 函数，可单独调用。
- 入口 `main`；返回 int 作退出码，unit/None 为 0；内置名保留，用户函数不得重名。

## 已知限制

- 缺类型标注会级联出次要 E_TYPE_MISMATCH；主错误码判定正确。
- 导入别名：`(import "路径" as 别名)`，被导入模块 fn/struct 加 `别名.` 前缀，调用点 `别名.函数`；未做命名空间嵌套与选择性导入。
- 仍未做：result/枚举的全模式匹配分支（解构仅 struct/数组位置绑定）、泛型约束/泛型结构体/高阶类型、效果类型、所有权、优化；仍无随机寻址 seek（只能顺序读）。
- IO 错误走 result：文件/目录系统错误均压 `err`，不抛 VM 异常。
- 递归可用，但未做尾调用优化。

## AST 节点 kind

`module` / `fn` / `param` / `struct` / `field` / `type` / `block` / `call` / `let`（带 `pattern`：ident/array/struct）/ `if` / `while` / `field-access` / `ident-ref` / `literal`。
