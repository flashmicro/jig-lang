# Jig 变更记录

## v0.55：代码镜像（prog 快照）

把 codegen 产出的纯数据 `prog` 固化成 JSON 镜像，运行时跳过 parse/check/codegen 直接载入执行。

### 新增
- `src/image.py`：`jig/image` schema v1 打包/落盘/还原，加载时校验 schema/版本/缺字段，坏镜像抛 `LoadError`。
- `run.py` 两个入口：
  - `build <源.jig> [-o 镜像.jigimg]`：有诊断不生成镜像；默认输出同目录 `<名>.jigimg`。
  - `--image <镜像.jigimg>` / 按 `.jigimg` 后缀识别：载入后直接建 VM 执行。
- `jig` 包装器加 `build` / `run-image` 子命令，裸 `.jigimg` 按后缀走镜像。
- `tests/test_image.py`：镜像字段往返一致、可执行、四类坏镜像校验；CI 增一步执行。

### 改动文件
- 新增 `src/image.py`、`tests/test_image.py`
- `src/run.py`、`jig`、`.github/workflows/ci.yml`、`README.md`、`design-v0.1.md`

### 边界
- 仅固化已编译代码与纯数据表；句柄/线程/通道/锁/FFI/缓冲/连接等活资源不转储，加载重建为空；不做原生单文件。
- 进程级仅省前端编译约 1%~5%；解释器启动、模块导入、VM 解释执行三笔固定成本省不掉。

### 校验
- 全模块导入通过；七库 + 8 个 `.jig` 用例 cli 0 诊断、`--test` failed=0；镜像脚本 12 条断言全绿；build→run-image 往返结果与直接运行一致。

## v0.54：短命令包装器 `jig`

仓库根新增可执行包装器，把 `python3 src/run.py` / `src/cli.py` 收成短命令；软链进 PATH 后可任意目录调用。

### 新增
- `jig` 脚本（shebang `python3`，按 `realpath` 定位 `src/`，兼容软链）：
  - `jig <file> [args...]` / `jig run <file> [args...]`：编译执行 main
  - `jig check <file>`：facts 静态检查
  - `jig test <file>`：跑测试套件
  - `jig help`：帮助；退出码透传底层入口。
- README 快速上手补包装器用法与软链安装说明。

### 改动文件
- README.md（目录表、快速上手）
- 新增 `jig`

### 校验
- 全模块导入通过；七库 + 41 条用例 cli 0 诊断、`--test` failed=0；跨目录 check/test/执行与错误退出码 1 均验证。

## v0.53：测试套件与最小 CI

把已有测试机制落成可执行用例资产，并加一条无第三方依赖的 CI。

### 新增
- `tests/` 测试套件：math/string/array/map/float-math/fmt/json 七库核心函数 + result/enum/match 核心语义、固定种子复现、MemFS 隔离，共 8 个用例文件、41 条断言用例。
- `.github/workflows/ci.yml`：Python 3.12，依次跑全模块导入、`lib/`+`tests/` 静态 0 诊断、`--test` 套件全绿。

