.. _sec-how-to-templates-zh:

模板作者任务指南
================

当你正在编写、调试或审查自定义模板目录时，使用本指南。只想生成代码时，请使用 :doc:`../generation/index_zh` 和打包内置模板。需要精确 ``config.yaml`` 事实时，请查 :doc:`../../reference/template_config/index_zh`。

自定义模板目录是受信任项目代码。``type: import`` 可以加载生成进程可见的 Python 对象，因此不要渲染不可信模板目录。

创建最小可用模板
----------------

模板目录需要 ``config.yaml`` 和至少一个输出文件。以 ``.j2`` 结尾的文件会通过 Jinja2 渲染；其他未忽略文件会作为静态资源复制。

.. code-block:: text

   my_template/
   ├── config.yaml
   ├── machine_summary.txt.j2
   └── static_note.txt

空配置是合法的。第一个渲染文件可以先检查模型对象和状态路径。下面的脚本把上面布局里的三个文件写进当前目录（``{}`` 就是空配置）：

.. testcode::

   from pathlib import Path

   template = Path("my_template")
   template.mkdir()
   (template / "config.yaml").write_text("{}\n")
   (template / "static_note.txt").write_text("Copied as is.\n")
   (template / "machine_summary.txt.j2").write_text("""\
   Machine: {{ model.root_state.name }}
   States:
   {%- for state in model.walk_states() %}
   - {{ state.path | join('.') }}
   {%- endfor %}
   """)

请把教程模型 :download:`simple_machine.fcstm </_models/simple_machine.fcstm>` 下载到同一目录，再渲染：

.. code-block:: console

   $ pyfcstm generate -i simple_machine.fcstm -t my_template -o out --clear
   $ LC_ALL=C ls out
   machine_summary.txt
   static_note.txt
   $ cat out/machine_summary.txt
   Machine: SimpleMachine
   States:
   - SimpleMachine
   - SimpleMachine.Idle
   - SimpleMachine.Running
   - SimpleMachine.Stopped
   $ cat out/static_note.txt
   Copied as is.

成功信号是生成 ``machine_summary.txt``，并复制 ``static_note.txt``。这只证明渲染器可以消费该模板；不证明目标语言运行时语义。

理解文件映射
------------

.. list-table:: 文件映射规则
   :header-rows: 1

   * - 模板源码
     - 输出行为
     - 例子
   * - ``*.j2``
     - 通过 Jinja2 渲染，并去掉最后的 ``.j2`` 后缀写出。
     - ``src/machine.py.j2`` 变成 ``src/machine.py``。
   * - 非 ``.j2`` 文件
     - 除非被忽略或等于 ``config.yaml``，否则按字节复制。
     - ``LICENSE`` 仍是 ``LICENSE``。
   * - ``config.yaml``
     - 被渲染器读取，不复制到输出。
     - 生成器配置不进入生成用户文件。
   * - 被忽略路径
     - 不单独生成文件，也不复制。
     - ``ignores: ['README.md']`` 会把维护者 README 留在输出之外。

渲染器总会把 ``.git`` 加入输入模板忽略列表。这不会保护输出目录免受 ``--clear`` 影响；清理是输出侧操作。

把公共片段拆成组件
------------------

下例将状态列表拆成一个组件，再用一个宏统一状态路径的格式。
保留每个输出文件的入口。组件和入口一起放进模板工程。

.. code-block:: text

   my_template/
   ├── config.yaml
   ├── machine_summary.txt.j2
   ├── static_note.txt
   └── components/
       ├── names.j2
       └── states.txt.j2

在 ``config.yaml`` 的 ``ignores`` 里加上 ``'/components/'``，保留已有规则。
渲染器按入口路径生成文件，按原路径复制静态资源。组件可以被引用，但不会单独写到输出目录。

.. code-block:: yaml

   ignores:
     - '/components/'

以下三份文件使用 UTF-8。即使在嵌套的组件中，路径也从模板根目录起算，目录之间用 ``/`` 分隔。

.. code-block:: jinja
   :caption: machine_summary.txt.j2

   Machine: {{ model.root_state.name }}
   States:
   {% include 'components/states.txt.j2' %}

.. code-block:: jinja
   :caption: components/states.txt.j2

   {% import 'components/names.j2' as names -%}
   {% for state in model.walk_states() -%}
   - {{ names.path(state) }}
   {% endfor -%}

