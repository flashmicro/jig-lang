# Jig —— AI 友好语言

**Jig**（夹具）是一门独立设计的 Lisp 系栈式字节码语言，宿主实现为 Python 3，源码后缀 `.jig`。
定位：纯 AI 生成/维护，不为人读可读性妥协；后端为最简栈式虚拟机（自带字节码 + 解释器），不做 native/C 代码生成与后端优化。

## 目录结构

| 目录 | 内容 |
| --- | --- |
| `src/` | 编译器全链路：解析 → 签名检查 → facts dump → 字节码生成 → VM 解释器 → 多文件链接 → CLI / 执行入口；含可注入 FS 后端（宿主 / 内存测试隔离） |
| `lib/` | 通用标准库：`math` / `string` / `array` / `map` / `fmt` / `json` / `float-math` |
| `design-v0.1.md` | 设计草案 |

## 快速上手

环境：Python 3（无第三方依赖）。

```bash
# 解析 + 签名检查，输出 facts JSON
python3 src/cli.py <源文件.jig>

# 编译并执行 main（可传参数）
python3 src/run.py <源文件.jig> [参数 ...]
```

最小示例：

```jig
(fn add (a: int) (b: int) -> int
  (begin (+ a b)))

(fn main () -> unit
  (let r (add 2 3))
  (print r))
```

引入标准库（同目录相对路径，无别名时扁平合并，直接调用库内函数名）：

```jig
(import "lib/array.jig")
(import "lib/string.jig")

(fn main () -> unit
  (let xs (array 1 2 3 4))
  (print (sum xs))
  (print (join ", " (arr-map (lambda (x: int) -> string (to-string (* x 2))) xs))))
```

## 语言要点

- **类型**：基础 `int` `float` `bool` `unit` `string`；复合 `struct`、`enum`、`(array T)`、`(result T E)`、`map`。函数参数/返回与 struct 字段必须标注，局部类型可推断；不做隐式转换。
- **控制流**：前缀写法 `(f a b)`；`if` 两分支类型兼容；`while` 条件 bool；`let` 局部绑定；`begin` 块分组；字段访问 `(. x p)`。
- **结果类型**：`ok v` / `err e` 构造，`is-ok` 判断，`unwrap` / `unwrap-err` 取值；失败不中断的控制流需两侧并存。
- **枚举与匹配**：`(enum Color (red) (green n: int) (rect w: float h: float))` 定义枚举变体（可带多个载荷字段）；`match` 可对 `result`（ok/err）或枚举变体做穷尽分支匹配，带载荷臂 `(green n) body` / `(rect w h) body` 按序解包绑定，缺分支/重复/类型不一致在检查期报错。
- **一等函数**：lambda 字面量、闭包（按引用捕获 cell）、函数值可作为参数/返回与字典值。
- **集合与二进制**：可变数组、字典、`bytes` 值表示、游标式流读、流式二进制读。

## 错误诊断

- `cli.py` 输出 facts，含静态目录 `diagnostic_errors`（编译期 `E_*` 码）与 `runtime_errors`（运行时类别码）；本次具体诊断在 `diagnostics`，运行时错误在 `run.py` stderr / `--test` 结果中以 `jig/runtime-error` 对象给出。
- 两类码的主题对照索引见 `design-v0.1.md` §24；运行时 detail 约定：`type` 带 `expected/found`，`bounds` 带 `index/length`，`handle` 带 `handle_id`，`undefined` 带 `name/key`；`state` 带 `constraint` 及取值（`lo/hi/allowed/got/value/shift/limit/count` 等），`encode` 带 `format` 与 `stage`（详见 §25）。

## 标准库

- `math.jig`：整数数学（square/max/min/abs/clamp/sign/pow-int/gcd/is-even 等）。
- `string.jig`：字符串工具（join/repeat/str-slice/str-index/str-replace/str-count/str-pad-*/str-lines 等）。
- `array.jig`：数组工具（sum/avg/max-of/min-of/arr-slice/arr-reverse/sort/arr-join/arr-map/arr-filter/arr-reduce 等，泛型）。
- `map.jig`：字典工具（map-count/map-is-empty/map-values/map-get-or/map-merge/map-keys-sorted/map-dump-lines）。
- `fmt.jig`：数值定点格式化（fmt-fixed/pct/as-float）。
- `json.jig`：JSON 缩进输出（dumps/pretty）。
- `float-math.jig`：纯 Jig 浮点数学（sin/cos/sqrt/atan/acos/atan2 等，泰勒展开，零 FFI）。

## 明确放弃

语法糖、惯用法、宏、运算符重载、隐式转换、效果类型、所有权、宿主语言语法兼容、native/C 代码生成、后端优化。
