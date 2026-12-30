# c 模板维护指南

本手册面向 `c` 模板维护者。下游接入说明由 `README.md.j2` / `README_zh.md.j2` 生成；根级[模板手册](../README_zh.md)负责渲染器、元数据和打包契约。维护时先查看源码分工，确认必须保持的行为，再选择对应检查。

## 源码分工与修改位置

| 模板源码 | 维护职责 | 生成产物 |
| --- | --- | --- |
| `machine.h.j2` | 公开 C 集成面模板；不透明状态机类型、容量宏、配置与热启动声明 | `machine.h` |
| `machine.c.j2` | 变量角色胶水代码；嵌入由 `pyfcstm_templates/` 和 C 内核辅助函数 按模型生成的内核 | `machine.c` |
| `components/native/` | 共用声明、生命周期、调度、存储与完整搜索 | 由 C 入口引用 |
| `components/input/` | 事件提交与报文查找 | 由 `machine.c.j2` 引用 |
| `README.md.j2` | 英文生成物用户手册 | `README.md` |
| `README_zh.md.j2` | 中文生成物用户手册 | `README_zh.md` |
| `config.yaml` | 渲染器配置、C 语句渲染、辅助函数命名和忽略规则 | 不复制 |
| `template.json` | 内置模板元数据 | 不复制 |
| `README.md` / `README_zh.md` | 模板维护手册 | 渲染时不复制，但会收入模板源码包 |

生成阶段的辅助函数在 pyfcstm 内运行，生成程序必须保持自包含。`config.yaml` 将本维护手册和 `template.json` 排除在生成输出之外；`make tpl` 仍会把它们收入模板源码归档，因此修改模板后必须刷新打包。

| 改动 | 修改与同步位置 |
| --- | --- |
| 生成指南 | 两份 README 入口、`components/docs/`、实际渲染示例和可执行文档测试 |
| 角色接口或生命周期行为 | 运行时源码、生成指南/API 表、角色测试和语义对齐 |
| 表达式/getter 生成 | `../../pyfcstm/render/c_runtime.py`、`config.yaml` 显式导入、C 与轮询内核及两套 C++ 封装 |
| input/param 标识符 | `readonly_value_identifier`；同步声明、getter、输入提供器、README 示例和 ABI 测试 |
| 执行内核、配置类型或容量宏 | `../../pyfcstm_templates/`、`c_kernel.py`、`c_kernel_engine.py`、`c_configuration.py`，两个 C 模板的 `machine.h.j2` / `machine.c.j2`，两套封装，生成指南，`test/render/test_c_kernel.py`、`test/render/test_c_configuration.py` 以及区域和对齐测试 |
| 原生共有行为 | 同步 `c` 与 `c_poll`；改动也影响 `cpp` 和 `cpp_poll` 封装 |

## 运行时契约

四种变量角色属于运行时契约，维护时必须保持其可观察的生命周期和失败行为：

| 角色 | 必须保持的行为 |
| --- | --- |
| `input` | 每个未结束周期对全部输入采样一次，包括未使用输入；验证和执行共享冻结值，无默认保持；显式快照绕过采样 |
| `param` | 构造时复制并校验，冷启动缺省项用 DSL 默认值；热启动要求同一检查点的完整参数；周期内不可覆盖 |
| `control` | 模型持久可写状态，可预设冷启动值；热启动提供完整快照，未写入时保持 |
| `output` | 与 control 共用提交和回滚机制，应用在成功后读取；不生成执行器 setter |

采样或执行失败保留已提交变量和 `last_inputs`。成功的 Delta 周期保持持久状态，但发布本拍输入快照。构造和结束后的周期不采样。动作 Hook 仅在执行阶段调用，观察只读上下文，不能修改模型状态；其外部副作用无法撤销。

共享用例使用顶层 `parameters`、`initial.vars` / `initial.outputs`、逐步 `inputs` 和部分 `expect.vars` / `expect.outputs`。不要添加参数/输入预期，也不要增加逐步参数覆盖。测试必须实际执行生成运行时，并与仿真器比较数值、生命周期观察和失败行为。