.. code-block:: jinja
   :caption: components/names.j2

   {% macro path(state) %}{{ state.path | join('.') }}{% endmacro %}

沿用前面的生成命令，输出仍然只有 ``machine_summary.txt`` 和 ``static_note.txt``。
``include`` 默认能读到调用处的 ``model``。复用的宏通过参数接收状态，不会缓存上一次渲染的模型。
在入口定义多个组件都需要的变量，包含文件中的赋值不会传回入口。

``components`` 是约定的目录名。已有模板不需要迁移，不写这条忽略规则时，同名目录里的
``.j2`` 文件和静态文件仍按原规则输出。复制或发布模板时要带上组件目录。

若模块在导入时读取当前模型，使用
``{% import 'components/names.j2' as names with context %}``。
像 ``path(state)`` 这样显式传参的宏可以直接导入。编辑已经引用的组件后，
只要文件修改时间更新，下一次渲染就会读取新内容。修改 ``config.yaml``
或新增输出入口后，请重新创建渲染器。

实际工程可参考 ``templates/c/machine.c.j2``。它将原生模板共用的组件与本接口的事件处理组合起来。
单独使用某个内置模板时，用 ``pyfcstm.template.extract_template`` 提取打包版本，
其中已包含该工程所用的共享文件。

添加表达式和语句样式
--------------------

表达式和操作块是模型对象，不是目标语言文本。模板选择如何把它们渲染出去：

.. code-block:: yaml

   expr_styles:
     py_runtime_expr:
       base_lang: python
       Name: "scope[{{ node.name | tojson }}]"

   stmt_styles:
     py_runtime_stmt:
       base_lang: python
       expr_lang: python
       state_var_target: "scope[{{ name | tojson }}]"
       temp_var_target: "{{ name }}"

在 ``.j2`` 文件中使用过滤器：

.. code-block:: jinja

   guard = {{ transition.guard | expr_render(style='py_runtime_expr') }}
   {{ action.operations | stmts_render(style='py_runtime_stmt') }}

生成可执行运行时代码时使用 ``stmt_render`` / ``stmts_render``。只有想输出 DSL 文本回显，用于注释、文档或调试时，才使用 ``operation_stmt_render`` / ``operation_stmts_render``。例如 DSL effect ``counter = counter + 1;`` 经过 ``operation_stmt_render`` 后仍是 DSL 形状，不是期望 ``scope[...]`` 访问的 Python 运行时赋值代码。

通过 ``config.yaml`` 注册辅助对象
-------------------------------------

``globals``、``filters`` 和 ``tests`` 共用对象加载形式。它们可以把重复命名和格式化逻辑移出很长的 Jinja 表达式。

.. list-table:: 对象加载形式
   :header-rows: 1

   * - 形式
     - 示例
     - 结果
   * - 带 ``params`` 的 ``type: template``
     - ``params: [state]`` 和 ``template: "{{ state.path | join('.') }}"``
     - 返回一个可调用对象（callable），位置参数会映射到 ``params``。
   * - 不带 ``params`` 的 ``type: template``
     - ``template: "{{ model.root_state.name }}"``
     - 返回 Jinja 模板的 ``render`` 可调用对象。
   * - ``type: import``
     - ``from: pyfcstm.utils.to_c_identifier``
     - 为受信任模板导入 Python 对象。
   * - ``type: value``
     - ``value: 4``
     - 注册字面值。
   * - 未知 ``type``
     - ``{prefix: Demo}``
     - 把剩余映射原样注册。

C 家族模板会显式导入 ``to_c_identifier``、``to_c_path_identifier``、``to_c_public_identifier``、``render_c_action_body`` 和 ``render_c_condition_body`` 等辅助对象。这些对象不会默认注入每个渲染器环境。

把目标运行时行为留在生成代码里
------------------------------

模板逻辑应放在便于评审的位置：

.. list-table:: 逻辑归位
   :header-rows: 1

   * - 逻辑类型
     - 推荐位置
     - 原因
   * - 目标运行时行为
     - 生成的目标语言源码和目标语言钩子。
     - 用户可以检查输出并运行目标侧检查。
   * - 重复文件结构
     - Jinja 宏（macro）或包含指令（include）。
     - 保持模板可读，不把行为移入 Python 回调。
   * - 命名和格式化辅助
     - 模板本地 ``globals`` / ``filters`` / ``tests``。
     - 约定在 ``config.yaml`` 中显式可见。
   * - 跨模板渲染器行为
     - 带测试的 ``pyfcstm/render/`` 生产代码。
     - 共享行为需要正常 Python 评审和回归覆盖。
   * - 维护者工作流规则
     - ``templates/README*.md`` 和模板测试。
     - 它们不是生成用户输出。

