.. _sec-reference-visualization-options-zh:

可视化选项参考
==============

``pyfcstm plantuml`` 和 ``pyfcstm visualize`` 共用同一套 PlantUML 源码配置。``plantuml`` 写出 PlantUML
源码后停止；``visualize`` 使用同一份源码配置，然后通过 PlantUML 后端渲染图片或 PDF。任务流程请看
:doc:`/how_to/visualization/index_zh`，精确选项事实请查本页。

本页中文术语约定：渲染器（renderer）、渲染后端（backend）、本地渲染（local rendering）、
远程渲染（remote rendering）、缓存（cache）、文件后缀（suffix）、无图形界面（headless）、查看器（viewer）、
隐私边界（privacy boundary）和选项解析（option parsing）首次在这里对应英文；后文普通说明使用中文术语。命令、字段名、
环境变量、枚举值和错误摘录仍保持原文。

下面的同步标记是给 ``tools/check_visualization_reference_docs.py`` 使用的注释，覆盖每个 ``PlantUMLOptions`` 字段，
以及命令行渲染器、文件类型、环境变量、解析器和失败边界事实。

.. visualization-ref-field: name=detail_level default=normal
.. visualization-ref-field: name=show_variable_definitions default=None
.. visualization-ref-field: name=variable_display_mode default=legend
.. visualization-ref-field: name=variable_legend_position default="top left"
.. visualization-ref-field: name=state_name_format default=extra_name
.. visualization-ref-field: name=show_pseudo_state_style default=None
.. visualization-ref-field: name=collapse_empty_states default=False
.. visualization-ref-field: name=show_lifecycle_actions default=None
.. visualization-ref-field: name=show_enter_actions default=None
.. visualization-ref-field: name=show_during_actions default=None
.. visualization-ref-field: name=show_exit_actions default=None
.. visualization-ref-field: name=show_aspect_actions default=None
.. visualization-ref-field: name=show_abstract_actions default=None
.. visualization-ref-field: name=show_concrete_actions default=None
.. visualization-ref-field: name=abstract_action_marker default=text
.. visualization-ref-field: name=max_action_lines default=None
.. visualization-ref-field: name=show_transition_guards default=None
.. visualization-ref-field: name=show_transition_effects default=None
.. visualization-ref-field: name=transition_effect_mode default=note
.. visualization-ref-field: name=show_events default=None
.. visualization-ref-field: name=event_name_format default=extra_name,relpath
.. visualization-ref-field: name=event_visualization_mode default=none
.. visualization-ref-field: name=event_legend_position default=right
.. visualization-ref-field: name=max_depth default=None
.. visualization-ref-field: name=collapsed_state_marker default=...
.. visualization-ref-field: name=use_skinparam default=True
.. visualization-ref-field: name=use_stereotypes default=True
.. visualization-ref-field: name=custom_colors default=None
.. visualization-ref-preset: name=minimal defaults=show_variable_definitions=True,show_pseudo_state_style=False,show_lifecycle_actions=False,show_enter_actions=False,show_during_actions=False,show_exit_actions=False,show_aspect_actions=False,show_abstract_actions=False,show_concrete_actions=False,show_transition_guards=True,show_transition_effects=True,show_events=True
.. visualization-ref-preset: name=normal defaults=show_variable_definitions=True,show_pseudo_state_style=True,show_lifecycle_actions=False,show_enter_actions=False,show_during_actions=False,show_exit_actions=False,show_aspect_actions=False,show_abstract_actions=False,show_concrete_actions=False,show_transition_guards=True,show_transition_effects=True,show_events=True
.. visualization-ref-preset: name=full defaults=show_variable_definitions=True,show_pseudo_state_style=True,show_lifecycle_actions=True,show_enter_actions=True,show_during_actions=True,show_exit_actions=True,show_aspect_actions=True,show_abstract_actions=True,show_concrete_actions=True,show_transition_guards=True,show_transition_effects=True,show_events=True
.. visualization-ref-renderer: name=local
.. visualization-ref-renderer: name=remote
.. visualization-ref-renderer: name=auto
.. visualization-ref-render-type: name=png
.. visualization-ref-render-type: name=svg
.. visualization-ref-render-type: name=pdf
.. visualization-ref-envvar: name=PLANTUML_JAR
.. visualization-ref-envvar: name=PLANTUML_HOST
.. visualization-ref-envvar: name=PYFCSTM_NO_GUI
.. visualization-ref-envvar: name=CI
.. visualization-ref-envvar: name=DISPLAY
.. visualization-ref-envvar: name=WAYLAND_DISPLAY
.. visualization-ref-envvar: name=MIR_SOCKET
.. visualization-ref-envvar: name=XDG_CACHE_HOME
.. visualization-ref-envvar: name=LOCALAPPDATA
.. visualization-ref-parser-form: group=value bool int float quoted-string none null tuple optional invalid-key invalid-value
.. visualization-ref-boundary: group=behavior renderer-auto-fallback suffix-mismatch check-mode headless-open strict-open remote-privacy cache-output local-backend-failure remote-network-failure backend-success-without-output source-only-plantuml rendered-image-visualize

心智模型
--------

可视化分成两个彼此独立的层次：

1. **PlantUML 源码层**。``PlantUMLOptions`` 决定生成的 PlantUML 文本里能看到哪些模型事实：变量、生命周期动作、
   保护条件、效果、事件、状态标签、层级深度和样式。
2. **渲染产物层**。``visualize`` 选择渲染后端、文件类型、输出路径和查看器行为。这些设置不改变 PlantUML 源码里的模型事实，
   只决定源码如何变成 ``png``、``svg`` 或 ``pdf``。

参考级选项场景
--------------

下面的参考表按字段做到闭合，但单个字段行不能展示选项如何组合。下列场景把最常见组合绑定到可观察结果和失败边界。

.. list-table:: 选项场景和边界
   :header-rows: 1

   * - 场景
     - 示例
     - 预期效果
     - 边界或反例
   * - 只用预设导出源码。
     - ``pyfcstm plantuml -i docs/source/tutorials/visualization/example.fcstm -l minimal -o /tmp/minimal.puml``
     - 使用 ``minimal`` 预设生成源码文本，不写图片。
     - 把 ``-t svg`` 传给 ``plantuml`` 是非法的；渲染类型属于 ``visualize``。
   * - 预设加窄覆盖。
     - ``pyfcstm plantuml -i docs/source/tutorials/visualization/example.fcstm -l full -c max_action_lines=3 -o /tmp/compact.puml``
     - 保持 full 可见性，同时把每个动作块限制为三行。
     - 预设建议使用 ``-l full``；``-c detail_level=full`` 也合法，若与显式 ``-l`` 冲突会输出 warning 并以 ``-l`` 为准。
   * - 事件导向图。
     - ``pyfcstm plantuml -i docs/source/tutorials/visualization/example.fcstm -c event_visualization_mode=both -o /tmp/events.puml``
     - 同时在转换和事件辅助结构中显示事件。
     - 非法枚举值会在选项解析阶段失败，不会调用渲染器。
   * - 无图形界面渲染。
     - ``pyfcstm visualize -i docs/source/tutorials/visualization/example.fcstm -t svg -o /tmp/example.svg --no-open``
     - 写出 SVG，并跳过桌面查看器启动。
     - 没有 ``--no-open`` 时，即使渲染成功，图形界面可用性也可能影响最后的打开步骤。
   * - 本地渲染隐私。
     - ``pyfcstm visualize -i docs/source/tutorials/visualization/example.fcstm --renderer local -p ./plantuml.jar --no-open``
     - 当 Java 和 jar 可用时，PlantUML 源码保留在本机。
     - 缺少 jar 或 Java 是本地后端失败，不是模型或 PlantUML 选项失败。
   * - 远程渲染便利性。
     - ``pyfcstm visualize -i docs/source/tutorials/visualization/example.fcstm --renderer remote --no-open``
     - 把 PlantUML 源码发送到配置的远程主机，并写出渲染产物。
     - 除非允许把源码发送到该主机，否则不要用于私有图表。

细节预设
--------

命令行 ``-l`` / ``--level`` 选项对应 ``PlantUMLOptions.detail_level``。先用它决定主要读者，再用 ``-c key=value``
补少量偏离预设的细节。

.. list-table:: 细节预设
   :header-rows: 1

   * - 预设
     - 解析后默认值
     - 适用场景
   * - ``minimal``
     - 显示变量定义、转换保护条件、转换效果和事件；隐藏生命周期动作和伪状态样式。
     - 面向汇报和架构视图，强调状态结构而非实现细节。
   * - ``normal``
     - 显示变量定义、转换保护条件、转换效果、事件和伪状态样式；隐藏生命周期动作。
     - 通用文档、代码审查和快速理解模型。
   * - ``full``
     - 显示变量定义、生命周期动作、转换保护条件、转换效果、事件和伪状态样式。
     - 深入调试、语义审查和生成运行时一致性讨论。

预设例子：

.. code-block:: bash

   pyfcstm plantuml -i machine.fcstm -l minimal -o machine.minimal.puml
   pyfcstm plantuml -i machine.fcstm -l normal -o machine.normal.puml
   pyfcstm plantuml -i machine.fcstm -l full -o machine.full.puml

PlantUML 选项字段
-----------------

默认值为 ``None`` 的选项由 ``PlantUMLOptions.to_config()`` 解析。解析顺序是：显式值、父级开关、细节预设、最终兜底值。
父级开关尤其影响生命周期动作：``show_enter_actions``、``show_during_actions``、``show_exit_actions``、
``show_aspect_actions``、``show_abstract_actions`` 和 ``show_concrete_actions`` 在为 ``None`` 时继承
``show_lifecycle_actions``。

