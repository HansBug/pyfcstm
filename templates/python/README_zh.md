# python 模板维护指南

本手册面向 `python` 模板维护者。下游接入说明由 `README.md.j2` / `README_zh.md.j2` 生成；根级[模板手册](../README_zh.md)负责渲染器、元数据和打包契约。维护时先查看源码分工，确认必须保持的行为，再选择对应检查。

## 源码分工与修改位置

| 模板源码 | 维护职责 | 生成产物 |
| --- | --- | --- |
| `machine.py.j2` | 运行时源码模板 | `machine.py` |
| `components/` | 搜索、按序执行的区域、动作、索引和文档 | 由模块和指南入口引用 |
| `README.md.j2` | 英文生成物用户手册 | `README.md` |
| `README_zh.md.j2` | 中文生成物用户手册 | `README_zh.md` |
| `config.yaml` | 渲染器配置、Python 语句渲染、Jinja 辅助函数和忽略规则 | 不复制 |
| `template.json` | 内置模板元数据 | 不复制 |
| `README.md` / `README_zh.md` | 模板维护手册 | 渲染时不复制，但会收入模板源码包 |

生成阶段的辅助函数在 pyfcstm 内运行，生成程序必须保持自包含。`config.yaml` 将本维护手册和 `template.json` 排除在生成输出之外；`make tpl` 仍会把它们收入模板源码归档，因此修改模板后必须刷新打包。

| 改动 | 修改与同步位置 |
| --- | --- |
| 生成指南 | 两份 README 入口、`components/docs/`、实际渲染示例和可执行文档测试 |
| 角色接口或生命周期行为 | 运行时源码、生成指南/API 表、角色测试和语义对齐 |
| 表达式/getter 生成 | `config.yaml` 中按角色区分的表达式/语句样式、`../../pyfcstm/render/render.py` 上下文，以及生成动作/守卫测试 |
| region 行为 | `components/regions.py.j2`、`components/search.py.j2`、两份指南的 region 章节、`test/template/python/test_region_runtime.py` 和共享的 `regions` 用例 |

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

生成代码保持 Python 3.7+ 和仅标准库依赖。保留 input/param 名称的准确后缀、`read_*` 覆写入口、仅关键字参数 `parameters` / `inputs`、只读参数/输入快照，以及示例子类完整的构造参数转发。代表性产物必须通过显式 Python 3.7 目标的 Ruff 检查与格式门禁。

`pyfcstm_templates/python/predicates.py` 和 `machine.py.j2` 共同决定守卫与条件的换行。更新时同时检查长嵌套条件、隐藏变量、浮点字面量和短路求值。在 `make tpl` 之后运行 `python -m pytest test/template/python/test_transaction.py`，并用 Ruff 检查生成模块。

### Region 与内核

`config.yaml` 注册 `pyfcstm_templates.python.ModulePlan`。它分析可停目标、写集和钩子，选择本模型可用的周期方法。`machine.py.j2` 将选定的行传给 `components/indices.py.j2`，`components/operations.py.j2` 中的宏生成写回代码。保留完整搜索和热启动路径，按书写顺序执行区域。默认 `embed_dsl_source: true`，关闭后 `DSL_SOURCE` 为空字符串。Python 没有 `compact_storage`。维护时还需验证下列行为。

- 约束的是行为，不是生成文件的文本：所有共享用例（包括全部 `regions` 用例）和生成运行时的全部测试必须继续通过；对齐 runner 会比较异常类别、消息文本和位置文本，所以内核里的消息照抄仿真器，不改写措辞。
- 仿真器的 region 行为改动要在同一次改动里移植过来，不要让两套内核漂移；用例没有钉住的行为，用含与不含 region 的随机模型对照仿真器检查，包括在运行中途按仿真器的位置热启动。
- 仅在能证明安全时直接提交可停目标或复用无钩子的试探结果。失败的试探不得触发动作钩子，异常后旧的只读视图必须保持原值。
- 状态只能从外部读取：`vars` 是只读视图，内部存储以下划线开头；对某个模型没有意义的接口不生成：含 region 的模型没有 `current_state_path` 与 `current_state_name`。
- 生成的模块保持自包含、仅标准库、Python 3.7+。生成物必须通过 `ruff check`；格式化器可能改写少数很长的隐藏变量名、很长的条件 lambda 和表达式渲染产生的浮点字面量。

先 `make tpl`，再运行 `pytest test/template/python` 验证；改内核时再用随机模型对照仿真器检查。

## 文档维护纪律

以完整用户路径为单位维护。只保留一份完整快速开始，后续依次扩展同一实例、说明恢复、API 参考和高级集成。新增 API 应并入对应教程章节和参考表，同次修改替换过时示例并删除重复说明。不要通过追加第二份快速开始、末尾“完整示例”或补充声明来掩盖前面章节的问题。

独立示例必须包含所需的 input/action/event 接入、初始化和错误处理。片段明确依赖哪个示例及插入位置，不得悄悄重新创建实例。程序成功退出不足以证明正确，必须断言采样、动作调用和提交结果。

源码 README 和实际生成 Markdown 的自然段均保持一段一行。代码、表格、列表及 Jinja 控制结构保留必要换行。中英文章节顺序一致，代码示例等价；中文正文使用自然中文，API 名称保持原样。必须审阅实际生成内容，不能只看 Jinja 差异。

生成指南只承载接入说明，仓库 CI 排障和打包规则放维护手册。公共机制写入根级手册，当前模板的具体实现约束写在本文件。保留运行时边界和兼容性说明，避免多个章节重复警告。文字和结构检查放维护工具，可执行生成示例放 pytest。

## 验证流程

以下命令从仓库根目录执行。`make template_unittest` 会刷新模板包，并清除显式选中套件继承的慢测试跳过设置。直接运行 pytest 前必须先执行 `make tpl`，不能将默认轻量套件作为原生模板已完成的证据。

```bash
make tpl
PYFCSTM_TEMPLATE_SUITES=python make template_unittest
make test_boundary_check resource_ownership_check
make rst_auto
```

只修改生成指南时，执行生成示例及相关格式/构建测试。修改运行时则运行所选完整套件和适用的共享用例。

使用同时包含四种角色和动作/事件的模型，以及无输入、无参数、多输入、未使用输入、作用域名称和失败重试模型。确认两种语言均能生成、锚点和代码块有效，示例无需修改生成状态机文件即可使用。发布前审查包内容、公开 API 差异和测试结果。