验证自定义模板
--------------

按声明逐步加强检查：

.. list-table:: 自定义模板验证矩阵
   :header-rows: 1

   * - 层级
     - 何时需要
     - 成功信号
     - 边界
   * - 渲染器冒烟检查
     - 每个自定义模板。
     - 小 ``.fcstm`` 可渲染，``*.j2`` 输出出现，静态文件复制，忽略规则生效。
     - 只证明渲染器兼容性。
   * - 格式化器
     - 生成目标语言源码会给用户使用。
     - 代表性输出在目标格式化器下稳定。
     - 风格质量门，不是语义证明。
   * - 编译器 / 本机冒烟检查
     - 生成本机源码应可编译。
     - 当前工具链能配置、构建并运行小驱动。
     - 仅是具体工具链证据。
   * - 运行时冒烟检查
     - 生成输出暴露可执行运行时行为。
     - 最小消费者能构造机器并执行周期。
     - 不覆盖全部 FCSTM 语义。
   * - 模拟器对齐
     - 模板声称与 ``SimulationRuntime`` 等价。
     - 共享语义样例或追踪与模拟器一致。
     - 必须说明事件模型排除项和覆盖范围。

排查模板作者常见失败
--------------------

.. list-table:: 模板作者排查表
   :header-rows: 1

   * - 失败
     - 检查什么
     - 常见修复
   * - ``config.yaml`` 顶层键未知
     - 渲染器错误中的具体键。
     - 把值移动到 ``expr_styles``、``stmt_styles``、``globals``、``filters``、``tests`` 或 ``ignores`` 之一。
   * - 样式条目缺 ``base_lang``
     - ``expr_styles.<name>`` 或 ``stmt_styles.<name>``。
     - 添加 ``python`` 或 ``c`` 等规范基准样式。
   * - 辅助导入失败
     - ``from`` 路径和已安装 Python 环境。
     - 使用公开导入路径，或把辅助对象放在生成时可见的项目代码中。
   * - 静态文件意外复制
     - ``ignores`` 规则和路径拼写。
     - 添加 gitignore 风格规则；记住 ``config.yaml`` 会单独跳过。
   * - 输出目录丢了无关文件
     - 是否使用 ``--clear``。
     - 渲染到临时目录；需要保留文件时不要使用 ``--clear``。

作者任务卡
----------

下面的卡片把自定义模板指南变成可评审任务。新建模板或检查操作指南示例时，用它们确认示例不是孤立片段。

.. list-table:: 模板作者任务卡
   :header-rows: 1

   * - 任务
     - 输入
     - 输出或成功信号
     - 第一排查步骤
   * - 渲染一个文本文件。
     - ``config.yaml`` 加 ``machine_summary.txt.j2``。
     - 输出目录出现 ``machine_summary.txt``，其中有模型名。
     - 若文件缺失，确认源文件确实以 ``.j2`` 结尾且没有被忽略。
   * - 复制静态文件。
     - 非 ``.j2`` 文件，例如 ``static_note.txt``。
     - 输出目录出现相同字节。
     - 若文件意外复制，检查 ``ignores``；记住 ``config.yaml`` 会单独跳过。
   * - 渲染嵌套输出路径。
     - ``src/machine.py.j2`` 或 ``include/machine.h.j2``。
     - 父目录被创建，最终后缀被移除。
     - 若目录不存在，先缩减到单个嵌套文件，再加入宏。
   * - 添加目标表达式样式。
     - ``config.yaml`` 中的 ``expr_styles.<name>.base_lang``。
     - ``{{ guard | expr_render(style='<name>') }}`` 输出目标语法。
     - 若校验拒绝样式，检查样式值是否为映射并包含 ``base_lang``。
   * - 添加目标语句样式。
     - ``stmt_styles.<name>.base_lang`` 加 ``assign`` 等覆盖项。
     - ``stmts_render`` 输出目标侧可执行赋值或 ``if`` 块。
     - 若输出仍像 DSL，检查是否误用了 ``operation_stmt_render``。
   * - 注册过滤器。
     - ``filters.<name>: {type: import, from: package.module.object}``。
     - 模板可调用 ``{{ value | name }}``。
     - 若导入失败，在生成环境中用 Python 运行同一个 import。
   * - 注册字面值。
     - ``globals.project_name: {type: value, value: Demo}``。
     - ``{{ project_name }}`` 输出配置值。
     - 若得到的是映射，检查 ``type`` 是否缺失或拼错。
   * - 注册模板可调用对象。
     - ``type: template``，可带 ``params``。
     - 重复格式化逻辑进入可调用对象，不写成长行 Jinja。
     - 若参数绑定异常，分别测试位置参数和关键字参数。
   * - 证明模板没有隐藏运行时行为。
     - 生成源码加短消费者或编译冒烟检查。
     - 运行时行为在目标语言输出和钩子里可见。
     - 若行为只在 Python 辅助导入中，移入生成代码，或说明它只是维护者内部逻辑。