.. list-table:: 完整 ``PlantUMLOptions`` 字段表
   :header-rows: 1

   * - 字段
     - 命令行形式
     - 默认值
     - 取值
     - 影响和说明
   * - ``detail_level``
     - ``-l minimal|normal|full``
     - ``normal``
     - ``minimal``、``normal``、``full``
     - 主预设。也可以通过 ``-c detail_level=...`` 提供。如果显式 ``-l/--level`` 与 ``-c`` 的值不一致，CLI 会输出 warning，并以显式 ``-l/--level`` 的值为准。
   * - ``show_variable_definitions``
     - ``-c show_variable_definitions=true``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 显示 ``def`` 变量清单。``None`` 从预设解析。
   * - ``variable_display_mode``
     - ``-c variable_display_mode=legend``
     - ``legend``
     - ``note``、``legend``、``hide``
     - 变量显示为 PlantUML 注释、图例表，或完全隐藏。
   * - ``variable_legend_position``
     - ``-c 'variable_legend_position=bottom right'``
     - ``top left``
     - ``top left``、``top center``、``top right``、``bottom left``、``bottom center``、``bottom right``、``left``、``right``、``center``
     - 变量图例位置。值里有空格时需要给整个 shell 参数加引号。
   * - ``state_name_format``
     - ``-c state_name_format=extra_name,name``
     - ``('extra_name',)``
     - ``name``、``extra_name``、``path`` 组成的元组
     - 状态标签组件。第一个可见组件是主标签，其余组件放在括号里。
   * - ``show_pseudo_state_style``
     - ``-c show_pseudo_state_style=true``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 应用伪状态视觉样式。``minimal`` 解析为 ``False``；``normal`` 和 ``full`` 解析为 ``True``。
   * - ``collapse_empty_states``
     - ``-c collapse_empty_states=true``
     - ``False``
     - 布尔值
     - 压缩没有可见动作文本的状态。
   * - ``show_lifecycle_actions``
     - ``-c show_lifecycle_actions=true``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 进入、期间、退出、切面、抽象和具体动作可见性的总开关。
   * - ``show_enter_actions``
     - ``-c show_enter_actions=true``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 覆盖生命周期父级开关时，只显示进入动作。
   * - ``show_during_actions``
     - ``-c show_during_actions=true``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 在需要可见生命周期细节时显示期间动作。
   * - ``show_exit_actions``
     - ``-c show_exit_actions=true``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 显示退出动作。
   * - ``show_aspect_actions``
     - ``-c show_aspect_actions=true``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 显示 ``>> during before`` 和 ``>> during after`` 切面动作。
   * - ``show_abstract_actions``
     - ``-c show_abstract_actions=true``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 显示抽象生命周期动作，常用于集成表面说明。
   * - ``show_concrete_actions``
     - ``-c show_concrete_actions=true``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 显示具体操作体，常用于实现审查。
   * - ``abstract_action_marker``
     - ``-c abstract_action_marker=symbol``
     - ``text``
     - ``text``、``symbol``、``none``
     - 抽象动作显示为文字、书名号样式标记，或不显示抽象标记。
   * - ``max_action_lines``
     - ``-c max_action_lines=3``
     - ``None``
     - 整数，Python 中也可为 ``None``
     - 限制每个动作的可见行数，适合完整图过高时使用。
   * - ``show_transition_guards``
     - ``-c show_transition_guards=false``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 显示或隐藏转换保护条件。
   * - ``show_transition_effects``
     - ``-c show_transition_effects=false``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 显示或隐藏转换效果块。
   * - ``transition_effect_mode``
     - ``-c transition_effect_mode=inline``
     - ``note``
     - ``note``、``inline``、``hide``
     - 选择链路注释效果、紧凑行内效果，或隐藏效果。
   * - ``show_events``
     - ``-c show_events=false``
     - ``None``
     - 布尔值，Python 中也可为 ``None``
     - 显示或隐藏转换上的事件名称。
   * - ``event_name_format``
     - ``-c event_name_format=extra_name,relpath``
     - ``('extra_name', 'relpath')``
     - ``name``、``extra_name``、``path``、``relpath`` 组成的元组
     - 事件标签组件。``path`` 是绝对路径；``relpath`` 在可用时沿用转换里的事件引用。
   * - ``event_visualization_mode``
     - ``-c event_visualization_mode=both``
     - ``none``
     - ``none``、``color``、``legend``、``both``、``dependency_view``
     - 加事件颜色、事件图例、两者都加，或不加特殊事件可视化。``dependency_view`` 是保留模式，不应作为普通图模式使用。
   * - ``event_legend_position``
     - ``-c event_legend_position=right``
     - ``right``
     - 与 ``variable_legend_position`` 相同的位置标签
     - 启用事件图例时的图例位置。
   * - ``max_depth``
     - ``-c max_depth=2``
     - ``None``
     - 整数，Python 中也可为 ``None``
     - 限制展开的层级深度，在更深处插入折叠状态标记。
   * - ``collapsed_state_marker``
     - ``-c collapsed_state_marker='[more]'``
     - ``...``
     - 字符串
     - ``max_depth`` 隐藏更深状态时显示的文本。
   * - ``use_skinparam``
     - ``-c use_skinparam=false``
     - ``True``
     - 布尔值
     - 是否包含 pyfcstm PlantUML 样式块。
   * - ``use_stereotypes``
     - ``-c use_stereotypes=false``
     - ``True``
     - 布尔值
     - 是否包含 ``<<pseudo>>``、``<<composite>>`` 等 PlantUML 构造型。
   * - ``custom_colors``
     - 仅 Python API（应用程序接口）
     - ``None``
     - 映射或 ``None``
     - ``color`` 和 ``both`` 事件模式使用的自定义事件颜色映射。命令行不解析该字典选项。

字段和渲染器例子卡片
--------------------------------

上面的表给出闭合字段列表；下面的卡片说明字段组在真实命令中怎样相互影响。这里故意重复：每一行都给具体命令、预期源码或渲染信号，以及选择或避免它的原因。

预设解析例子
~~~~~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 例子
   :header-rows: 1

   * - 用途
     - 命令
     - 预期效果
     - 选择规则
   * - 最小结构审查
     - ``pyfcstm plantuml -i machine.fcstm -l minimal -o machine.min.puml``
     - 显示层级、变量、转换保护条件/效果和事件；隐藏生命周期动作文本和伪状态样式。
     - 用于架构讨论，避免实现体分散注意力。
   * - 普通文档视图
     - ``pyfcstm plantuml -i machine.fcstm -l normal -o machine.normal.puml``
     - 增加伪状态样式，同时隐藏生命周期动作。
     - 用于大多数文档和审查片段。
   * - 完整语义审查
     - ``pyfcstm plantuml -i machine.fcstm -l full -o machine.full.puml``
     - 显示生命周期动作族，以及由细节预设控制的具体/抽象动作可见性。
     - 用于语义审查、生成运行时对齐或调试。
   * - 预设后覆盖
     - ``pyfcstm plantuml -i machine.fcstm -l minimal -c show_lifecycle_actions=true -o machine.min-actions.puml``
     - 显式值优先于预设默认值。
     - 仅在最小图需要补一个语义维度时少量使用。

审查说明：
  如果命令改变源码可见性，检查生成的 ``.puml``。如果命令改变渲染行为，检查 ``visualize --check`` 或渲染产物路径。

变量和状态标签例子
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 例子
   :header-rows: 1

   * - 用途
     - 命令
     - 预期效果
     - 选择规则
   * - 图例变量
     - ``pyfcstm plantuml -i machine.fcstm -c variable_display_mode=legend -o machine.vars.puml``
     - 变量定义渲染在 PlantUML 图例中。
     - 适合变量是整张图全局上下文的情况。
   * - 隐藏变量
     - ``pyfcstm plantuml -i machine.fcstm -c variable_display_mode=hide -o machine.no-vars.puml``
     - 变量清单会从源码中移除。
     - 适合只展示结构的图。
   * - 双状态标签
     - ``pyfcstm plantuml -i machine.fcstm -c state_name_format=extra_name,name -o machine.labels.puml``
     - 状态标签同时包含可读额外名称和原始模型名。
     - 适合生成标识符和 DSL 名称都重要的情况。
   * - 折叠深度
     - ``pyfcstm plantuml -i machine.fcstm -c max_depth=2 -c collapsed_state_marker="[more]" -o machine.depth.puml``
     - 超过深度的后代会被标记替代。
     - 适合大型层级模型。

审查说明：
  如果命令改变源码可见性，检查生成的 ``.puml``。如果命令改变渲染行为，检查 ``visualize --check`` 或渲染产物路径。

生命周期可见性例子
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 例子
   :header-rows: 1

   * - 用途
     - 命令
     - 预期效果
     - 选择规则
   * - 生命周期总开关
     - ``pyfcstm plantuml -i machine.fcstm -c show_lifecycle_actions=true -o machine.lifecycle.puml``
     - enter、during、exit、切面、抽象和具体动作族继承可见性默认值。
     - 用于生命周期顺序属于审查内容的情况。
   * - 只看抽象钩子
     - ``pyfcstm plantuml -i machine.fcstm -c show_lifecycle_actions=false -c show_abstract_actions=true -o machine.hooks.puml``
     - 抽象扩展点保持可见，具体动作体保持隐藏。
     - 用于集成表面审查。
   * - 限制动作文本
     - ``pyfcstm plantuml -i machine.fcstm -l full -c max_action_lines=3 -o machine.short-actions.puml``
     - 长动作体会在配置行数后截断。
     - 用于完整图过高的情况。
   * - 只审查切面
     - ``pyfcstm plantuml -i machine.fcstm -c show_lifecycle_actions=false -c show_aspect_actions=true -o machine.aspects.puml``
     - 后代周期 before/after 切面可见，其他生命周期体隐藏。
     - 用于审查横切行为。

