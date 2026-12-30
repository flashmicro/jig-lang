# Jig —— AI 友好语言

**Jig**（夹具）是一门独立设计的 Lisp 系栈式字节码语言，宿主实现为 Python 3，源码后缀 `.jig`。
定位：纯 AI 生成/维护，不为人读可读性妥协；后端为最简栈式虚拟机（自带字节码 + 解释器），不做 native/C 代码生成与后端优化。

## 目录结构

| 目录 | 内容 |
| --- | --- |
| `src/` | 编译器全链路：解析 → 签名检查 → facts dump → 字节码生成 → VM 解释器 → 多文件链接 → CLI / 执行入口 → 代码镜像序列化；含可注入 FS 后端（宿主 / 内存测试隔离） |
| `lib/` | 通用标准库：`math` / `string` / `array` / `map` / `fmt` / `json` / `float-math` / `recall` |
| `jig` | 短命令包装器：分发到 `src/run.py` / `src/cli.py`，可软链进 PATH |
| `tests/` | 测试套件：`(test ...)` 用例 + 镜像往返 Python 回归，`run.py --test` 逐条独立 VM 运行 |
| `.github/workflows/` | CI：导入检查、静态 0 诊断、测试套件全绿 |
| `design-v0.1.md` | 设计草案 |

## 快速上手

环境：Python 3（无第三方依赖）。

仓库根带 `jig` 包装器，短命令等价于底层入口：

```bash
# 安装为全局命令（软链到 PATH 目录；仅需一次）
ln -s "$(pwd)/jig" ~/.local/bin/jig

jig <源文件.jig> [参数 ...]   # 编译并执行 main
jig check <源文件.jig>        # 解析 + 签名检查，输出 facts JSON
jig test <源文件.jig>         # 跑文件内全部 (test ...) 用例
jig build <源文件.jig> [-o img.jigimg]  # 编译导出代码镜像
jig run-image <img.jigimg> [参数 ...]   # 载入镜像执行（跳过前端）
jig help                      # 查看帮助
```

不装包装器也可直接用底层入口：

```bash
python3 src/cli.py <源文件.jig>          # 解析 + 签名检查，输出 facts JSON
python3 src/run.py <源文件.jig> [参数]  # 编译并执行 main
python3 src/run.py --test <源文件.jig>  # 跑文件内全部 (test ...) 用例
python3 src/run.py build <源.jig> [-o 镜像.jigimg]   # 编译导出镜像
python3 src/run.py [--image] <镜像.jigimg> [参数]    # 载入镜像执行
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

## 测试与确定性

- **测试块**：顶层 `(test <name> (begin (assert-eq a b) ...))`；断言原语 `assert-eq` 比较两值，不等即抛结构化运行时错误。用例存于 `tests/`，`run.py --test <文件>` 逐条执行并输出 `jig/test-results`（`total` / `failed` / 每条 `asserts`）。
- **隔离与可复现**：每条用例在独立 VM 中运行——固定随机种子、独立步数与调用帧、注入内存文件系统 `MemFS`；用例互不污染、不读写宿主磁盘，同一输入两次结果一致。
- **确定性注入**：VM 构造支持 `clock`（虚拟时钟，注入后 `sleep-ms` 只推进时钟不真实睡眠）、`seed`（随机种子）、`fs`（`HostFS` 真实磁盘 / `MemFS` 内存后端）；`--test` 路径默认固定种子 + `MemFS`。
- **CI**：`.github/workflows/ci.yml` 在官方 Python 3.12 环境依次跑全模块导入、`lib/` 与 `tests/` 静态 0 诊断、测试套件全绿、镜像往返回归；项目无第三方依赖。

## 代码镜像

`jig build` 把已编译的 `prog` 固化成 `.jigimg` JSON，`jig run-image` 载入后跳过 parse/check/codegen 直接执行。

- **只固化代码与纯数据表**：句柄、线程、通道、锁、FFI、缓冲、连接等活资源不转储，加载时重建为空；不做原生单文件（受放弃 native/C 后端约束）。
- **性能定位**：仅省前端编译一段，进程级约 1%~5%；解释器启动、模块导入、VM 解释执行省不掉。价值在编译产物固化/分发、批量省重复编译、锁定编译结果，而非启动提速。详见 `design-v0.1.md` §27。

## 标准库

- `math.jig`：整数数学（square/max/min/abs/clamp/sign/pow-int/gcd/is-even 等）。
- `string.jig`：字符串工具（join/repeat/str-slice/str-index/str-replace/str-count/str-pad-*/str-lines 等）。
- `array.jig`：数组工具（sum/avg/max-of/min-of/arr-slice/arr-reverse/sort/arr-join/arr-map/arr-filter/arr-reduce 等，泛型）。
- `map.jig`：字典工具（map-count/map-is-empty/map-values/map-get-or/map-merge/map-keys-sorted/map-dump-lines）。
- `fmt.jig`：数值定点格式化（fmt-fixed/pct/as-float）。
- `json.jig`：JSON 缩进输出（dumps/pretty）。
- `float-math.jig`：纯 Jig 浮点数学（sin/cos/sqrt/atan/acos/atan2 等，泰勒展开，零 FFI）。
- `recall.jig`：主库档案上下文检索（只读）。单档案：`recall-ask` 进展摘要、`recall-history` 变更时间线、`recall-verify` 验收核对表、`recall-inspect` 决策链、`recall-experiments` 失败记录、`recall-preference` 偏好条目、`recall-supersede` 取代边；跨档案：`recall-quote` 关键词原话召回（frontmatter 标量 + 嵌套列表行内字段 + body markdown 小节，字段权重加权计分降序）、`recall-restore-check` 查取代旧条目的新条目、`recall-supersede-chain` 取代关系链（双向、环路保护）。读不到/解析失败返回结构化错误码，缺段/无命中返回空数组或空边。

## 明确放弃

语法糖、惯用法、宏、运算符重载、隐式转换、效果类型、所有权、宿主语言语法兼容、native/C 代码生成、后端优化。