最小调试流程
------------

自定义模板失败时，按渲染器实际顺序调试：

1. 先用 ``pyfcstm inspect`` 等普通命令校验输入 FCSTM 模型。
2. 再按 :doc:`../../reference/template_config/index_zh` 校验 ``config.yaml`` 形状。
3. 缩减到一个 ``*.j2`` 文件和一个静态文件。
4. 依次加入表达式渲染、语句渲染、导入辅助对象。
5. 渲染冒烟检查通过后，再跑格式化器、编译器、运行时或语义对齐检查。

这个顺序能避免编译错误掩盖渲染错误，也避免渲染错误掩盖无效模型。

可运行微型模板形状
------------------

短作者示例应能放在一个屏幕内。把项目特定逻辑留在正文外，并明确写出成功信号。这个例子声明一个命名表达式样式，写出模型名并统计状态数；它在第一节模板的旁边运行：

.. testcode::

   from pathlib import Path

   template = Path("micro_template")
   template.mkdir()
   (template / "config.yaml").write_text("expr_styles:\n  py_expr:\n    base_lang: python\n")
   (template / "static_note.txt").write_text("Copied as is.\n")
   (template / "machine_summary.txt.j2").write_text("""\
   model={{ model.root_state.name }}
   states={{ model.walk_states() | list | length }}
   """)

.. code-block:: console

   $ pyfcstm generate -i simple_machine.fcstm -t micro_template -o micro_out --clear
   $ cat micro_out/machine_summary.txt
   model=SimpleMachine
   states=4

成功信号是渲染出的 ``machine_summary.txt`` 和复制出的 ``static_note.txt``。这个例子证明文件映射和配置文件被读取；它声明了样式但没有渲染任何表达式，也不证明生成运行时正确。

辅助对象设计检查表
------------------

.. list-table:: 辅助对象归位检查表
   :header-rows: 1

   * - 问题
     - 好答案
     - 高风险答案
   * - 辅助对象只是命名或格式化吗？
     - 注册成本地过滤器或全局变量，并用渲染冒烟覆盖。
     - 把目标运行时语义藏进用户不可见的 Python 辅助对象。
   * - 辅助对象会输出 C 家族运行时代码体吗？
     - 复用 ``pyfcstm/render/c_runtime.py`` 的事实，并记录目标配置。
     - 用没有测试的临时 Jinja 字符串重新实现 C 作用域修改。
   * - 辅助对象依赖主机环境变量吗？
     - 视为项目特定契约，并记录变量含义。
     - 依赖开发者 shell 变量且没有兜底。
   * - 辅助对象跨多个内置模板吗？
     - 把共享行为放入经过评审且有测试的渲染器代码。
     - 在多个模板里复制会漂移的版本。

应保留的验证记录
----------------

模板作者变更需要在适用时报告这些记录：

* 渲染器冒烟命令，以及它生成的文件；
* 格式化命令，以及被检查的代表性文件；
* 编译器或本机冒烟命令，或缺失工具的确切原因；
* 运行时冒烟命令和观测输出片段；
* 声称语义等价时的模拟器对齐命令；
* 简短说明 ``operation_stmt_render`` 没有用于可执行运行时代码体。

声明自定义模板支持区域
----------------------