审查说明：
  如果命令改变源码可见性，检查生成的 ``.puml``。如果命令改变渲染行为，检查 ``visualize --check`` 或渲染产物路径。

转换和事件例子
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 例子
   :header-rows: 1

   * - 用途
     - 命令
     - 预期效果
     - 选择规则
   * - 隐藏保护条件
     - ``pyfcstm plantuml -i machine.fcstm -c show_transition_guards=false -o machine.no-guards.puml``
     - 转换标签省略保护条件。
     - 仅在保护条件与读者无关时使用。
   * - 内联效果
     - ``pyfcstm plantuml -i machine.fcstm -c transition_effect_mode=inline -o machine.inline-effects.puml``
     - 转换效果紧凑显示在转换上，而不是注释块中。
     - 用于较短的效果体。
   * - 事件图例
     - ``pyfcstm plantuml -i machine.fcstm -c event_visualization_mode=legend -o machine.event-legend.puml``
     - 事件进入图例，但不为转换着色。
     - 用于事件名频繁重复的情况。
   * - 事件颜色和图例
     - ``pyfcstm plantuml -i machine.fcstm -c event_visualization_mode=both -o machine.event-colors.puml``
     - 事件会被着色并列入图例。
     - 用于事件流图。

审查说明：
  如果命令改变源码可见性，检查生成的 ``.puml``。如果命令改变渲染行为，检查 ``visualize --check`` 或渲染产物路径。

渲染器和环境例子
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 例子
   :header-rows: 1

   * - 用途
     - 命令
     - 预期效果
     - 选择规则
   * - 只导出源码
     - ``pyfcstm plantuml -i machine.fcstm -o machine.puml``
     - 不检查也不使用渲染器。
     - 即使 Java 或网络渲染不可用也安全。
   * - 后端检查
     - ``pyfcstm visualize --check --renderer auto``
     - 报告本地和远程可用性，并在不解析 DSL 的情况下退出。
     - 在 CI 渲染任务前使用。
   * - 缓存输出
     - ``pyfcstm visualize -i machine.fcstm --no-open``
     - 省略 -o 时写入 pyfcstm visualize 缓存。
     - 仅用于本地预览，不用于可复现构建输出。
   * - 严格打开
     - ``pyfcstm visualize -i machine.fcstm --strict-open``
     - 查看器启动失败会变成命令失败。
     - 只用于必须打开图片的桌面工作流。

审查说明：
  如果命令改变源码可见性，检查生成的 ``.puml``。如果命令改变渲染行为，检查 ``visualize --check`` 或渲染产物路径。

非法取值例子
~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 例子
   :header-rows: 1

   * - 用途
     - 命令
     - 预期效果
     - 选择规则
   * - 未知字段
     - ``pyfcstm plantuml -i machine.fcstm -c does_not_exist=true``
     - 失败原因是该键不是 PlantUMLOptions 字段。
     - 检查完整字段表。
   * - 错误整数
     - ``pyfcstm plantuml -i machine.fcstm -c max_depth=abc``
     - 失败原因是 max_depth 需要整数或 None。
     - 使用 2 这样的数字。
   * - 错误渲染类型后缀
     - ``pyfcstm visualize -i machine.fcstm -o machine.svg -t png --no-open``
     - 在渲染前失败，因为后缀和类型不一致。
     - 使用 -o machine.png 或 -t svg。
   * - 私有源码走远程
     - ``pyfcstm visualize -i private.fcstm --renderer remote --no-open``
     - 这可能成功，但会把 PlantUML 源码发送给服务。
     - 私有图使用本地渲染。

审查说明：
  如果命令改变源码可见性，检查生成的 ``.puml``。如果命令改变渲染行为，检查 ``visualize --check`` 或渲染产物路径。

解析轨迹：生命周期动作
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

生命周期可见性是用户最容易误解选项模型的地方。解析后的值并不只是 dataclass 默认值：

1. 显式子开关（例如 ``show_enter_actions=false``）最优先。
2. 如果子开关是 ``None``，并且父开关 ``show_lifecycle_actions`` 是显式值，则继承父开关。
3. 如果父开关也是 ``None``，则由所选细节预设提供默认值。
4. 最终兜底值只在这些步骤之后应用。

.. list-table:: 生命周期解析例子
   :header-rows: 1

   * - 输入
     - 解析含义
     - 读者可见结果
   * - ``-l minimal``
     - 生命周期父开关和子开关解析为 false。
     - 生命周期文本隐藏。
   * - ``-l full``
     - 生命周期父开关和子开关解析为 true。
     - 除非其他选项隐藏，enter/during/exit/切面/抽象/具体动作都可见。
   * - ``-l full -c show_concrete_actions=false``
     - 具体动作体可见性显式为 false；其他 full 预设动作组保持可见。
     - 抽象钩子可以保持可见，同时隐藏实现体。
   * - ``-c show_lifecycle_actions=false -c show_enter_actions=true``
     - 对 enter 动作来说，显式子开关覆盖显式父开关。
     - 即使其他生命周期组保持隐藏，enter 动作仍可见。


中文说明
~~~~~~~~

命令、选项、字段名和环境变量保持原文；解释性文字应使用中文术语。后续扩写本页时，不要用 marker 行数代替真实例子和边界说明。


逐字段场景矩阵
--------------

上面的完整字段表是封闭清单；下面的矩阵更偏实际审查：每个公开字段都有两个常规例子和一个边界例子。需要证明某个图形选择是有意为之，而不是偶然产物时，应使用这组矩阵。

.. list-table:: 源可见性与标签字段
   :header-rows: 1

   * - 字段
     - 例子 A
     - 例子 B
     - 边界或反例
   * - ``detail_level``
     - ``-l minimal`` 用于小型层次审查。
     - ``-l full`` 用于生命周期动作主题。
     - ``-l normal -c detail_level=full`` 会输出冲突 warning，并使用 ``normal``，因为这里的 ``normal`` 是通过 ``-l`` 显式写出的。省略 ``-l`` 时只是使用 Click 默认值，不会形成第二次显式赋值。
   * - ``show_variable_definitions``
     - ``-c show_variable_definitions=true`` 用于在审查中证明变量声明。
     - ``-c show_variable_definitions=false`` 用于只看结构的图。
     - 即使本开关为 true，``variable_display_mode=hide`` 也会隐藏变量。
   * - ``variable_display_mode``
     - ``legend`` 让文档页面里的变量更紧凑。
     - ``note`` 让变量在状态图旁更醒目。
     - ``hide`` 不是位置选项，而是抑制变量输出。
   * - ``variable_legend_position``
     - ``top left`` 会把右侧留给事件图例。
     - ``bottom right`` 适合图顶部很密的情况。
     - shell 中包含空格的值需要加引号。
   * - ``state_name_format``
     - ``extra_name`` 在存在显示名时展示显示名。
     - ``extra_name,name`` 同时保留人类标签和 DSL 标识符。
     - ``path`` 可能让大图变吵；只在需要消歧时使用。
   * - ``show_pseudo_state_style``
     - ``true`` 让 normal/full 图里的伪状态更容易辨认。
     - ``false`` 让 minimal 图更少样式干扰。
     - 它只影响样式，不影响模型中是否存在伪状态。
   * - ``collapse_empty_states``
     - ``true`` 缩短没有可见动作文本的状态。
     - ``false`` 保留常规 PlantUML 状态块，便于阅读。
     - 如果生命周期细节被隐藏，某个状态可能视觉上为空，但实际有隐藏动作。
   * - ``max_depth``
     - ``1`` 只保留根层结构，适合高层审查。
     - ``2`` 展示一层嵌套，同时隐藏更深细节。
     - 它只隐藏图形细节，不删除模型状态。
   * - ``collapsed_state_marker``
     - ``...`` 紧凑且中性。
     - ``[hidden children]`` 对文档读者更明确。
     - 只有 ``max_depth`` 确实折叠后代时，标记才会出现。

.. list-table:: 生命周期与动作字段
   :header-rows: 1

   * - 字段
     - 例子 A
     - 例子 B
     - 边界或反例
   * - ``show_lifecycle_actions``
     - ``true`` 用于审查 entry/during/exit 顺序。
     - ``false`` 用于更关注转换和层次而不是动作体的图。
     - 子开关只有显式设置时才会覆盖它。
   * - ``show_enter_actions``
     - 配合 ``show_lifecycle_actions=false`` 和 ``true``，单独突出初始化钩子。
     - 配合 ``show_lifecycle_actions=true`` 和 ``false``，隐藏嘈杂的 entry 细节。
     - Python 中的 ``None`` 表示继承，不是 false。
   * - ``show_during_actions``
     - ``true`` 用于周期行为审查。
     - ``false`` 用于只强调转换。
     - aspect 形式的 ``during`` 钩子由 ``show_aspect_actions`` 分开控制。
   * - ``show_exit_actions``
     - ``true`` 用于清理行为重要的场景。
     - ``false`` 用于紧凑状态清单。
     - 隐藏 exit 动作不会隐藏转换 effect。
   * - ``show_aspect_actions``
     - ``true`` 展示 ``>> during before`` 和 ``>> during after`` 钩子。
     - ``false`` 表示读者只需要叶状态本地动作。
     - 它关注 aspect 钩子，不是普通转换 guard。
   * - ``show_abstract_actions``
     - ``true`` 用于让生成代码集成钩子可见。
     - ``false`` 用于只审查具体操作。
     - 生命周期可见性允许动作组之后，它才继续过滤动作。
   * - ``show_concrete_actions``
     - ``true`` 用于审查赋值和操作体。
     - ``false`` 用于只展示抽象扩展点。
     - 它不改变生成运行时代码行为。
   * - ``abstract_action_marker``
     - ``text`` 保留 DSL 词 ``abstract``。
     - ``symbol`` 使用紧凑的 ``«abstract»`` 标记。
     - ``none`` 可能隐藏差异；只有图注解释了选择时才使用。
   * - ``max_action_lines``
     - ``3`` 让 normal 图中的长动作更可读。
     - ``1`` 只显示第一行作为定位信息。
     - ``0`` 或 ``None`` 不像正整数那样提供有用的行数限制。