### 改动文件
- README.md（目录表、`--test` 用法、测试与确定性小节）
- design-v0.1.md 补第 26 节
- 新增 tests/*.jig、.github/workflows/ci.yml

### 校验
- 8 个测试文件 cli 均 0 诊断；`--test` 41 用例 failed=0；全模块导入通过。

## v0.52：state / encode 类结构化 detail 细化

为 `state`（取值/时序约束）与 `encode`（编解码/解析）两类运行时错误补可机读 detail 字段，对齐 type/handle/bounds/undefined 既有约定。

### 新增
- state detail：`constraint` 约束名 + 取值——`even-pairs`/`lo<hi`/`enum`/`comparable-elements`/`non-negative`/`call-depth`/`channel-open`/`builtin-not-callable-value`，附 `count`/`lo`/`hi`/`allowed`/`got`/`value`/`shift`/`limit`。
- encode detail：`format`（date/csv/json/utf-8）+ `stage`（encode/parse/decode）。
- 闭包捕获不在作用域改归 `undefined`（带 `name`）；类型不符与非负取值约束拆分（type 与 state 分流）。

### 改动文件
- src/vm.py（state/encode/undefined 抛错点补 detail、类型与约束拆分）
- design-v0.1.md 补第 25 节

### 校验
- 7 个标准库 check 均 0 诊断；导入全模块通过；rand-int 范围约束实测输出 state + detail。

## v0.51：错误码人工对照索引文档

补运行时类别码与编译期 `E_*` 诊断码的主题对照索引，对齐 facts 两条错误通道。

### 新增
- design §24 两张对照表：运行时类别 → 编译期码（含 detail 字段）；编译期码 → 运行时类别（含失败阶段）。
- 明确对照表为主题级映射、非一一对应；机器可读目录以 facts `diagnostic_errors` / `runtime_errors` 为准。

### 改动文件
- design-v0.1.md 补第 24 节

### 校验
- 7 个标准库 check 均 0 诊断；索引码值与 errors.py 目录一致。

## v0.50：外围原语 type/handle detail 收尾

把结构化 detail 扩到 FS/归档/编码/sqlite/网络/FFI/正则/时间等外围原语，运行时类型与句柄错误基本可机读定位。

### 新增
- 外围 type 补 expected/found：时间/随机、zip/tar、sqlite 参数与 SQL/数组、时钟/睡眠、FS 与锁、buf 写入、正则、HTTP 头/URL、JSON/YAML、路径拼接、位运算、日志等级、arg-parse 键值等；联合类型用 `|` 连接，字符串数组记 `array<string>`。
- 外围 handle 补 handle_id + found：sqlite/ffi/buf/mmap/view/socket/通道/线程/锁。
- encode/state/divzero/runtime 仍以类别码 + message 为准；bounds 保持 index/length。

### 改动文件
- src/vm.py 外围批次补 detail
- design-v0.1.md 补第 23 节

### 校验
- 7 个标准库 check 均 0 诊断；AST 统计 206 处抛错中 154 处带 detail（type 116 / handle 30 / bounds 5 / undefined 3 / state 2 / divzero 2）；实测 re-match 传数字输出 found=[int,int]。

## v0.49：核心数据结构与字符串/bytes 路径 type detail 扩面

把 v0.48 的结构化 detail 从高频点扩到核心数据结构与基础字符串/bytes 原语。

### 新增
- 补 expected/found：map-set/has/keys、arr-contains、sort、arg-parse 选项表、strlen/split/contains/starts/ends/trim/lower/upper、parse-int/parse-float、bytes-from-string/len/slice/concat、to-bytes、call 函数值、字段访问结构体。
- 多值原语 `found` 为类型标签数组（按实参顺序），单值为类型字符串。

### 改动文件
- src/vm.py 扩面补 detail
- design-v0.1.md 补第 22 节

### 校验
- 7 个标准库 check 均 0 诊断；any 路径实测 `strlen 123` → expected=string/found=int，`str-split 1 2` → found=[int,int]。外围 FS/归档/编码/sqlite/网络/FFI 批次留待后续。

## v0.48：高频 type/handle 错误补结构化 detail

运行时错误在类别码之外，为高频类型不符与句柄错误补充可机读的结构化字段，便于 AI 程序化定位并自动修复。

### 新增
- **类型标签辅助**：`VM.type_name(v)` 返回运行时值的 Jig 类型标签。
- **type 类 detail**：`{"expected": <类型>, "found": <实际类型>}`，覆盖数组下标/写入/长度、map 取值与键、字符串/bytes 下标、布尔取反、to-int/to-float、bytes-to-string。
- **handle 类 detail**：非句柄传入带 expected/found；种类不符带 expected/found/handle_id；已关闭/不存在带 handle_id。

### 改动文件
- src/vm.py 新增 type_name 并为高频抛错点补 detail
- design-v0.1.md 补第 21 节

### 校验
- 7 个标准库 check 均 0 诊断；实测 to-int 传字符串输出 `type` + `detail.expected=number / found=string`，退出码 1。

## v0.47：编译期诊断码目录入 facts

补齐与运行时错误目录对称的编译期诊断码静态目录，facts 元数据三分齐备（API / 编译诊断 / 运行时错误）。

### 新增
- **diagnostic_errors 目录**：十个 `E_*` 诊断码（E_PARSE/E_SIGNATURE/E_FIELD_MISSING/E_TYPE_MISMATCH/E_UNDEFINED/E_BRANCH_TYPE/E_CAPABILITY/E_MATCH_EXHAUSTIVE/E_ANY_UNNARROWED/E_LOAD）的描述与建议，固定顺序输出。
- 与 `runtime_errors` 并列于 facts；实际诊断 code 均可在目录中查到。schema 升至 v10。

### 改动文件
- src/errors.py 新增编译期诊断码目录
- src/check.py facts 输出 diagnostic_errors
- src/dump.py schema v10
- design-v0.1.md 补第 20 节

### 校验
- 7 个标准库 check 均 0 诊断；诊断码目录 10 类、运行时类别 8 类；实测 E_UNDEFINED 可被目录覆盖。

## v0.46：错误类别元数据入 facts 并附修复建议

把运行时错误的类别描述与修复建议抽成单一来源，运行时出口与 facts 对照表共用。

### 新增
- **errors.py**：八类运行时错误的 `code / description / suggestion` 单一来源；vm 基类与 check facts 共用。
- **错误带建议**：`to_dict()` 按类别附 `suggestion` 通用修复建议；普通执行与 `--test` 出口随之带上。
- **facts 对照表**：新增 `runtime_errors` 数组（固定顺序八类）；schema 升至 v9。

### 改动文件
- src/errors.py 新增类别元数据目录
- src/vm.py 复用 errors 元数据；`to_dict()` 附 suggestion
- src/check.py facts 输出 runtime_errors
- src/dump.py schema v9
- design-v0.1.md 补第 19 节

### 校验
- 7 个标准库 check 均 0 诊断；facts `runtime_errors` 8 类齐全；除零等错误出口携带对应建议。

## v0.45：运行时错误关键词兜底归类

在 v0.44 结构化基类上补一层消息推断，剩余抛错点无需逐点改写即获得错误类别码。

### 新增
- **推断兜底**：`VMRuntimeError` 的 `code` 改为可选；未指定时按消息关键词归入 `bounds / undefined / divzero / handle / encode / state / type`，不命中归 `runtime`；显式类别优先。
- **规则顺序**：除零 → 越界 → 未定义/缺键 → 句柄 → 编码解析 → 状态时序 → 类型不符 → 兜底；句柄/编码/状态各有独立关键词表，避免被类型词误吞。
- 已显式打标并带 detail 的路径保持不变；宿主/外部操作失败（sqlite/ffi/buf 分配）归 `runtime`，不硬塞编码类。

### 改动文件
- src/vm.py 基类加 `_infer_code` 关键词归类；`code` 默认 `None` 走推断
- design-v0.1.md 补第 18 节

### 校验
- 7 个标准库 check 均无诊断；20 条代表消息推断归类全部正确；显式 code 优先、`to_dict()` 输出核验通过。

## v0.44：运行时错误结构化（类别码 + 机读字段）

把 VM 致命运行时异常从裸字符串升级为带类别码的结构化错误，补齐"运行→报错→AI 程序化解析→自动修复"闭环的最后一环。

### 新增
- **错误类别码**：`VMRuntimeError(message, code, detail)`，code 限定 `type / bounds / handle / undefined / divzero / encode / state / runtime` 八类；`to_dict()` 输出 `{code, message, detail?}`。
- **高频路径打标**：越界（数组/字符串/bytes/argv，detail 带 index/length）、缺键/未定义（detail 带 name/key）、除零/取模、类型不符、map 键值不成对、调用过深；其余暂归兜底 `runtime`。
- **结构化出口**：普通执行 stderr 输出 `jig/runtime-error` JSON；`--test` 结果 `error` 改为对象，与编译期 facts 诊断对齐。

### 改动文件
- src/vm.py 异常基类加 code/detail/to_dict；高频抛错点打标；移除一处 INDEX 越界调试残留
- src/run.py 普通执行与 `--test` 输出结构化运行时错误
- design-v0.1.md 补第 17 节

### 校验
- 7 个标准库 check 均无诊断；越界/除零/缺键三类错误实测输出正确类别码与 detail；失败测试用例结果 error 为结构化对象。

## v0.43：可注入文件系统后端与内存测试隔离

文件读写/目录/元数据原语下沉到可替换的 FS 后端；`--test` 每条用例注入全新内存 FS，互不污染、不碰宿主磁盘，配合既有虚拟时钟与固定种子完成确定性测试闭环。

### 新增
- **FS 后端抽象**：新增 `src/fsbackend.py`。`HostFS` 封装既有宿主 OS 调用（行为与上一版一致）；`MemFS` 用字典存文件 bytes、集合存目录，覆盖读文本/字节/有损读、写文本/字节/追加、原子写（内存侧简化为直写）、列目录/递归列举、建目录（含 parents）、删文件/删空目录、拷贝、存在性/文件/目录判定/大小/真实路径；文件锁在内存后端为 no-op 成功。
- **VM 注入点**：`VM(..., fs=)` 构造参数，默认 `HostFS()`；全部文件/目录/元数据原语改走 `self.fs`，不再在 VM 内直接调 `os`/`open`/`shutil`。
- **测试隔离**：`run.py --test` 每条用例独立 `MemFS()`，用例之间文件系统互不污染；内存后端不支持符号链接、mtime 等宿主专属能力，调用转 `err` 结果而非崩溃。

### 改动文件
- src/fsbackend.py 新增 HostFS / MemFS 后端
- src/vm.py 构造注入 `fs`；文件/目录/元数据原语改走后端
- src/run.py `--test` 用例注入内存 FS
- design-v0.1.md 补第 16 节

### 校验
- 7 个标准库文件 check 均无诊断；内存 FS 读写/追加/目录递归/类型判定/用例隔离 5 条用例全绿。
- HostFS 与 MemFS 核心读写/追加/列举/大小行为冒烟一致。

## v0.42：跨模块符号来源标注

facts 给函数/结构体/枚举标注来源文件，候选补全携带来源，便于 AI 区分本地定义与导入符号、按模块检索。

### 新增
- **来源标注**：loader 给顶层 `fn`/`struct`/`enum` 打 `source`（来源文件名）；facts `functions`/`structs`/`enums` 每项输出 `source`（本模块为入口文件名，导入为库文件名）。
- **候选带来源**：`E_UNDEFINED` 候选 `related` 项新增 `source` 字段；库函数标其来源库文件，内置算子/原语为 `null`。
- 跨模块导入的库函数/结构/枚举已纳入符号表与候选池（扁平合并既有行为），本轮补齐来源可检索性。facts schema 升至 v8。

### 改动文件
- src/loader.py   顶层符号打 source 来源文件
- src/check.py    登记并输出 source；候选 related 带 source
- src/dump.py     facts schema v8
- design-v0.1.md 补第 15 节

### 校验
- 7 个标准库文件 check 均无诊断；既有 enum/result 能力回归通过。
- 导入库函数 facts 标库文件名，本模块函数标入口文件名；拼错库函数候选带正确来源。

## v0.41：枚举变体多载荷

变体可携带多个命名字段，`match` 臂按字段顺序逐一绑定并窄化，sum type 闭合到多字段场景。

### 新增
- **多载荷变体**：定义 `(rect w: float h: float)`，支持任意多个命名字段；构造逐参校验个数与类型。
- **臂多变量绑定**：`(rect w h) body` 按字段顺序绑定 `w`、`h` 并窄化；绑定变量个数不符、带载荷未绑、无载荷误绑均报 `E_TYPE_MISMATCH`。
- **运行时值**：载荷存为列表 `("variant", enum, variant, [v1, v2, ...])`；展示 `Shape.rect(3.0, 4.0)`，无载荷 `Shape.point`；JSON `payload` 为列表。
- facts `enums.variants[].fields` 为 `{name, type}` 列表，schema 升至 v7。

### 改动文件
- src/parse.py   变体多字段解析；match 臂绑定改为变量列表
- src/check.py   字段列表登记、构造逐参校验、臂多变量绑定与个数诊断、facts 输出
- src/codegen.py 字段数登记；VARIANT_FIELD 按索引解包；free_in 多变量
- src/vm.py      载荷列表值表示、VARIANT_FIELD 指令、display 与 JSON 序列化
- src/dump.py    facts schema v7
- design-v0.1.md 补第 14 节

### 校验
- 7 个标准库文件 check 均无诊断；result match 既有能力回归通过。
- 两字段/单字段/无载荷混合正例正确；臂个数不符/构造缺参/未绑/误绑均被对应诊断拦截。
- `--test` 隔离执行多载荷枚举用例全绿。

## v0.40：API 签名目录与候选补全

把内置算子/原语签名纳入 facts 机器可读目录，未定义符号候选改为 top-3 结构化列表并带签名摘要，便于 AI 补全与错误恢复。

### 新增
- **原语签名目录**：facts 新增 `primitives` 段，合并内置算子（`op`）与原语（`prim`），每项 `{name, kind, params, returns}`。
- **候选结构化**：`E_UNDEFINED` 按编辑距离返回距离 ≤3 的前 3 个候选，写入 `related: [{name, signature, distance}]`；`signature` 为函数/原语/结构/枚举的签名摘要；`suggestion` 并列 top 候选。
- 候选池覆盖局部变量、用户函数、结构体、枚举、内置算子与原语。facts schema 升至 v6。

### 改动文件
- src/check.py   primitives 目录输出；_sig_of 签名摘要；_candidates top-3 结构化；两处 E_UNDEFINED 填 related
- src/dump.py     facts schema v6
- design-v0.1.md 补第 13 节

### 校验
- 7 个标准库文件 check 均无诊断，primitives 目录 174 项；既有 enum/result 能力回归通过。
- 拼错原语/函数名均返回 top 候选与签名摘要，距离与类型正确。

## v0.39：枚举变体带载荷

在 v0.38 无载荷枚举基础上，变体可携带单个载荷值，`match` 臂解包绑定并窄化类型，sum type 闭合。

### 新增
- **带载荷变体**：定义 `(circle r: float)`；构造 `(circle 3.0)` 校验实参个数与类型；无载荷变体仍写 `(point)`。
- **臂解包绑定**：`match` 有载荷臂 `(circle r) body` 把载荷绑定到 `r`，窄化为载荷类型；带载荷臂未绑变量报 `E_TYPE_MISMATCH`，无载荷臂绑变量同样拦截。
- **运行时值**：`("variant", enum, variant, payload)`，展示 `Shape.circle(3.0)` / `Shape.point`；JSON 序列化带 `payload` 字段。
- facts `enums.variants` 改为对象列表 `{name, payload}`，schema 升至 v5。

### 改动文件
- src/parse.py   变体载荷字段（名:类型）解析
- src/check.py   变体载荷类型登记、构造实参校验、臂绑定窄化与未绑诊断、facts 输出
- src/codegen.py NEW_VARIANT 带 arity；VARIANT_PAYLOAD 解包；free_in 过滤空绑定
- src/vm.py      四元组值表示、VARIANT_PAYLOAD 指令、display 与 JSON 序列化
- src/dump.py    facts schema v5
- design-v0.1.md 补第 12 节

### 校验
- 7 个标准库文件 check 均无诊断；result match 既有能力回归通过。
- 混合载荷正例三分支正确输出；缺载荷/类型不符/带载荷未绑/无载荷误绑均被对应诊断拦截。
- `--test` 隔离执行带载荷枚举用例全绿。

## v0.38：自定义枚举（enum）与变体穷尽匹配

补齐 `match` 的第二类求和类型：除内置 `result` 外，支持用户定义无载荷枚举，变体构造与穷尽分支匹配在编译期检查。

### 新增
- **枚举定义**：顶层 `(enum Color (red) (green) (blue))`；枚举名与结构体名冲突、跨枚举变体重名均报 `E_SIGNATURE`。
- **变体构造**：调用形式 `(red)` 构造变体值，无载荷；误传实参报 `E_TYPE_MISMATCH`。运行时值表示 `("variant", 枚举名, 变体名)`，展示为 `Color.red`。
- **枚举穷尽匹配**：`(match c (red) ...) (green) ...) (blue) ...)`；缺变体 / 重复变体 / 未知变体报 `E_MATCH_EXHAUSTIVE`；无载荷变体臂不允许绑定变量，否则 `E_TYPE_MISMATCH`；各臂返回类型不一致报 `E_BRANCH_TYPE`。
- facts 新增 `enums` 字段（枚举名 + 变体列表 + 位置），schema 升至 v4。

### 改动文件
- src/parse.py   enum 顶层定义、变体解析；match 臂绑定变量改为可选
- src/check.py   enums / variant_owner 登记；变体构造分流；check_match 泛化为 result / enum 两条路径
- src/codegen.py enums 登记入 prog；NEW_VARIANT 指令；枚举变体线性判别分支生成
- src/vm.py      NEW_VARIANT / VARIANT_TAG 指令、变体值表示与 display、JSON 序列化
- src/dump.py    facts schema v4
- design-v0.1.md 补第 11 节

### 校验
- 7 个标准库文件 check 均无诊断；result match 既有能力回归通过。
- enum 正向用例三分支正确输出；缺变体 / 重复 / 未知变体 / 类型不一致 / 绑定变量 / 传参 / 重名冲突均被对应诊断拦截。
- `--test` 隔离执行 enum 用例全绿。

## v0.37：确定性环境注入（虚拟时钟 + 固定种子）

让同一份程序在固定时钟/种子下两次运行结果一致，便于 AI 自动生成测试与修复。

### 新增
- **虚拟时钟**：VM 构造参数 `clock` 注入虚拟时间；语言侧 `clock-set`（设秒数）、`clock-advance`（推进毫秒）。注入后 `now` 读虚拟时钟，`sleep-ms` 只推进虚拟时钟、不真实睡眠；未注入仍走真实墙钟。
- **固定随机种子**：VM 构造参数 `seed` 固定 `random.Random` 种子；`--test` 每个用例独立 VM 且 `seed=0`，随机序列可复现、用例互不污染；程序内 `rand-seed` 可覆盖。

### 改动文件
- src/vm.py      virtual_clock 状态、CLOCK_SET/CLOCK_ADVANCE 指令、seed 播种、sleep 虚拟推进
- src/codegen.py clock-set / clock-advance 指令映射
- src/check.py   两个时钟原语签名
- src/run.py     `--test` 用例 VM 注入固定种子
- design-v0.1.md 补第 10 节

### 校验
- 虚拟时钟：clock-set/advance/sleep 后 now 依次为 1000.0 / 1000.5 / 1001.5，进程瞬时结束未真实睡眠。
- 固定种子：seed=0 两次随机序列完全一致；默认不播种两次不同。
- 7 个标准库与基线示例回归无诊断。

## v0.36：result 穷尽匹配 + any 窄化前置

围绕"出错后 AI 能自己修好、且不在运行期才爆类型"补齐。

### 新增
- **`match` 穷尽匹配**：`(match e (ok v) then) (err e) else`。
  - 被匹配值必须是 `result<Ok,Err>`；ok/err 两分支齐备且不重复。
  - 绑定变量分别窄化为 Ok / Err 类型；两臂返回类型须兼容。
  - 诊断码：`E_MATCH_EXHAUSTIVE`（缺分支/重复）、`E_BRANCH_TYPE`（两臂类型不一致）。
  - VM 新增 `RESULT_OK` / `RESULT_ERR` 指令（取右值，不解包抛错）。
- **any 窄化前置**：未确定类型的 `any` 直接进数值/布尔算子时，检查期报
  `E_ANY_UNNARROWED`，提示先 `to-int`/`to-float`/`to-bool` 窄化；`eq`/`ne` 不误报。

### 改动文件
- src/parse.py   新增 match 表达式与分支臂解析
- src/check.py   check_match 穷尽性/类型检查；_check_any_narrow 前置窄化诊断
- src/codegen.py gen_match 字节码生成；free_in 覆盖 match/try
- src/vm.py      RESULT_OK / RESULT_ERR 指令
- src/loader.py  别名导入下 match/try 臂内调用前缀透传
- design-v0.1.md 补第 9 节

### 校验
- 7 个标准库文件 check 均无诊断；基线 README 示例端到端通过。
- match 正向用例（ok/err 两臂取值、臂内运算）--test 全绿；缺分支/重复/非 result/两臂不一致均被诊断。
- any 直接进加法报 E_ANY_UNNARROWED；to-int 窄化后放行；eq 比较 any 不误报。
- 别名导入下 match 臂内调用正确加前缀。

## v0.35：AI 闭环加固

- **能力声明 `(needs cap ...)`**：fs-read / fs-write / process / env / net / thread / storage / ffi；
  用到未声明能力编译期报 `E_CAPABILITY`；已声明能力写入 facts `capabilities`。
- **诊断 suggestion**：类型/个数不符给修复方向；未定义符号按编辑距离给候选名。facts schema v3。
- **运行时有界性**：步数上限 2,000,000、调用深度上限 256，超限转 VMRuntimeError。
- **`--test` 批量测试**：逐条独立 VM 隔离，输出 `jig/test-results` JSON，失败退出码 1。

### 用法
- 检查：`python3 src/cli.py 源.jig`
- 运行：`python3 src/run.py 源.jig [参数 ...]`
- 测试：`python3 src/run.py --test 源.jig`