`InputProvider` 会复制，但其 `user_data`、`Hooks` 及其数据均为借用。`last_inputs` 和 `vars` 指向实例存储，上下文指针只在回调期间有效。冷初始化清空注册，热启动保留注册。保持 C99、有符号 64 位 `Int` ABI、仅标准库依赖、调用方拥有对象和 `PYFCSTM_GENERATED_NO_HEAP` 可用。浮点转整数必须先检查再转换。同一实例不可重入，资源所有权必须明确。

## 专用化内核

`config.yaml` 在 `globals` 注册 `pyfcstm_templates.native.NativePlan`。普通头文件用 `plan_header` 获取公开容量。实现文件和请求紧凑布局的头文件都用当前模型加载 `components/native/plan.j2`，独立得出相同的布局决定。下表的规划模块位于 `pyfcstm_templates/`，已有 C 辅助函数位于 `pyfcstm/render/`。默认 `compact_storage: false`，`embed_dsl_source: true`。

| 生成模块 | 职责 |
| --- | --- |
| `analysis/layout.py`、`native/selection.py` | 按模型建立有序转换和事件表，记录各路径的拒绝条件。无法证明上界时保留完整搜索。 |
| `native/search/bounded.py`、`native/search/transaction.py` | 对未确定的后续路径保留试探和回滚。不得改变守卫、动作钩子和事件回调的观察顺序。 |
| `native/storage.py`、`native/catalog.py` | 计算紧凑存储的成员、槽位和尺寸。无法映射某一列时保留完整表。 |
| `c_kernel.py`、`c_kernel_engine.py`、`c_configuration.py` | 普通容量、基础类型、受检查的搜索、位置值、校验和文本接口。 |

维护时保留下列约束。

- **与仿真器对齐。** 生成代码须与 `SimulationRuntime` 行为一致，包括它的限制（嵌套深度 64、组嵌套 64、1000 步），以及把伪状态闭环当作错误而不是 Delta 周期。仿真器语义变化时，引擎、共享用例和差分检查必须一并修改。
- **文本形式。** 配置文本与仿真器自己的输出逐字节一致（`pyfcstm/model/configuration.py`）；两侧及其测试要在同一次修改里一起改。
- **静态内存。** 普通布局由 `components/native/storage.j2` 计算容量，并支持逐转换观察。紧凑布局的固定上界与 `PrivFits` 编译检查必须同步维护。修改存储后要检查两种布局、完整回退和两套参数恢复入口。
- **不透明状态机。** 头文件只公开一个对齐成员和 `_private[...]`；不要对内部字段写文档或测试。
- **区域模型。** `current_state_id`、`current_state_path` 和 `current_state_name` 只在 `not model.has_regions` 时生成；生成指南、封装和测试必须遵守该条件。
- **指南中的表。** 指南从 `event_paths`、`hook_rows` 和 `action_rows` 取得事件、抽象动作和动作 id，它们包含声明在区域上的条目。不要通过扫描 `state.events` 或状态的动作列表重建这些列表：那样会漏掉声明在区域上的事件和动作。

## 文档维护纪律

以完整用户路径为单位维护。只保留一份完整快速开始，后续依次扩展同一实例、说明恢复、API 参考和高级集成。新增 API 应并入对应教程章节和参考表，同次修改替换过时示例并删除重复说明。不要通过追加第二份快速开始、末尾“完整示例”或补充声明来掩盖前面章节的问题。

独立示例必须包含所需的 input/action/event 接入、初始化和错误处理。片段明确依赖哪个示例及插入位置，不得悄悄重新创建实例。程序成功退出不足以证明正确，必须断言采样、动作调用和提交结果。

源码 README 和实际生成 Markdown 的自然段均保持一段一行。代码、表格、列表及 Jinja 控制结构保留必要换行。中英文章节顺序一致，代码示例等价；中文正文使用自然中文，API 名称保持原样。必须审阅实际生成内容，不能只看 Jinja 差异。

生成指南只承载接入说明，仓库 CI 排障和打包规则放维护手册。公共机制写入根级手册，当前模板的具体实现约束写在本文件。保留运行时边界和兼容性说明，避免多个章节重复警告。文字和结构检查放维护工具，可执行生成示例放 pytest。