.. list-table:: 转换、事件与样式字段
   :header-rows: 1

   * - 字段
     - 例子 A
     - 例子 B
     - 边界或反例
   * - ``show_transition_guards``
     - ``true`` 用于可达性和条件审查。
     - ``false`` 用于纯拓扑图。
     - 隐藏 guard 可能让互斥路径看起来有歧义。
   * - ``show_transition_effects``
     - ``true`` 用于变量更新重要的场景。
     - ``false`` 用于紧凑路由图。
     - 即使图中隐藏，effect 仍可能存在于模型中。
   * - ``transition_effect_mode``
     - ``note`` 让长 effect 不挤在边标签上。
     - ``inline`` 适合短赋值。
     - ``hide`` 会在 effect 存在时也抑制文本。
   * - ``show_events``
     - ``true`` 用于解释事件触发转换。
     - ``false`` 用于只关注可能移动路径的图。
     - 事件被隐藏时，事件颜色和图例没有意义。
   * - ``event_name_format``
     - ``extra_name,relpath`` 紧凑且面向用户。
     - ``name,path`` 适合绝对归属很重要的场景。
     - ``relpath`` 会在可用时跟随转换里的事件引用。
   * - ``event_visualization_mode``
     - ``color`` 给事件族着色但不增加图例。
     - ``both`` 同时使用颜色和图例，适合文档。
     - ``dependency_view`` 是保留模式，不应当作普通事件模式。
   * - ``event_legend_position``
     - ``right`` 把事件解释放在图旁边。
     - ``bottom center`` 适合宽图。
     - 只有启用事件图例输出时，它才有意义。
   * - ``use_skinparam``
     - ``true`` 应用 pyfcstm 默认 PlantUML 样式。
     - ``false`` 让下游 PlantUML 主题接管样式。
     - 关闭它可能降低伪状态/组合状态差异的可见性。
   * - ``use_stereotypes``
     - ``true`` 输出 ``<<pseudo>>`` 等 stereotype。
     - ``false`` 产生更朴素的 PlantUML 源。
     - 某些样式规则依赖 stereotype，因此关闭它可能改变视觉含义。
   * - ``custom_colors``
     - Python API 可以把事件组映射到稳定颜色。
     - 用于需要匹配图例调色板的发布级图。
     - CLI 不能解析这个字段的字典值。

.. list-table:: 渲染器与环境决策字段
   :header-rows: 1

   * - 决策
     - 例子 A
     - 例子 B
     - 边界或反例
   * - 渲染类型
     - ``-t svg`` 用于可缩放文档。
     - ``-t png`` 用于截图或快速预览。
     - 提供后缀时，输出后缀必须匹配类型。
   * - 渲染器模式
     - ``--renderer local`` 用于私有图。
     - ``--renderer remote`` 用于由已批准服务负责渲染的场景。
     - ``--renderer auto`` 可能在本地失败后退回远程。
   * - 本地后端路径
     - ``-j /usr/bin/java`` 固定 Java 可执行文件。
     - ``-p ./plantuml.jar`` 固定 PlantUML jar。
     - 这些选项不影响远程渲染。
   * - 远程后端主机
     - ``-r http://www.plantuml.com/plantuml`` 显式使用公共默认服务。
     - ``PLANTUML_HOST=https://plantuml.internal/plantuml`` 使用内部服务。
     - 远程渲染会把源文本发送到该主机。
   * - 查看器行为
     - ``--no-open`` 是稳定脚本写法。
     - 只有打开查看器本身也是需求时，才使用 ``--strict-open``。
     - CI、``PYFCSTM_NO_GUI`` 和缺失显示变量都可能跳过普通 ``--open``。

类型化 ``-c`` 取值语法
----------------------

命令行接受重复的 ``-c key=value`` 参数，并使用 pyfcstm 其他配置路径共用的解析辅助函数解析取值。

.. list-table:: 取值形式
   :header-rows: 1

   * - 形式
     - 例子
     - 结果
     - 说明
   * - 布尔值
     - ``true``、``yes``、``1``、``false``、``no``、``0``
     - Python ``bool``
     - 布尔字段只接受这些形式。
   * - 整数
     - ``3``、``0``
     - Python ``int``
     - 用于 ``max_depth`` 和 ``max_action_lines``。
   * - 浮点数
     - ``1.5``
     - Python ``float``
     - 自动解析器支持浮点数，当前 PlantUML 命令行字段不需要浮点专用选项。
   * - 带引号字符串
     - ``'variable_legend_position=bottom right'``
     - Python ``str``
     - 值中含空格时，应给整个 shell 参数加引号。
   * - ``none`` / ``null``
     - ``none``、``null``
     - 自动模式或 None 类型字段里的 Python ``None``
     - 多数命令行字段使用显式具体类型，因此 ``None`` 主要用于 Python API。
   * - 元组
     - ``state_name_format=extra_name,name``
     - 字符串元组
     - 用于 ``state_name_format`` 和 ``event_name_format``。
   * - 可选值
     - 省略选项，或 Python 中显式传 ``None``
     - 继承/解析后的值
     - 可选布尔值经由父级开关和预设解析。
   * - 无效键
     - ``-c does_not_exist=true``
     - 命令失败
     - 未知键会在 CLI 配置边界被拒绝，并给出支持键列表；接近的拼写还会给出建议。
   * - 无效值
     - ``-c max_depth=abc``
     - 命令失败
     - 类型解析会报告出错的键。

命令行例子：

.. code-block:: bash

   pyfcstm plantuml -i machine.fcstm -c show_events=true -c max_depth=2
   pyfcstm plantuml -i machine.fcstm -c state_name_format=extra_name,name
   pyfcstm plantuml -i machine.fcstm -c 'variable_legend_position=bottom right'

Python API（应用程序接口）例子：

.. code-block:: python

   from pyfcstm.model.plantuml import PlantUMLOptions

   api_surface = PlantUMLOptions(
       detail_level='full',
       show_concrete_actions=False,
       show_abstract_actions=True,
       abstract_action_marker='symbol',
   )

   event_view = PlantUMLOptions(
       event_visualization_mode='both',
       custom_colors={'System.Start': '#00AA00'},
   )

Python Diagram 接口和浏览器查看器
----------------------------------

浏览器查看器是独立于上文 PlantUML 选项的公开路径，直接消费已解析模型，
并写出可移植 JSON 或自包含 HTML 文件。

.. list-table:: Python Diagram 公开取值
   :header-rows: 1

   * - 取值
     - 可接受取值或默认值
     - 行为
   * - ``DiagramOptions.detail_level``
     - ``minimal``、``normal``\ （默认）、``full``
     - 选择渲染器的细节预设，三档各自画出不同的图。``minimal`` 把转换 effect 内联显示、
       边保持中性描边，事件只出现在图例中；``normal``\ （默认）把 effect 放进便签，
       并按事件给边染色；``full`` 在\ **叶子状态**\ 的标题下方追加该状态自身的事件与
       生命周期动作；复合状态改为显示其子状态，任何档位下都不会获得这些行。
       详情面板无论哪个预设都会列出状态的动作，所以档位决定的是\ **图上画什么**\ ，
       而不是有哪些信息可读。
   * - ``DiagramOptions.direction``
     - ``TB``\ （默认）或 ``LR``
     - 选择从上到下或从左到右的布局。
   * - ``DiagramOptions.palette``
     - ``default``、``nord``、``solarized``、``darcula`` 或 ``None``
     - 选择查看器配色。
   * - ``DiagramOptions.mode``
     - ``light``、``dark``、``auto`` 或 ``None``
     - 选择初始颜色模式。
   * - ``DiagramOptions.cjk_locale``
     - ``sc``、``tc``、``hk``、``jp`` 或 ``kr``\ （默认 ``sc``）
     - 在 HTML 中嵌入对应地区的 CJK 字体对。
   * - ``DiagramViewState.mode``
     - ``compare``\ （默认）、``fcstm`` 或 ``diagram``
     - 选择源码、图形或联动对比视图。
   * - ``DiagramViewState.zoom``
     - 有限正数或 ``None``\ （默认 ``None``\ ）
     - 设置初始缩放；布尔值、零、负数、NaN 和无穷值会失败。``None`` 表示不指定，
       由查看器把整幅图形适配到视口。
   * - ``DiagramViewState.pan_x`` / ``pan_y``
     - 有限数或 ``None``\ （默认 ``None``\ ）
     - 设置初始平移量。``None`` 表示沿用适配后的取景；一旦 ``zoom`` / ``pan_x`` /
       ``pan_y`` 中任意一项被指定，其余为 ``None`` 的字段回退到 ``1.0`` 与 ``0.0``\ ，
       使显式请求被精确遵循。