**起点。** 一个自定义模板目录和一个含区域（region）的模型（:download:`controller.fcstm </_models/controller.fcstm>`，即 :doc:`/tutorials/regions/index_zh` 里的联锁控制器）。请把它和 ``region_listing_template/`` 里的两个文件下载到一个空目录，并在其中运行命令。模板是为某一种执行模型写的。
``config.yaml`` 里的 ``features: [region]`` 声明该模板能渲染含区域的模型。没有这个声明，``pyfcstm generate`` 在写任何文件之前就拒绝这样的模型；
不含区域的模型无论声明如何都能渲染，所以现有模板的输出保持不变。``region_listing_template/`` 是一个最小模板，它声明了这个特性，并按书写顺序列出每个拥有者（owner）及其区域：

.. literalinclude:: region_listing_template/config.yaml
   :language: yaml
   :caption: region_listing_template/config.yaml

.. literalinclude:: region_listing_template/regions.txt.j2
   :language: jinja
   :caption: region_listing_template/regions.txt.j2

**命令或代码。**

.. code-block:: console

   $ pyfcstm generate -i controller.fcstm -t region_listing_template -o out --clear
   $ cat out/regions.txt
   owner Controller.Running
     region 1: Safety (1 states)
     region 2: Motion (2 states)

.. testcode::

   from pyfcstm.render import StateMachineCodeRenderer

   renderer = StateMachineCodeRenderer("region_listing_template")
   print(sorted(renderer.features))

.. testoutput::

   ['region']

没有这个声明时，同一个模板会被拒绝。这是负例：

.. code-block:: console

   $ mkdir undeclared
   $ cp region_listing_template/regions.txt.j2 undeclared/
   $ printf 'expr_styles: {}\n' > undeclared/config.yaml
   $ pyfcstm generate -i controller.fcstm -t undeclared -o undeclared_out --clear
   Error: Template directory undeclared cannot render this model
   [ERROR] E_UNSUPPORTED_FEATURE
     generate with template directory 'undeclared' does not support region models yet.
     --> controller.fcstm:12:9
       |
    11 |     state Running {
    12 |         region Safety {
       |         ^
    13 |             [*] -> Watching;
       |

   The model declares 2 regions, the first is 'Controller.Running.Safety'.
   If you write this template: its config.yaml does not list `region` under `features`. List it (`features: [region]`) only once the template really renders regions, because a template written for a single active path would generate wrong code for them, which is why it is refused. See "Declaring model features" in templates/README.md.
   If you write the model: use a template that supports regions. Built-in templates that support regions: c, c_poll, cpp, cpp_poll, python.
     pyfcstm generate -i controller.fcstm --template c -o undeclared_out
   Or take the regions out of the model.
   $ echo $?
   2

退出状态是 1。工具打印的是模板目录的绝对路径，这里用 ``...`` 省略。

**预期信号。** 有声明时，输出按书写顺序列出拥有者和它的两个区域，``StateMachineCodeRenderer.features`` 是 ``['region']``。没有声明时，消息指出区域的个数和第一个区域，
告诉模板作者该声明什么、何时声明，并列出支持区域的内置模板。

**声明**\ ``region``\ **之后，模板自己要满足什么。** 这个声明是一个承诺，不是开关。模板要接管目标语言里区域的全部语义：拥有者按书写顺序启动每个区域，
区域在一个周期内依次推进并能看到靠前区域的写入，区域以 ``-> [*]`` 结束后保持已完成，最后一个完成要么在同一周期里让拥有者续接，要么被拒绝。
声明了这些的模板应当在每个共享的区域场景上与 :class:`pyfcstm.simulate.SimulationRuntime` 一致；内置模板就是参照（见 :doc:`/reference/builtin_templates/index_zh`）。
通过 ``owner.regions`` 与 ``model.walk_regions()`` 渲染区域，它们保持书写顺序；只沿单一路径遍历的模板不要声明 ``region``。上面的列表模板之所以可以声明，只是因为它不生成任何行为。

**文件副作用。** ``pyfcstm generate`` 把 ``regions.txt`` 写入输出目录；这些命令写入你运行命令的目录下的 ``out/``、``undeclared/`` 和 ``undeclared_out/``。

**失败时先查什么。** 改过的模板仍被拒绝时，读 ``StateMachineCodeRenderer(path).features``：``features`` 里出现未知成员或重复成员，会在构造渲染器时失败；没有这个键的模板集合为空。

**参考链接。** :doc:`/reference/template_config/index_zh`。