## 验证流程

原生模板的所有权、无堆配置和工具链证据规则统一维护在根手册的[原生模板验证](../README_zh.md#native-template-verification)一节，并与下方本模板检查一并执行。

以下命令从仓库根目录执行。`make template_unittest` 会刷新模板包，并清除显式选中套件继承的慢测试跳过设置。直接运行 pytest 前必须先执行 `make tpl`，不能将默认轻量套件作为原生模板已完成的证据。

```bash
make tpl
PYFCSTM_TEMPLATE_SUITES=c,c_poll,cpp,cpp_poll make template_unittest
python -m pytest test/render/test_c_kernel.py test/render/test_c_configuration.py
make doctest DOCTEST_SCOPE=pyfcstm/render
make c_kernel_alignment_check
make test_boundary_check resource_ownership_check
make rst_auto
```

只修改生成指南时，执行生成示例及相关格式/构建测试。修改运行时则运行所选完整套件和适用的共享用例；共享 C 渲染变化需要两套 C 内核和两套封装。修改原生数值、ABI 或所有权时，还需运行相关原生工具链/运行时检测工具配置：

```bash
PYFCSTM_RUN_NATIVE_TOOLCHAIN=1 PYFCSTM_TEMPLATE_SUITES=c make template_unittest TEMPLATE_UNITTEST_ARGS="--run-native-toolchain"
```

使用同时包含四种角色和动作/事件的模型，以及无输入、无参数、多输入、未使用输入、作用域名称和失败重试模型。确认两种语言均能生成、锚点和代码块有效，示例无需修改生成状态机文件即可使用。发布前审查包内容、公开 API 差异和测试结果。

## 实现参考

### 数值元数据与标识符

生成时已知的有限元数据使用数值标识（numeric ID）和防碰撞宏，包括状态、事件、抽象动作、命名 `ref`、生命周期阶段、当前状态及活动叶状态。不要在 `ExecutionContext`、`EventContext` 或事件选择热路径重新引入字符串字段、`strcmp()`、逐周期字符串分配或格式化。字符串保留在 `last_error`、规范化 DSL、诊断路径、生成注释和 README 中；测试适配层可将数值标识单向映射为用例字符串，不能反向要求运行时携带字符串。

使用现有公开 C 标识符辅助函数保留路径边界、大小写及有效下划线。`Root.A.B` 与 `Root.A_B` 必须不同；不要通过统一大小写、合并或裁剪下划线生成规范名称。短兼容别名只有在完整命名域内唯一，且不碰撞计数宏、无效标记、阶段宏或规范标识时才允许生成，否则省略。所有公开名称都必须避开 C/C++ 保留形式（双下划线、下划线紧接大写字母）；同样适用于根状态机 ABI 前缀、可见性宏、回调初始化宏和头文件保护宏。`_Root`、`class`、`A__B` 等合法 DSL 根名也必须生成合法公开名称。

修改这些规则时，生成包含嵌套状态、相似路径、事件、抽象动作、命名引用和阶段的模型，检查公开头文件及执行热路径，再运行完整原生回归。`c` 和 `c_poll` 的共享约束保持一致，轮询事件上下文也使用数值标识；差异只能来自事件输入方式，并在两边手册中明确说明。

### 性能证据

历史基准使用中等规模的电梯模型，覆盖嵌套组合状态、初始与同级转换、退出到父状态及验证回滚。它以 `cc -O3 -DNDEBUG -std=c99` 比较当前专用化 C 运行时与早期字符串提交实现：

| 负载 | 周期数 | 平均加速比 | 中位加速比 |
| --- | ---: | ---: | ---: |
| `mixed` | 4,000,000 | 6.42x | 7.25x |
| `validation_heavy` | 8,000,000 | 9.59x | 9.75x |

这次测量早于静态内存内核，尚未对它重新测量。这些历史结果支持数值事件标识、专用状态分派和减少验证复制的设计；它们不代表目标设备的速度，也不能替代语义回归。优化不得削弱回滚、动作行为和正确性。