``model.diagram(...)`` 返回不可变的 ``Diagram`` 快照。``to_dict()`` 和
``to_json()`` 不包含绝对路径、源码范围或编辑器选择状态。``to_html()``
返回一份完整 HTML 字符串；``save("name.json")`` 和 ``save("name.html")``
使用原子替换：保存被中断时，原有文件的内容与权限原样保留。被覆盖的文件保持它
原来的权限，新建的文件则按你的 umask 取值，与该目录下任何新文件一致——因此去掉
写位的 umask 会产出只读结果，而 ``save()`` 仍能替换它，因为它属于你。属于其他
用户且你无法写入的文件会被拒绝；在 Windows 上，被标记为只读的文件同样被拒绝。
``Diagram.show()`` 和 ``StateMachine.show()`` 同样返回 HTML 路径。
带窗口且未指定路径时，``show()`` 会阻塞到窗口关闭，随后删除它写出的文档，因此
返回的路径届时已不存在——想保留查看器请显式指定输出路径。不带窗口且未指定路径时
没有任何代码删除它。两种情况下文件都以 0600 写在一个只有你能进入的目录里，因为
查看器内嵌模型源码：由文档派生的名字、以及约 29 MB 文档的精确大小，对任何能列出
它们的人来说都足以识别是哪幅图。再次展示同一幅图会返回同一个文件。这种复用跟随的是
目录而不是进程：你的另一个进程只要解析到同一个目录，拿到的就是同一个路径，fork 出来的
子进程则直接继承它——因此这个文件在删除上也是共享的，同伴进程清理自己拿到的返回值时
删掉的就是你的文件。当那个目录被发现属于他人或对他人开放时，每次解析各建一个自己的
目录并给出一条警告，此时两个互不相干的进程各用一份，而 fork 出来的子进程仍然共享。
需要一个只有你能删除的文档时，请显式指定输出路径。在 Windows 上这依赖 ``%TEMP%``
按账户隔离（默认如此）：多用户共享的 ``TEMP`` 在这里无法检测，且用 python.org 的安装包时
目录权限只从 3.12.4 起才被应用——这种场景请自己指定输出路径。

HTML 查看器可以在浏览器中下载 SVG、PNG 和矢量 PDF。Python 的
``to_svg()``、``to_png()`` 和 ``to_pdf()`` 在后续无头交付阶段之前会主动抛出
``DiagramUnavailableError``。没有 Chromium 系浏览器时，``show()`` 会先写出
HTML，再抛出同一类型的能力错误；使用 ``show(open_window=False)`` 可避免浏览器依赖。

生成 HTML 查看器只需要浏览器，不需要额外依赖；\ ``DiagramAssetEngine``\ 的无头
渲染需要可选的 MiniRacer 运行时，由 ``pip install pyfcstm[viz]`` 提供，缺少时
引擎抛出的 ``DiagramUnavailableError`` 会直接给出该命令。安装这个 extra
**不会**\ 启用 ``to_svg()`` / ``to_png()`` / ``to_pdf()``\ ——它们无论如何都要
等无头交付阶段。

未知字段、重复蛇形/驼峰别名、无效枚举值和无效数字会抛出 ``ValueError``\ ；
``collapsed_state_ids`` 不是 ID 字符串序列时抛出 ``TypeError``\ ，包括把单个 ID
直接写成字符串这一常见错误。

``with_options`` 与 ``with_view_state`` 的关键字形式是部分更新：未指名的字段保持
原值；以位置参数传入的值则整体替换。
缺失或不可用的查看器/WASM/字体资源会抛出 ``DiagramAssetError``，并给出开发
环境的 ``make build_assets`` 修复指引，或给出已安装包应使用的 issue URL。

同步导出与尺寸限额
------------------

``to_svg()``\ 、\ ``to_png(scale=...)``\ 和 ``to_pdf()`` 不需要浏览器即可导出。
它们依赖 ``pip install pyfcstm[viz]`` 提供的可选渲染运行时；缺少该运行时时各自抛出
``DiagramUnavailableError``\ ，并在消息中点名该 extra。\ ``save()`` 会把 ``.svg``\ 、
``.png``\ 、\ ``.pdf`` 后缀路由到它们，命令行同样接受这三种后缀以及 ``--scale``\ 。

.. list-table:: 同步导出接口
   :header-rows: 1

   * - 调用
     - 返回
     - 说明
   * - ``Diagram.to_svg()``
     - ``str``
     - 展开形态（expanded form）：字形与箭头已转为路径，因此文档不含 ``<text>``\ 、
       ``<marker>`` 或字体依赖，在没有安装本项目字体的机器上也渲染一致。渲染器的
       原始规范 SVG 是内部中间产物，不是这里的返回值。
   * - ``Diagram.to_png(scale=1.0)``
     - ``bytes``
     - 经固定版本的 resvg 后端栅格化，不透明，尺寸为 ``ceil(size * scale)`` 像素。
   * - ``Diagram.to_pdf()``
     - ``bytes``
     - 单页，页面尺寸与图一致，以矢量绘制且不含任何位图对象。文字为轮廓，
       所以文档\ **不可搜索**\ ——这是它无需本项目字体即可渲染的代价。
   * - ``Diagram._repr_svg_()``
     - ``str`` 或 ``None``
     - Notebook 表示形式，与上面同为展开形态的 SVG。缺少可选运行时时返回 ``None``\ ，
       因为在 repr 钩子里抛异常会把整个单元格输出替换成回溯信息。

.. note::
   查看器自带的 PNG 下载按固定 2x 栅格化，而 ``to_png()`` 默认为 1x。
   因此把下载得到的文件与 API 产出的文件相比，会看到像素数相差一倍——那是两个不同的请求，
   而非两侧不一致；传入 ``scale=2`` 即可同尺度比较。

每个导出都有上限。限额在 Python 侧、进入栅格化器或 PDF 写入器\ **之前**\ 检查，
因此不可能的请求会被明确指出，而不是靠耗尽内存被发现。

.. list-table:: 导出尺寸限额
   :header-rows: 1

   * - 限额
     - 取值
     - 超限时抛出
   * - ``scale``
     - ``0 < scale <= 4``
     - ``ValueError``
   * - 缩放后宽、高各自
     - ``<= 16384`` 像素
     - ``DiagramRenderLimitError``
   * - 缩放后像素总数
     - ``<= 16777216``
     - ``DiagramRenderLimitError``
   * - 原始 RGBA 缓冲区
     - ``<= 67108864`` 字节，即像素上限的四倍
     - 按像素上限报告
   * - 编码后 PNG
     - ``<= 33554432`` 字节
     - ``DiagramRenderLimitError``
   * - 编码后 SVG 或 PDF
     - ``<= 67108864`` 字节
     - ``DiagramRenderLimitError``

``DiagramRenderLimitError`` 带有 ``limit_name``\ ，它的取值只有 ``edge``\ 、
``pixels``\ 、\ ``png``\ 、\ ``pdf`` 和 ``svg``\ 。**没有** ``raw_rgba``\ ：原始缓冲区是每像素四字节，
其上界就是像素上界的四倍，所以任何大到能触及它的请求都已经先以"像素超限"被拒。
上表列出该数字，是因为文档化的限额集合里包含一个缓冲区尺寸，而不是因为它是一条独立边界。

编码后尺寸的限额在 Python 导出路径上执行，因为字节是在那里产生的。浏览器下载路径执行
scale、边长与像素三条限额，不衡量自身输出。

``DiagramRenderLimitError`` 是 ``DiagramRenderError`` 的\ **同级类**\ 而非子类。
两者描述不同情形、对应不同处置：渲染失败意味着渲染器被要求做某事却做不到，
限额失败意味着它根本没有被要求。降低 ``scale`` 只能修好后者，
所以 ``except DiagramRenderError`` 不应把它一并吞掉。

错误消息会写明原始尺寸、缩放后尺寸、触发的限额以及应当改什么，
因为仅说"太大"并不能告诉调用者哪个 ``scale`` 才装得下。

浏览器下载路径执行同一组产品限额，超限同样拒绝。此外它还会在浏览器画布真实存在的
能力上限（\ ``RASTER_MAX_SIDE``\ 、\ ``RASTER_MAX_AREA``\ ）处\ **夹紧**\ ——
那不是产品政策：一张高图在 2x 下曾产出空 blob，把 SVG 与 PDF 下载一起带崩。
每个产品限额都严于它所遮蔽的能力上限，因此拒绝总是先触发，夹紧只是普通输入永远
到不了的第二层防御。

渲染器和文件选项
----------------

这些选项只属于 ``visualize``，不影响 PlantUML 源码内容。

.. list-table:: 渲染器和文件事实
   :header-rows: 1

   * - 事实
     - 取值
     - 含义
   * - 渲染器模式
     - ``local``、``remote``、``auto``
     - ``local`` 使用 Java 和 PlantUML jar；``remote`` 使用 PlantUML 服务；``auto`` 先试本地再试远程。
   * - 渲染类型
     - ``png``、``svg``、``pdf``
     - 输出文件类型。提供后缀时，输出后缀必须和所选类型一致。
   * - 缓存路径
     - 平台相关
     - 省略 ``visualize -o`` 时使用。Linux 遵循 ``XDG_CACHE_HOME``；Windows 遵循 ``LOCALAPPDATA``。
   * - 检查模式
     - ``pyfcstm visualize --check``
     - 检查渲染器可用性并退出，不解析 DSL 文件。
   * - 打开模式
     - ``--open`` / ``--no-open`` / ``--strict-open``
     - 控制渲染后是否启动查看器。无图形界面环境会跳过查看器，除非请求严格模式。

环境变量
--------

.. list-table:: 环境变量
   :header-rows: 1

   * - 变量
     - 使用者
     - 含义
   * - ``PLANTUML_JAR``
     - ``visualize --renderer local``
     - 省略 ``-p`` / ``--plantuml-jar`` 时的默认 PlantUML jar 路径。
   * - ``PLANTUML_HOST``
     - ``visualize --renderer remote``
     - 省略 ``-r`` / ``--remote-host`` 时的默认远程 PlantUML 服务。
   * - ``PYFCSTM_NO_GUI``
     - ``visualize --open``
     - 真值会禁用自动启动查看器。
   * - ``CI``
     - ``visualize --open``
     - 真值会把环境视作无图形界面环境。
   * - ``DISPLAY`` / ``WAYLAND_DISPLAY`` / ``MIR_SOCKET``
     - Linux 查看器检测
     - Linux 上通常至少有一个变量表示图形会话存在。
   * - ``XDG_CACHE_HOME``
     - Linux 缓存输出
     - 省略 ``visualize -o`` 时的基础缓存目录。
   * - ``LOCALAPPDATA``
     - Windows 缓存输出
     - Windows 上省略 ``visualize -o`` 时的基础缓存目录。

有序区域的画法
--------------

含有 ``region`` 块的状态按并发状态绘制，而不是画成一组普通子状态：区域（region）没有自己的边框，也不会成为箭头的起点或终点。同一批模型在四处按同一约定绘制：``pyfcstm plantuml`` / ``pyfcstm visualize``\ （PlantUML 文本）、``StateMachine.diagram()``\ （可移植快照）、``pyfcstm diagram``\ （JSON、HTML 查看器或 SVG/PNG/PDF 导出）和 VS Code 预览。示例模型放在本页同目录：:download:`region_pipeline.fcstm <region_pipeline.fcstm>`\ （两个区域、拥有者（owner）与区域上各一个切面、调用 ``active(...)`` 的条件）、:download:`region_nested.fcstm <region_nested.fcstm>`\ （嵌套拥有者、在区域内使用而声明的事件）、:download:`region_single.fcstm <region_single.fcstm>`\ （单个区域）、:download:`controller.fcstm </_models/controller.fcstm>`\ （教程里的控制器，拥有者上的强制转换）和 :download:`region_case_alias.fcstm.txt <region_case_alias.fcstm.txt>`\ （只差字母大小写的名字）。把它们下载到一个空目录即可运行这些命令。

.. literalinclude:: region_pipeline.fcstm
   :language: fcstm
   :caption: region_pipeline.fcstm

.. literalinclude:: region_nested.fcstm
   :language: fcstm
   :caption: region_nested.fcstm

.. literalinclude:: region_single.fcstm
   :language: fcstm
   :caption: region_single.fcstm

.. literalinclude:: /_models/controller.fcstm
   :language: fcstm
   :caption: controller.fcstm

.. literalinclude:: region_case_alias.fcstm.txt
   :language: fcstm
   :caption: region_case_alias.fcstm.txt

PlantUML 导出
~~~~~~~~~~~~~

.. list-table:: 区域怎样导出
   :header-rows: 1
   :widths: 24 76

   * - 模型事实
     - PlantUML 文本
   * - 拥有者的一个区域
     - 拥有者 ``state ... {`` 块内的一个并发分区。第一行是 ``note as <别名>`` 块，首行为 ``**region N: 名字**``。``N`` 是区域的书写位置，也是区域的执行顺序。
   * - 两个区域之间的分隔
     - 仅含 ``--`` 的一行。单个区域（``region_single.fcstm``）不产生 ``--``，但仍写出 ``region 1:`` 注释。
   * - 写在区域内的 ``>> during before`` / ``>> during after``
     - 只在切面可见时作为该区域注释里的额外行：``-l full``，或 ``-c show_lifecycle_actions=True``\ （切面跟随它）；``-c show_lifecycle_actions=True -c show_aspect_actions=False`` 再次隐藏它们；生命周期动作被隐藏时，单独写 ``-c show_aspect_actions=True`` 没有效果。``normal`` 预设下注释只有标题行。
   * - 写在拥有者或祖先上的 ``>> during before`` / ``>> during after``
     - 拥有者状态的一行描述（``line__work : >> during before {...}``），与任何复合状态相同，只在切面可见时出现（``-l full``，或 ``-c show_lifecycle_actions=True`` 且没有 ``-c show_aspect_actions=False``）；不会复制到各区域里。
   * - 区域内的状态与转换
     - 画在该区域注释之后、下一个 ``--`` 之前；区域的 ``[*] -->`` 初始箭头属于它自己的分区。
   * - 写在区域内的事件
     - 归该区域所有：图例路径是从根出发（不含根名）经过区域的路径，例如 ``/Work.Intake.Fill``。两个区域里的同名事件是两个事件。
   * - 条件里的 ``active("拥有者.区域.状态")``
     - 按书写原样输出，带经过区域的完整路径。模型转换加入的隐藏标志变量不画。
   * - 拥有者上的强制转换（``!Running -> Idle : /Stop``）
     - 从拥有者画一次，按书写形式。展开出的转换与隐藏的 ``__forced_*`` 变量都不画，变量图例也不列出它。
   * - ``max_depth``
     - 区域算一层。区域里被折叠的内容是该区域分区内的一个 ``state "..."``；区域注释与 ``--`` 分隔线保留。

下面是真实输出。``...`` 表示省略的文本：skinparam 块、变量图例，以及下文没有讨论的行。

.. code-block:: console

   $ pyfcstm plantuml -i region_pipeline.fcstm
   ...
   state "Line" as s_0_line <<composite>> {
       state "Idle" as s_0_line_0_idle
       state "Work" as s_0_line_0_work <<composite>> {
           note as n_0_line_0_work_0_intake
               **region 1<U+003A> Intake**
           end note
           state "Wait" as s_0_line_0_work_0_intake_0_wait
           state "Full" as s_0_line_0_work_0_intake_0_full
           [*] --> s_0_line_0_work_0_intake_0_wait
           s_0_line_0_work_0_intake_0_wait --> s_0_line_0_work_0_intake_0_full : Fill
           s_0_line_0_work_0_intake_0_full --> [*]
           --
           note as n_0_line_0_work_0_pack
               **region 2<U+003A> Pack**
           end note
           state "Hold" as s_0_line_0_work_0_pack_0_hold
           state "Boxed" as s_0_line_0_work_0_pack_0_boxed
           [*] --> s_0_line_0_work_0_pack_0_hold
           s_0_line_0_work_0_pack_0_hold --> s_0_line_0_work_0_pack_0_boxed : active<U+0028><U+0022>Line<U+002E>Work<U+002E>Intake<U+002E>Full<U+0022><U+0029> <U+0026><U+0026> ready <U+003D><U+003D> 1
       }
       [*] --> s_0_line_0_idle
       s_0_line_0_idle --> s_0_line_0_work : Go
   }
   [*] --> s_0_line
   s_0_line --> [*]
   @enduml
   $ pyfcstm plantuml -i region_pipeline.fcstm -l full
   ...
               **region 1<U+003A> Intake**
               <U+003E><U+003E> during after <U+007B>
                   <U+0072>eady <U+003D> 1<U+003B>
               <U+007D>
           end note
   ...
       s_0_line_0_work : <U+003E><U+003E> during before <U+007B>\n    stage <U+003D> stage <U+002B> 1<U+003B>\n<U+007D>
   ...

读输出时注意：两条 ``**region N: ...**`` 注释带有书写顺序；``--`` 是唯一的分隔符；``active(...)`` 条件保留路径 ``Line.Work.Intake.Full``；拥有者的 ``>> during before`` 是 ``line__work`` 的一行描述（字面的 ``\n`` 是所有动作描述共用的 PlantUML 换行写法）；区域自己的切面只有在 ``-l full`` 下才出现在它的注释里。从图上不能推出区域怎样相互作用：分区之间的箭头是条件，不是通信。

``max_depth`` 把区域算作一层：``1`` 折叠 ``Work``，``2`` 显示两个区域注释但折叠它们的内容，``3`` 全部显示。

.. code-block:: console

   $ pyfcstm plantuml -i region_pipeline.fcstm -c max_depth=1
   ...
       state "Work" as s_0_line_0_work <<composite>> {
           state "<U+002E><U+002E><U+002E>" as c_0_line_0_work
       }
   ...
   $ pyfcstm plantuml -i region_pipeline.fcstm -c max_depth=2
   ...
       state "Work" as s_0_line_0_work <<composite>> {
           note as n_0_line_0_work_0_intake
               **region 1<U+003A> Intake**
           end note
           state "<U+002E><U+002E><U+002E>" as k_0_line_0_work_0_intake
           --
           note as n_0_line_0_work_0_pack
               **region 2<U+003A> Pack**
           end note
           state "<U+002E><U+002E><U+002E>" as k_0_line_0_work_0_pack
       }
   ...
   $ pyfcstm plantuml -i region_pipeline.fcstm -c max_depth=3
   ...
       state "Work" as s_0_line_0_work <<composite>> {
           note as n_0_line_0_work_0_intake
               **region 1<U+003A> Intake**
           end note
           state "Wait" as s_0_line_0_work_0_intake_0_wait
           state "Full" as s_0_line_0_work_0_intake_0_full
           [*] --> s_0_line_0_work_0_intake_0_wait
           s_0_line_0_work_0_intake_0_wait --> s_0_line_0_work_0_intake_0_full : Fill
           s_0_line_0_work_0_intake_0_full --> [*]
           --
           note as n_0_line_0_work_0_pack
               **region 2<U+003A> Pack**
           end note
           state "Hold" as s_0_line_0_work_0_pack_0_hold
           state "Boxed" as s_0_line_0_work_0_pack_0_boxed
           [*] --> s_0_line_0_work_0_pack_0_hold
           s_0_line_0_work_0_pack_0_hold --> s_0_line_0_work_0_pack_0_boxed : active<U+0028><U+0022>Line<U+002E>Work<U+002E>Intake<U+002E>Full<U+0022><U+0029> <U+0026><U+0026> ready <U+003D><U+003D> 1
       }
   ...

写在区域内的事件归该区域所有（下面第一条命令没有在拥有者上声明任何事件；``Merge`` 写在 ``Left`` 里）。图例显示经过区域的路径：

.. code-block:: console

   $ pyfcstm plantuml -i region_nested.fcstm -c event_visualization_mode=legend
   ...
   legend right
   **Event Scoping**
   ----
   <color:#000000><U+25A0></color> **Merge** (1 transitions)
     <size:10><color:gray>/Cell<U+002E>Left<U+002E>Merge</color></size>
   endlegend
   ...
   $ pyfcstm plantuml -i region_pipeline.fcstm -c event_visualization_mode=legend
   ...
   legend right
   **Event Scoping**
   ----
   <color:#000000><U+25A0></color> **Go** (1 transitions)
     <size:10><color:gray>/Go</color></size>
   <color:#000000><U+25A0></color> **Fill** (1 transitions)
     <size:10><color:gray>/Work<U+002E>Intake<U+002E>Fill</color></size>
   endlegend
   ...

单个区域与嵌套区域（内层拥有者 ``Pair`` 本身是 ``Left`` 的一个分区，并有自己的 ``--``）：

.. code-block:: console

   $ pyfcstm plantuml -i region_single.fcstm
   ...
   state "Solo" as s_0_solo <<composite>> {
       state "Only" as s_0_solo_0_only <<composite>> {
           note as n_0_solo_0_only_0_lane
               **region 1<U+003A> Lane**
           end note
           state "Run" as s_0_solo_0_only_0_lane_0_run
           [*] --> s_0_solo_0_only_0_lane_0_run
       }
       [*] --> s_0_solo_0_only
   }
   [*] --> s_0_solo
   s_0_solo --> [*]
   @enduml
   $ pyfcstm plantuml -i region_nested.fcstm
   ...
   state "Plant" as s_0_plant <<composite>> {
       state "Cell" as s_0_plant_0_cell <<composite>> {
           note as n_0_plant_0_cell_0_left
               **region 1<U+003A> Left**
           end note
           state "Idle" as s_0_plant_0_cell_0_left_0_idle
           state "Pair" as s_0_plant_0_cell_0_left_0_pair <<composite>> {
               note as n_0_plant_0_cell_0_left_0_pair_0_inner
                   **region 1<U+003A> Inner**
               end note
               state "A" as s_0_plant_0_cell_0_left_0_pair_0_inner_0_a
               [*] --> s_0_plant_0_cell_0_left_0_pair_0_inner_0_a
               --
               note as n_0_plant_0_cell_0_left_0_pair_0_outer
                   **region 2<U+003A> Outer**
               end note
               state "B" as s_0_plant_0_cell_0_left_0_pair_0_outer_0_b
               [*] --> s_0_plant_0_cell_0_left_0_pair_0_outer_0_b
           }
           [*] --> s_0_plant_0_cell_0_left_0_idle
           s_0_plant_0_cell_0_left_0_idle --> s_0_plant_0_cell_0_left_0_pair : Merge
           --
           note as n_0_plant_0_cell_0_right
               **region 2<U+003A> Right**
           end note
           state "Idle" as s_0_plant_0_cell_0_right_0_idle
           [*] --> s_0_plant_0_cell_0_right_0_idle
       }
       [*] --> s_0_plant_0_cell
   }
   [*] --> s_0_plant
   s_0_plant --> [*]
   @enduml

拥有者上的强制转换只画一次，隐藏变量不出现（对照变量图例与模型 ``controller.fcstm``：模型声明四个变量，没有 ``__forced_0``）：

.. code-block:: console

   $ pyfcstm plantuml -i controller.fcstm -l full
   ...
   legend top left
   |= Variable |= Type |= Initial Value |= Role |
   | fault | int | N<U+002F>A | input |
   | requested | int | N<U+002F>A | input |
   | permit | int | 0 | control |
   | motor | int | 0 | output |
   endlegend

   state "Controller" as s_0_controller <<composite>> {
       state "Idle" as s_0_controller_0_idle
       s_0_controller_0_idle : during <U+007B>\n    motor <U+003D> 0<U+003B>\n<U+007D>
       state "Running" as s_0_controller_0_running <<composite>> {
           note as n_0_controller_0_running_0_safety
               **region 1<U+003A> Safety**
           end note
           state "Watching" as s_0_controller_0_running_0_safety_0_watching
           s_0_controller_0_running_0_safety_0_watching : during <U+007B>\n    if <U+005B>fault <U+0021><U+003D> 0<U+005D> <U+007B>\n        permit <U+003D> 0<U+003B>\n    <U+007D> else <U+007B>\n        permit <U+003D> 1<U+003B>\n    <U+007D>\n<U+007D>
           [*] --> s_0_controller_0_running_0_safety_0_watching
           --
           note as n_0_controller_0_running_0_motion
               **region 2<U+003A> Motion**
           end note
           state "Off" as s_0_controller_0_running_0_motion_0_off
           s_0_controller_0_running_0_motion_0_off : during <U+007B>\n    motor <U+003D> 0<U+003B>\n<U+007D>
           state "On" as s_0_controller_0_running_0_motion_0_on
           s_0_controller_0_running_0_motion_0_on : during <U+007B>\n    motor <U+003D> 1<U+003B>\n<U+007D>
           [*] --> s_0_controller_0_running_0_motion_0_off
           s_0_controller_0_running_0_motion_0_off --> s_0_controller_0_running_0_motion_0_on : permit <U+0021><U+003D> 0 <U+0026><U+0026> requested <U+0021><U+003D> 0
           s_0_controller_0_running_0_motion_0_on --> s_0_controller_0_running_0_motion_0_off : permit <U+003D><U+003D> 0 <U+007C><U+007C> requested <U+003D><U+003D> 0
       }
       s_0_controller_0_running --> s_0_controller_0_idle : Stop
       [*] --> s_0_controller_0_idle
       s_0_controller_0_idle --> s_0_controller_0_running : Start
   }
   [*] --> s_0_controller
   s_0_controller --> [*]
   @enduml

.. list-table:: 区域在 PlantUML 里的反例与限制
   :header-rows: 1
   :widths: 30 70

   * - 情形
     - 结果
   * - 两个区域或状态的名字只差字母大小写（``Alpha`` 与 ``alpha``）
     - 两者都会画出。每个元素的别名是其种类与路径的单射编码，且只用小写字母（见下面的 ``n_0_p_0_alpha`` 与 ``n_0_p_0alpha``），所以两者不会共用别名。只差下划线的名字、含 ``[A-Za-z0-9_]`` 之外字符的名字也一样。
   * - 强制使用 PlantUML 内置的 Smetana 布局
     - Smetana 不支持并发分区，只会画第一个区域。``pyfcstm`` 从不输出布局指令，所以只有用户自己强制（例如手工加一行 ``!pragma layout``）才会遇到。请使用默认的 Graphviz 布局。这是 PlantUML 的限制，此处据其行为记录，pyfcstm 没有对它做测试。

.. code-block:: console

   $ pyfcstm plantuml -i region_case_alias.fcstm.txt
   ...
   state "P" as s_0_p <<composite>> {
       note as n_0_p_0_alpha
           **region 1<U+003A> Alpha**
       end note
       state "X" as s_0_p_0_alpha_0_x
       [*] --> s_0_p_0_alpha_0_x
       --
       note as n_0_p_0alpha
           **region 2<U+003A> alpha**
       end note
       state "X" as s_0_p_0alpha_0_x
       [*] --> s_0_p_0alpha_0_x
   }
   [*] --> s_0_p
   s_0_p --> [*]
   @enduml

上面的命令以状态 ``0`` 退出，两个区域各有自己的别名。显示文本写成由字母、数字、空格和 ``<U+XXXX>`` 码点转义组成的 ASCII，PlantUML 作图时会把它还原成原字符；所以 ``:`` 在文本里写作 ``<U+003A>``，在图里仍是 ``:``。这段文本是给 PlantUML 读的，不是给人读的。保证是：凡能加载的模型都导出为合法的 PlantUML；已用 PlantUML 1.2023.13、1.2024.7 和 1.2025.4 对仓库模型语料导出的文本逐个作图，并以画出的 SVG 而不是退出状态为准检查。

图形快照、JSON 与查看器
~~~~~~~~~~~~~~~~~~~~~~~

``StateMachine.diagram()`` 与 ``pyfcstm diagram -i X.fcstm``\ （不带 ``-o`` 时在标准输出写 JSON）把区域放进拥有者的 ``children`` 列表，排在拥有者的普通状态之后。区域节点具有状态节点的全部键，另加 ``"region": true`` 与 ``"ordinal"``\ （从 1 开始，即书写与执行顺序）。这两个键在不含区域的模型的任何节点上都不存在，所以这类模型的 JSON 不变。区域里的状态是它的 ``children``，转换是它的 ``transitions``，``>> during`` 切面是它的 ``actions``；它的 ``id`` 是经过区域的点路径（``Line.Work.Intake``）。条件标签保持 ``active("...")`` 的书写形式；隐藏标志的写入不出现在 ``actions`` 里。

.. testcode::

   from pyfcstm.model import load_state_machine_from_text

   with open('region_pipeline.fcstm', encoding='utf-8') as stream:
       model = load_state_machine_from_text(stream.read())
   data = model.diagram().to_dict()


   nodes = {}


   def walk(node, depth=0):
       nodes[node['id']] = node
       kind = 'region' if node.get('region') else 'state'
       ordinal = ' ordinal=%d' % node['ordinal'] if node.get('region') else ''
       print('%s%s %s id=%s%s' % ('  ' * depth, kind, node['name'], node['id'], ordinal))
       for child in node['children']:
           walk(child, depth + 1)


   walk(data['rootState'])
   print('work actions:', [a['label'] for a in nodes['Line.Work']['actions']])
   print('intake actions:', [a['label'] for a in nodes['Line.Work.Intake']['actions']])
   pack = nodes['Line.Work.Pack']
   print('pack guards:', [t['guardLabel'] for t in pack['transitions'] if t['guardLabel']])
   print(model.diagram().with_view_state(collapsed_state_ids=('Line.Work.Intake',)).view_state)

.. testoutput::

   state Line id=Line
     state Idle id=Line.Idle
     state Work id=Line.Work
       region Intake id=Line.Work.Intake ordinal=1
         state Wait id=Line.Work.Intake.Wait
         state Full id=Line.Work.Intake.Full
       region Pack id=Line.Work.Pack ordinal=2
         state Hold id=Line.Work.Pack.Hold
         state Boxed id=Line.Work.Pack.Boxed
   work actions: ['>> during before {1 op}']
   intake actions: ['>> during after {1 op}']
   pack guards: ['active("Line.Work.Intake.Full") && ready == 1']
   DiagramViewState(mode='compare', collapsed_state_ids=('Line.Work.Intake',), zoom=None, pan_x=None, pan_y=None)

读输出时注意：树中 ``Intake`` 与 ``Pack`` 与 ``Work`` 的状态同级，序号为 ``1`` 和 ``2``；``Work`` 的切面与 ``Intake`` 的切面分别记在各自节点的 ``actions`` 里；区域 id 是 ``collapsed_state_ids`` 的合法成员（``with_view_state`` 接受并原样返回）。只有区域节点带 ``region`` 与 ``ordinal``。

.. list-table:: 查看器怎样绘制区域（jsfcstm 的 ``layoutFcstmGraph`` 与 SVG 渲染器）
   :header-rows: 1
   :widths: 28 72

   * - 方面
     - 行为
   * - 外框
     - 区域没有自己的边框。同一拥有者的各区域平铺在拥有者外框内部、拥有者标题栏之下。
   * - 分隔线
     - 区域与前一个区域共享的边上画一条虚线分割线；第一个区域没有。自上而下的图里是竖线（区域并排），自左向右的图里是横线（区域上下叠放）。
   * - 尺寸
     - 同一拥有者的区域在自上而下的图里等高，在自左向右的图里等宽。
   * - 标题
     - 区域左上角的粗体 ``region N: 名字``；``N`` 是书写顺序。标题区域的宽度保证放得下折叠按钮。
   * - 顺序
     - 沿图的方向：自上而下的图里从左到右，自左向右的图里从上到下。顺序在布局之后恢复，因此不依赖布局引擎的默认排序；若引擎没有把某个拥有者的区域排在一行或一列上，就改用隐藏的顺序边重新布局，隐藏边不画出来。
   * - 折叠、详情、导出、来源跳转
     - 区域有自己的折叠箭头（``data-fcstm-kind="chevron"``，带区域 id）、覆盖整块区域的可点击范围和指向 ``region`` 块的源码范围属性；SVG、PNG、PDF 导出与查看器画法相同。
   * - 不画的内容
     - 当前配置高亮（哪个区域在哪里）；隐藏的标志变量；``active(...)`` 的标志写入。

四处入口的关系：

.. list-table:: 同一个模型，四个入口
   :header-rows: 1
   :widths: 24 38 38

   * - 入口
     - 区域的画法
     - 限制
   * - ``pyfcstm plantuml`` / ``visualize``
     - ``--`` 分区与 ``region N: 名字`` 注释；选项同上面各表（``detail_level``、``max_depth``、``event_visualization_mode``）。
     - 布局由 PlantUML 决定：Graphviz 可用，Smetana 不可用。别名永远不会冲突，与名字无关。
   * - ``StateMachine.diagram()`` / ``to_dict()`` / ``to_json()``
     - 区域节点上的 ``region`` 与 ``ordinal`` 键。
     - 只有数据，绘制由使用方负责；不需要可选运行时。
   * - ``pyfcstm diagram -o X.html``、``Diagram.to_html()``、``.svg`` / ``.png`` / ``.pdf``
     - 带虚线分割线的平铺区域。
     - 图片导出需要 ``pyfcstm[viz]`` 运行时与打包的资源；缺少资源的开发检出会抛出 ``DiagramAssetError``\ （运行 ``make build_assets``）。
   * - VS Code 预览
     - 同一个 jsfcstm 图构建器与 ``layoutFcstmGraph``，所以画法相同。
     - 预览已知的差距是历史的画法（\ `issue #590 <https://github.com/HansBug/pyfcstm/issues/590>`_\ ），与区域无关。本页没有实际运行预览；这一行依据源码（``editors/vscode/src/preview-webview/components/Stage.vue`` 引入 ``layoutFcstmGraph``）。

行为边界
--------

.. list-table:: 边界事实
   :header-rows: 1

   * - 边界
     - 精确行为
   * - ``renderer-auto-fallback``
     - ``auto`` 先试本地渲染；只有本地后端创建或检查失败时才回退远程。
   * - ``suffix-mismatch``
     - ``visualize -o diagram.svg -t png`` 会在渲染前失败，因为 ``.svg`` 和 ``png`` 不匹配。
   * - ``check-mode``
     - ``--check`` 不需要 ``-i``，也不解析任何 DSL 文件。
   * - ``headless-open``
     - 无图形界面环境下，普通 ``--open`` 打印跳过消息，并保持成功渲染仍然成功。
   * - ``strict-open``
     - ``--strict-open`` 会把查看器启动失败或无图形界面跳过变成命令失败。
   * - ``remote-privacy``
     - 远程渲染会把生成的 PlantUML 源码发送到配置服务。私有图表应使用本地渲染。
   * - ``cache-output``
     - 省略 ``-o`` 时写入 pyfcstm 可视化缓存，而不是当前目录。
   * - ``local-backend-failure``
     - 本地失败会说明本地渲染器，并在可用时包含底层 ``plantumlcli`` / Java / 路径错误类别。
   * - ``remote-network-failure``
     - 远程失败会说明远程渲染器，并在可用时包含底层网络或请求错误。
   * - ``backend-success-without-output``
     - 如果 ``plantumlcli`` 报告成功但没有创建文件，pyfcstm 会把它视为失败。
   * - ``source-only-plantuml``
     - ``plantuml`` 永远不渲染图片，也不检查渲染器可用性。
   * - ``rendered-image-visualize``
     - ``visualize`` 总是先生成 PlantUML 源码，再渲染请求的产物类型。

为已有的图形轮廓化文字
----------------------

``Diagram.to_svg()`` 面向"手上有模型"的场景；``pyfcstm expand-svg`` 面向相反的场景：
手上是一份 canonical SVG——在别处渲染、调色板与配色模式都已选定——需要把其中的文字转成路径。

.. code-block:: shell-session

    $ pyfcstm expand-svg -i canonical.svg -o self-contained.svg
    self-contained.svg
    $ pyfcstm expand-svg -i canonical.svg > self-contained.svg

交进去的是哪份文档，展开的就是哪份。改为从 ``.fcstm`` 源重新渲染会得到一份\ **默认调色板**\ 下
的合法文件，把产生该输入的呈现选择全部丢弃——那是一份颜色错误的导出，而所有结构性检查都会放行。
CJK 字体从输入自身的 ``font-family`` 读取，因此不需要地区参数。

.. list-table::
    :header-rows: 1
    :widths: 30 70

    * - 条件
      - 结果
    * - 缺少可选渲染运行时
      - 报出需要安装的 extra；不写出任何文件。
    * - 输入不是 SVG 文档
      - 用法错误，在渲染器启动之前给出。
    * - 结果超过 ``MAX_EXPORT_TEXT_BYTES``
      - :class:`~pyfcstm.diagram.engine.DiagramRenderLimitError`\ ，``limit_name`` 为
        ``svg``\ ，与 ``to_svg()`` 用的是同一上限。

这个命令是为编辑器预览加的。webview 里有图但没有字体、也没有栅格化器，而把这些打进扩展
需要为单个 CJK 地区增加 17.7 MB、全部地区增加 59.4 MB。因此它转而询问一个已安装的
``pyfcstm[viz]``\ ：把 ``fcstm.diagram.pyfcstmPath`` 设为具体的解释器，或者留空以依次尝试
``pyfcstm``\ 、``python3 -m pyfcstm``\ 、``python -m pyfcstm``\ 。若没有可用的安装，导出会
明确报告，而不是交出一份文字依赖读者机器字体的文档。

这些边界为什么存在
------------------

本页给出事实；:doc:`/explanations/visualization/index_zh` 解释查看器那部分边界背后的道理——
自包含文档、阻塞的窗口、目录级隐私边界，以及退出时的回收。
