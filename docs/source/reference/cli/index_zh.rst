.. _sec-reference-cli-zh:

命令行参考
==========

本页是公开 ``pyfcstm`` 命令的精确参考，记录选项名称、可接受取值、输出通道、副作用和失败边界。
如果你需要按任务操作，请看 :doc:`/how_to/cli_workflows/index_zh`；如果你需要 ``plantuml`` 和
``visualize`` 共用的图表选项，请看 :doc:`/reference/visualization_options/index_zh`。

本页中文术语约定：命令（command）、选项（option）、标准输出（stdout）、标准错误（stderr）、退出状态（exit status）、
文件副作用（file side effect）、失败分类（failure taxonomy）、批处理（batch）、策略（policy）、渲染器（renderer）、
后端（backend）、缓存（cache）、文件后缀（suffix）和无图形界面（headless）首次在这里对应英文；后文普通说明使用中文术语。命令、
选项、环境变量、错误关键字和输出摘录仍保持原文，以便复制和搜索。

下面的同步标记是给 ``tools/check_cli_reference_docs.py`` 使用的注释，用于让本页和 Click 命令树、
人工确认的边界事实保持一致。

.. cli-ref-command: name=generate
.. cli-ref-option: command=generate option=-i
.. cli-ref-option: command=generate option=--input-code
.. cli-ref-option: command=generate option=-t
.. cli-ref-option: command=generate option=--template-dir
.. cli-ref-option: command=generate option=--template choices=c,c_poll,cpp,cpp_poll,python
.. cli-ref-option: command=generate option=-o
.. cli-ref-option: command=generate option=--output-dir
.. cli-ref-option: command=generate option=--clear
.. cli-ref-option: command=generate option=--clear-directory
.. cli-ref-option: command=generate option=--help
.. cli-ref-command: name=inspect
.. cli-ref-option: command=inspect option=-i
.. cli-ref-option: command=inspect option=--input-code
.. cli-ref-option: command=inspect option=-o
.. cli-ref-option: command=inspect option=--output
.. cli-ref-option: command=inspect option=--format choices=human,json,llm-json,llm-md default=human
.. cli-ref-option: command=inspect option=--color choices=auto,always,never default=auto
.. cli-ref-option: command=inspect option=--enable-verify
.. cli-ref-option: command=inspect option=--max-complexity-tier choices=structural,smt_linear,smt_nonlinear_decidable,smt_undecidable_heuristic default=structural
.. cli-ref-option: command=inspect option=--max-call-count-scaling choices=none,one,linear_in_states,linear_in_transitions,linear_in_vars,linear_in_leaves,quadratic_in_outgoing_per_state,quadratic_in_states,vars_times_transitions default=linear_in_transitions
.. cli-ref-option: command=inspect option=--collect-errors
.. cli-ref-option: command=inspect option=--smt-timeout-ms
.. cli-ref-option: command=inspect option=--structure-max-transitions-per-state
.. cli-ref-option: command=inspect option=--structure-max-unreachable-leaf-rate
.. cli-ref-option: command=inspect option=--structure-max-unreachable-transition-rate
.. cli-ref-option: command=inspect option=--no-structure-thresholds
.. cli-ref-option: command=inspect option=--help
.. cli-ref-command: name=plantuml
.. cli-ref-option: command=plantuml option=-i
.. cli-ref-option: command=plantuml option=--input-code
.. cli-ref-option: command=plantuml option=-o
.. cli-ref-option: command=plantuml option=--output
.. cli-ref-option: command=plantuml option=-l choices=minimal,normal,full default=normal
.. cli-ref-option: command=plantuml option=--level choices=minimal,normal,full default=normal
.. cli-ref-option: command=plantuml option=-c
.. cli-ref-option: command=plantuml option=--config
.. cli-ref-option: command=plantuml option=--help
.. cli-ref-command: name=diagram
.. cli-ref-option: command=diagram option=-i
.. cli-ref-option: command=diagram option=-o
.. cli-ref-option: command=diagram option=--format choices=json,html,svg,png,pdf
.. cli-ref-option: command=diagram option=--scale
.. cli-ref-option: command=diagram option=--open
.. cli-ref-option: command=diagram option=--help
.. cli-ref-command: name=expand-svg
.. cli-ref-option: command=expand-svg option=-i
.. cli-ref-option: command=expand-svg option=-o
.. cli-ref-option: command=expand-svg option=--help
.. cli-ref-command: name=simulate
.. cli-ref-option: command=simulate option=-i
.. cli-ref-option: command=simulate option=--input-code
.. cli-ref-option: command=simulate option=-e
.. cli-ref-option: command=simulate option=--execute
.. cli-ref-option: command=simulate option=--no-color
.. cli-ref-option: command=simulate option=--diagnostics
.. cli-ref-option: command=simulate option=--diagnostics-format choices=text,jsonl default=text
.. cli-ref-option: command=simulate option=--param
.. cli-ref-option: command=simulate option=--help
.. cli-ref-command: name=visualize
.. cli-ref-option: command=visualize option=-i
.. cli-ref-option: command=visualize option=--input-code
.. cli-ref-option: command=visualize option=-o
.. cli-ref-option: command=visualize option=--output
.. cli-ref-option: command=visualize option=-l choices=minimal,normal,full default=normal
.. cli-ref-option: command=visualize option=--level choices=minimal,normal,full default=normal
.. cli-ref-option: command=visualize option=-c
.. cli-ref-option: command=visualize option=--config
.. cli-ref-option: command=visualize option=-t choices=png,svg,pdf default=png
.. cli-ref-option: command=visualize option=--type choices=png,svg,pdf default=png
.. cli-ref-option: command=visualize option=--renderer choices=local,remote,auto default=auto
.. cli-ref-option: command=visualize option=-j
.. cli-ref-option: command=visualize option=--java
.. cli-ref-option: command=visualize option=-p
.. cli-ref-option: command=visualize option=--plantuml
.. cli-ref-option: command=visualize option=--plantuml-jar
.. cli-ref-option: command=visualize option=-r
.. cli-ref-option: command=visualize option=--remote-host
.. cli-ref-option: command=visualize option=--check
.. cli-ref-option: command=visualize option=--open
.. cli-ref-option: command=visualize option=--no-open
.. cli-ref-option: command=visualize option=--strict-open
.. cli-ref-option: command=visualize option=--help
.. cli-ref-option: command=top-level option=--version
.. cli-ref-option: command=top-level option=--help
.. cli-ref-boundary: command=generate stdout stderr exit-status side-effects success-signal failure-taxonomy clear
.. cli-ref-boundary: command=inspect stdout stderr exit-status side-effects success-signal failure-taxonomy output-formats verify-policy
.. cli-ref-boundary: command=plantuml stdout stderr exit-status side-effects success-signal failure-taxonomy source-only
.. cli-ref-boundary: command=diagram stdout stderr exit-status side-effects success-signal failure-taxonomy output-formats browser
.. cli-ref-boundary: command=simulate stdout stderr exit-status side-effects success-signal failure-taxonomy interactive batch
.. cli-ref-boundary: command=visualize stdout stderr exit-status side-effects success-signal failure-taxonomy cache suffix open headless check-mode

顶层命令
--------

.. code-block:: text

   pyfcstm [OPTIONS] COMMAND [ARGS]...

.. list-table:: 顶层选项
   :header-rows: 1

   * - 选项
     - 含义
     - 说明
   * - ``-v, --version``
     - 显示 pyfcstm 版本信息。
     - 只读，打印版本后退出。
   * - ``-h, --help``
     - 显示帮助并退出。
     - 顶层命令和每个子命令都支持。

.. list-table:: 子命令
   :header-rows: 1

   * - 命令
     - 主要输入
     - 主要输出
     - 适用场景
   * - ``simulate``
     - FCSTM 领域特定语言（DSL）文件
     - 交互式控制台记录或批处理记录
     - 不生成目标代码，只执行模型语义。
   * - ``inspect``
     - FCSTM DSL 文件
     - 人类文本、JSON、面向大语言模型（LLM）的 JSON 或 Markdown
     - 查看解析器和模型事实、诊断，以及可选的结构或局部 SMT 验证诊断。
   * - ``bmc``
     - FCSTM DSL 文件加一份 FBMCQ 查询文件
     - 已按极性换算的人类性质结论或版本化 JSON
     - 获取有界可达、安全、响应、覆盖或调用证据，并强制重放 SAT 见证。
   * - ``generate``
     - FCSTM DSL 文件加内置模板或自定义模板
     - 输出目录里的渲染文件
     - 生成目标语言运行时代码。
   * - ``plantuml``
     - FCSTM DSL 文件
     - PlantUML 源码文本
     - 需要稳定、可审阅、可版本管理的图表源码。
   * - ``diagram``
     - FCSTM DSL 文件
     - 可移植 JSON、自包含 HTML 查看器，或 SVG、PNG、PDF 导出
     - 不使用 PlantUML 渲染器而使用共享浏览器图形。
   * - ``expand-svg``
     - 规范形式的图 SVG
     - 自包含的 SVG
     - 手里有一份标签是 ``<text>`` 的 SVG，想得到不依赖已安装字体的版本。
   * - ``visualize``
     - FCSTM DSL 文件或渲染器检查请求
     - ``png``、``svg`` 或 ``pdf`` 图表
     - 让 pyfcstm 直接调用 PlantUML 渲染器。

通用命令契约
------------

命令行接口有意区分“只产出源码/事实”的命令和“可能依赖外部工具”的命令：

* ``simulate``、``inspect``、``bmc``、``generate`` 和 ``plantuml`` 读取 DSL 并使用 Python 侧 pyfcstm 功能；它们不需要
  Java、PlantUML jar 或网络渲染器。
* ``diagram`` 读取 DSL 并使用打包的共享渲染资源。生成 JSON 和 HTML 不需要 MiniRacer、Node、PlantUML 或网络渲染器。
* ``visualize`` 先构造 PlantUML 源码，再调用 ``plantumlcli``；本地渲染可能需要 Java 和 PlantUML jar，远程渲染
  需要可访问的 PlantUML 服务。
* 退出状态遵循同一份约定，见下面的 :ref:`cli-error-contract`\ ：``0`` 表示成功，``1`` 表示命令已产出结果而结果是否定的，
  ``2`` 表示命令在产出结果之前就停下了，``70`` 表示内部错误。有界模型检查另外用 ``3``、``4``、``5`` 表示无定论、
  重放不匹配和可达的运行时错误。
* 面向用户的进度和成功消息写入标准输出；错误写入标准错误。
* 写文件命令只创建或替换请求的输出路径或目录。这里唯一会有意删除已有输出目录内容的选项是 ``generate --clear``。

.. _cli-error-contract:

错误报告与退出状态
------------------

用户自己造成、也能自己修正的失败，一律以文本报告，不会出现 Python 回溯。凡是读取模型、模板目录或查询、或者写出结果的命令，
都用同一种形态把这类失败写到标准错误，标准输出保持为空：

.. code-block:: console

   $ printf 'state Root {\n' > broken.fcstm
   $ pyfcstm plantuml -i broken.fcstm
   Error: Failed to parse input DSL file broken.fcstm
   [ERROR] syntax error
     Missing closing brace - check for unclosed state definitions or action blocks
     --> broken.fcstm:2:1
   $ echo $?
   2

第一行是 ``Error: <标题>``\ ，其中的文件名与命令行里写的一致。原因在源文件里有位置时，后面跟一个诊断块：``[ERROR] <诊断码>`` 行、
消息、``--> 路径:行:列`` 定位行和带标记的源码行。若有 ``Hint:`` 行，它排在最后，说明应当改什么。警告以同样的方式使用 ``Warning:``\ 。

.. list-table:: 每个命令的退出状态
   :header-rows: 1
   :widths: 10 45 45

   * - 状态
     - 含义
     - 典型原因
   * - ``0``
     - 命令产出了结果，并且结果是肯定的。
     - 渲染出的文件、没有错误的报告、成立的有界性质。
   * - ``1``
     - 命令产出了结果，但结果是否定的。
     - 被违反的有界性质、带有错误的 ``inspect --collect-errors`` 报告、失败的 ``simulate`` 批处理命令。
   * - ``2``
     - 命令在产出结果之前就停下了，所以什么都没有写出。Click 的用法错误也是这个状态。
     - 缺失、无法解码或无法解析的输入文件，无效的模型，损坏或不受支持的模板，\ ``bmc`` 的模型上限，无法写入的输出路径。
   * - ``3``、``4``、``5``
     - 仅 ``bmc``：无定论、证据与重放不匹配、可达的运行时错误。
     - 见 :doc:`/reference/bmc_results/index_zh`\ 。
   * - ``70``
     - 内部错误。第一行写明已安装的版本和问题追踪地址，随后是回溯。
     - pyfcstm 自身的缺陷，请报告。
   * - ``130``
     - 命令被 Ctrl-C 中断。
     - ``Warning: Interrupted.``

.. list-table:: 凡是读取模型的命令都会报告的失败
   :header-rows: 1
   :widths: 40 60

   * - 标题
     - 原因
   * - ``Input DSL file not found: <路径>``
     - 路径不存在。
   * - ``Failed to read input DSL file <路径>: <原因>``
     - 路径是目录，或者不可读。
   * - ``Failed to decode input DSL file <路径>: <原因>``
     - 没有任何受支持的文本编码能解码该文件的字节。
   * - ``Failed to parse input DSL file <路径>``
     - 语法错误；每个错误各有一个带位置的诊断块。
   * - ``Invalid state machine model in <路径>``
     - 文本能解析但描述了无效的模型，包括无法解析的 ``import``\ ；每个问题各有一个诊断块。

``generate`` 另外报告模板和输出的失败：

.. list-table:: ``generate`` 特有的失败
   :header-rows: 1
   :widths: 40 60

   * - 标题
     - 原因
   * - ``Invalid template directory <目录>: <原因>``
     - 目录或其 ``config.yaml`` 缺失、不是合法 YAML、没有通过渲染器的检查（未知键、格式错误的 ``features`` 列表、
       格式错误的样式表），或声明了无法解析的导入。
   * - ``Template directory <目录> cannot render this model``
     - 模型声明了区域，而模板没有在 ``features`` 下列出 ``region``；路径与命令行里写的一致。
   * - ``Failed to render template directory <目录>: <文件>:<行>: <原因>``
     - 目录中的某个模板有语法错误，或在渲染时失败。
   * - ``Failed to write generated output under <目录>: <原因>``
     - 输出目录无法创建或写入。

``plantuml``、``visualize`` 和 ``inspect`` 把无法写入的输出路径报告为
``Failed to write ... <路径>: <原因>``\ 。``bmc`` 和 ``diagram`` 以原子方式替换文件，并先检查目标位置，
所以目录不存在、该写文件的地方是目录、或文件属于其他用户，都报告为
``cannot write <路径>: <原因>``\ ，写的是你给出的路径，不会是隐藏临时文件的名字；
它们写出的文件，权限与你的 umask 下任何新文件一致。

参考级命令示例
--------------

各命令小节里的示例使用 ``machine.fcstm`` 作为紧凑占位符。下表把同一组命令契约绑定到一个具体仓库源文件，方便审查者复现成功和失败行为，而不需要临时编造输入。

.. list-table:: 具体命令契约
   :header-rows: 1

   * - 命令族
     - 合法示例
     - 预期成功证据
     - 常见非法示例
     - 预期失败边界
   * - ``simulate``
     - ``pyfcstm simulate -i docs/source/tutorials/quick_start/traffic_light.fcstm -e "current; cycle; current"``
     - 标准输出包含 ``Cycle: 1`` 和 ``Current State: TrafficLight.Red``；不写文件。
     - ``pyfcstm simulate -i docs/source/tutorials/quick_start/traffic_light.fcstm -e "cycle MissingEvent"``
     - 解析和模型导入之后，在模拟器命令或事件处理层失败，不涉及渲染。
   * - ``inspect``
     - ``pyfcstm inspect -i docs/source/tutorials/quick_start/traffic_light.fcstm --format json -o /tmp/traffic.inspect.json``
     - 输出文件包含 ``"root_state_path": "TrafficLight"`` 和 ``"diagnostics": []``。
     - ``pyfcstm inspect -i docs/source/tutorials/quick_start/traffic_light.fcstm --format xml``
     - Click 在写报告前拒绝封闭的 ``--format`` 取值。
   * - ``bmc``
     - ``pyfcstm bmc -i docs/source/how_to/bmc/bmc_tasks.fcstm -q docs/source/how_to/bmc/reach.fbmcq``
     - 第一行是 ``BMC reach <= 1: PROPERTY HOLDS WITHIN BOUND; WITNESS FOUND``，且重放通过。
     - ``pyfcstm bmc -i docs/source/how_to/bmc/bmc_tasks.fcstm -q /tmp/missing.fbmcq``
     - 查询文件在编译前读取失败，不输出半成品报告。
   * - ``generate``
     - ``pyfcstm generate -i docs/source/tutorials/quick_start/traffic_light.fcstm --template python -o /tmp/traffic-python --clear``
     - 输出目录被替换，并由打包 Python 模板填充。
     - ``pyfcstm generate -i docs/source/tutorials/quick_start/traffic_light.fcstm --template python -t ./templates/python -o /tmp/bad``
     - 命令验证拒绝同时使用内置模板和自定义模板来源。
   * - ``plantuml``
     - ``pyfcstm plantuml -i docs/source/tutorials/quick_start/traffic_light.fcstm -o /tmp/traffic.puml``
     - 指定文件以 ``@startuml`` 开头，并且是确定性文本。
     - ``pyfcstm plantuml -i /tmp/missing.fcstm -o /tmp/missing.puml``
     - 输入文件读取先失败；这里不涉及渲染器。
   * - ``visualize``
     - ``pyfcstm visualize --check --renderer auto``
     - 命令报告本地/远程后端可用性，且不读取 DSL 文件。
     - ``pyfcstm visualize --check --renderer local``
     - 没有本地 jar 配置的机器会在渲染器可用性层失败，不解析模型。
   * - ``visualize``
     - ``pyfcstm visualize -i docs/source/tutorials/quick_start/traffic_light.fcstm -t svg -o /tmp/traffic.svg --no-open``
     - 后端渲染成功后，指定图片文件存在。
     - ``pyfcstm visualize -i docs/source/tutorials/quick_start/traffic_light.fcstm -t jpg -o /tmp/traffic.jpg --no-open``
     - Click 在渲染前拒绝封闭的渲染类型取值。

这些示例不能替代下方完整选项表。它们展示的是契约形状：合法示例、可观察成功信号、非法示例，以及失败归属层。

``bmc``
-------

有界模型检查命令使用独立的完整协议参考，因为 SAT/UNSAT 必须通过性质极性换算，且每个
SAT 结果都必须经过见证与重放可信门禁。全部选项、颜色行为、输出流、性质结论、耗时、
退出状态、JSON 字段、诊断、见证/重放记录和打包事实见
:doc:`/reference/bmc_results/index_zh`；FBMCQ 语言见
:doc:`/reference/bmc_query/index_zh`。

``simulate``
------------

.. code-block:: text

   pyfcstm simulate -i <input-code> [-e "current; cycle; current"] [--no-color]

``simulate`` 构建模型并运行 Python 模拟器。不带 ``-e`` 时进入交互式控制台；带 ``-e`` 时执行分号分隔的命令脚本后退出。

.. list-table:: ``simulate`` 选项
   :header-rows: 1

   * - 选项
     - 必填
     - 取值
     - 含义
   * - ``-i``
     - 是
     - 路径
     - FCSTM DSL 入口文件。
   * - ``-e, --execute``
     - 否
     - 字符串
     - 批处理模拟器命令，例如 ``"current; cycle Start; current"``。
   * - ``--no-color``
     - 否
     - 标志
     - 禁用交互式或人类输出中的颜色。
   * - ``-h, --help``
     - 否
     - 标志
     - 显示命令帮助。

输出和失败事实：

* 交互模式向标准输出打印提示符和运行时信息，并等待用户命令。
* 批处理模式向标准输出打印命令结果，脚本结束后退出。
* 除非使用 shell 重定向，否则该命令没有文件副作用。
* 输入、解析和模型验证失败会在进入模拟器命令层前以非零退出状态结束。
* 批处理命令失败（例如未知命令或无法解析的事件）会打印消息、停止后续命令并非零退出。
* 典型失败包括输入不可读、解析错误、模型验证错误、未知模拟器命令、无效事件名、无效热启动状态或变量赋值。

典型例子：

.. code-block:: bash

   pyfcstm simulate -i machine.fcstm
   pyfcstm simulate -i machine.fcstm -e "current; cycle; current"
   pyfcstm simulate -i machine.fcstm -e "init System.Active counter=10; cycle 5"

诊断选项：``--diagnostics`` 默认关闭；``--diagnostics-format text|jsonl`` 默认 ``text``，JSONL 要求 ``--diagnostics`` 和 ``-e``；可重复的 ``--param NAME=VALUE`` 在构造时设置参数。``cycle --input NAME=VALUE`` 每拍提供完整输入，``decisions`` 和 ``why <id|label>`` 查询最近证据。精确类型、非法情况及完整示例见 :doc:`../simulation/diagnostics_zh`。JSONL 模式的标准输出只含报告，转录和查询写入标准错误，不含 ANSI 的报告可直接重定向。

``inspect``
-----------

.. code-block:: text

   pyfcstm inspect -i <input-code> [-o <output>] [--format human|json|llm-json|llm-md]

``inspect`` 报告解析器和模型导入器从 DSL 文件中知道的事实。它是诊断和事实导向工具：不执行模拟器轨迹，也不证明生成代码。

.. list-table:: ``inspect`` 选项
   :header-rows: 1

   * - 选项
     - 默认
     - 取值
     - 含义
   * - ``-i``
     - 必填
     - 路径
     - FCSTM DSL 入口文件。
   * - ``-o``
     - 标准输出
     - 路径
     - 输出文件。后缀不匹配可能产生警告，但不会自动改变格式。
   * - ``--format``
     - ``human``
     - ``human``、``json``、``llm-json``、``llm-md``
     - 输出格式。完整机器可读报告请使用 ``json``。
   * - ``--color``
     - ``auto``
     - ``auto``、``always``、``never``
     - 仅对 ``human`` 输出生效的 ANSI 颜色策略。
   * - ``--enable-verify``
     - 关闭
     - 标志
     - 加入 inspect 允许范围内的验证诊断。
   * - ``--max-complexity-tier``
     - ``structural``
     - ``structural``、``smt_linear``、``smt_nonlinear_decidable``、``smt_undecidable_heuristic``
     - inspect 接受的最高结构或局部 SMT 验证复杂度。
   * - ``--max-call-count-scaling``
     - ``linear_in_transitions``
     - ``none``、``one``、``linear_in_states``、``linear_in_transitions``、``linear_in_vars``、``linear_in_leaves``、``quadratic_in_outgoing_per_state``、``quadratic_in_states``、``vars_times_transitions``
     - inspect 接受的最高模型派生验证调用次数规模。
   * - ``--collect-errors``
     - 关闭
     - 标志
     - 报告全部模型错误，而不是在第一个处停止。模型无效时命令仍以非零状态退出。
   * - ``--smt-timeout-ms``
     - 未设置
     - ``>= 0`` 的整数
     - 可选 Z3 超时时间，单位毫秒。``0`` 表示不设置有限超时。
   * - ``--structure-max-transitions-per-state``
     - ``6.0``
     - 浮点数
     - 结构统计里每个非伪状态的书写转换数的建议上限。
   * - ``--structure-max-unreachable-leaf-rate``
     - ``0.1``
     - 浮点数
     - 不可达叶状态比例的建议上限。
   * - ``--structure-max-unreachable-transition-rate``
     - ``0.1``
     - 浮点数
     - 不可达书写转换比例的建议上限。
   * - ``--no-structure-thresholds``
     - 关闭
     - 标志
     - 关闭全部结构统计的建议阈值。
   * - ``-h, --help``
     - 不适用
     - 标志
     - 显示命令帮助。

输出和失败事实：

* ``human`` 面向终端和人类；``json`` 是完整结构化报告；``llm-json`` 和 ``llm-md`` 是稳定、紧凑、面向修复的视图。
* 机器格式永远不包含 ANSI 颜色。人类输出写入文件时也不带颜色，即使请求 ``--color always``。
* 成功写文件时只写请求的报告文件；省略 ``-o`` 时写标准输出。
* 验证策略选项会在读取输入文件之前校验，让被禁止的高成本模式快速失败，而不是偷偷执行昂贵检查。

典型例子：

.. code-block:: bash

   pyfcstm inspect -i machine.fcstm
   pyfcstm inspect -i machine.fcstm --format json -o machine.inspect.json
   pyfcstm inspect -i machine.fcstm --format llm-md -o machine.inspect.md
   pyfcstm inspect -i machine.fcstm --enable-verify --smt-timeout-ms 2000

``generate``
------------

.. code-block:: text

   pyfcstm generate -i <input-code> --template <name> -o <output-dir> [--clear]
   pyfcstm generate -i <input-code> -t <template-dir> -o <output-dir> [--clear]

``generate`` 从语义模型渲染目标产物。它接受打包内置模板名，或显式自定义模板目录。不要同时传 ``--template`` 和
``--template-dir``。

.. list-table:: ``generate`` 选项
   :header-rows: 1

   * - 选项
     - 必填
     - 取值
     - 含义
   * - ``-i, --input-code``
     - 是
     - 路径
     - FCSTM DSL 入口文件。
   * - ``--template``
     - 模板名或模板目录二选一
     - ``python``、``c``、``c_poll``、``cpp``、``cpp_poll``
     - 打包内置模板。
   * - ``-t, --template-dir``
     - 模板名或模板目录二选一
     - 路径
     - 调用方维护的自定义模板目录。
   * - ``-o, --output-dir``
     - 是
     - 路径
     - 渲染文件的目标目录。
   * - ``--clear, --clear-directory``
     - 否
     - 标志
     - 渲染前移除已有输出目录内容。
   * - ``-h, --help``
     - 否
     - 标志
     - 显示命令帮助。

输出和失败事实：

* 标准输出通常只包含 Click 或渲染器的进度/错误；生成产物写入 ``--output-dir``。
* 内置模板先从打包模板资产中抽取，再走和自定义模板相同的渲染器路径。
* ``--clear`` 会对输出目录造成破坏性清理。只应该用于可以安全替换的生成目录。
* 典型失败包括输入缺失、解析或模型错误、模板缺失或无效、Jinja 渲染错误、输出权限错误、模板参数互相冲突。

典型例子：

.. code-block:: bash

   pyfcstm generate -i machine.fcstm --template python -o generated/python --clear
   pyfcstm generate -i machine.fcstm --template c -o generated/c
   pyfcstm generate -i machine.fcstm -t ./my_template -o generated/custom --clear

``plantuml``
------------

.. code-block:: text

   pyfcstm plantuml -i <input-code> [-o <output>] [-l minimal|normal|full] [-c key=value]

``plantuml`` 只输出 PlantUML 源码文本。它不渲染图片、不调用 Java，也不访问远程 PlantUML 服务。

.. list-table:: ``plantuml`` 选项
   :header-rows: 1

   * - 选项
     - 默认
     - 取值
     - 含义
   * - ``-i, --input-code``
     - 必填
     - 路径
     - FCSTM DSL 入口文件。
   * - ``-o``
     - 标准输出
     - 路径
     - PlantUML 源码输出文件。
   * - ``-l, --level``
     - ``normal``
     - ``minimal``、``normal``、``full``
     - 与 ``visualize`` 共用的细节预设。
   * - ``-c, --config``
     - 无
     - ``key=value``；可重复
     - 细粒度 PlantUML 选项覆盖。
   * - ``-h, --help``
     - 不适用
     - 标志
     - 显示命令帮助。

输出和失败事实：

* 带 ``-o`` 时把 PlantUML 源码写入请求文件；不带 ``-o`` 时打印到标准输出。
* ``-c`` 接受 :doc:`/reference/visualization_options/index_zh` 中的类型化取值语法。
* 典型失败包括输入不可读、解析或模型错误、未知 PlantUML 选项键、取值解析错误，或无效 ``PlantUMLOptions`` 值。

典型例子：

.. code-block:: bash

   pyfcstm plantuml -i machine.fcstm -o machine.puml
   pyfcstm plantuml -i machine.fcstm -l full -o machine.full.puml
   pyfcstm plantuml -i machine.fcstm -c show_events=true -c max_depth=2

``diagram``
-----------

.. code-block:: text

   pyfcstm diagram -i <input-code> [-o <output>] [--format json|html|svg|png|pdf] [--scale <factor>] [--open]

``diagram`` 把 FCSTM 文件转换为可移植 JSON、自包含 HTML 查看器，或 SVG、PNG、PDF 导出。不带 ``-o`` 时，
JSON 写入标准输出，其余格式都需要 ``-o``；HTML 写到请求路径。使用 ``--open`` 且省略路径时，每次调用写入
一个全新的临时路径。``--open`` 会阻塞到窗口关闭，随后删除该临时文件，因此不会
堆积；想保留查看器请用 ``-o`` 指定路径。

命令无法产出的输出后缀属于用法错误：请使用 ``.json``、``.html``、``.htm``、``.svg``、``.png`` 或 ``.pdf``\ ，或用
``--format`` 显式指定。``--open`` 找不到浏览器时，用 ``-o`` 指定的路径会在报错前
被打印出来，文件保留供手动打开；不带 ``-o`` 时没有这样的文件——临时文件因为从未被
打开而被删除，报错信息会提示改用 ``-o PATH``\ 。

.. list-table:: ``diagram`` 选项
   :header-rows: 1

   * - 选项
     - 默认
     - 取值
     - 含义
   * - ``-i, --input-code``
     - 必填
     - 路径
     - FCSTM DSL 入口文件。
   * - ``-o, --output``
     - JSON 写标准输出
     - 路径
     - ``.json``、``.html``、``.svg``、``.png`` 或 ``.pdf`` 目标文件。
   * - ``--format``
     - 按后缀推断
     - ``json``、``html``、``svg``、``png``、``pdf``
     - 显式指定输出格式。给了 ``--format`` 时任何后缀都被接受。
   * - ``--scale``
     - PNG 为 ``1.0``
     - 正浮点数，至多 ``4``
     - PNG 输出的缩放。只对 PNG 输出有效，其他格式是用法错误（``--scale is only supported for PNG output``）。
   * - ``--open``
     - 关闭
     - 标志
     - 在 Chromium 系应用窗口中打开 HTML 文件。
   * - ``-h, --help``
     - 不适用
     - 标志
     - 显示命令帮助。

输出和失败事实：

* JSON 是确定性的，并且不包含绝对路径、源码范围或编辑器选择状态。
* HTML 内嵌查看器、渲染器、resvg WASM 和选定地区字体，不发起网络请求；
  浏览器内可以下载 SVG、PNG 和矢量 PDF。
* ``--open`` 需要 Chromium 系浏览器，会阻塞到窗口关闭，随后删除文档——除非该路径
  由 ``-o`` 指定。没有浏览器、或浏览器启动后未能显示窗口（例如机器上没有显示环境）时，
  命令报告类型化能力错误，HTML 只在由 ``-o`` 指定时保留；
  只生成文件时不要使用 ``--open``。
* 带 ``--open`` 且不带 ``-o`` 时，查看器以 0600 写在一个只有你能进入的目录里，因为它
  内嵌模型源码；而 ``--format html`` 不带 ``-o`` 会被直接拒绝，因为 HTML 不能写到标准
  输出。在 Windows 上该目录的私密性依赖 ``%TEMP%`` 按账户隔离（默认如此）：多用户共享的
  ``TEMP`` 无法检测，且用 python.org 的安装包时目录权限只从 3.12.4 起才被应用。不希望
  文档落在共享位置时，请用 ``-o`` 指定路径。
* SVG、PNG 和 PDF 由可选的渲染运行时产出。缺少运行时、缩放超出范围、导出超过大小上限都会作为错误报告并以非零状态退出。这些导出事实来自
  ``pyfcstm/entry/diagram.py``；本页的例子不运行它们，因为它们需要渲染资源。
* 无效格式、未知选项、输入不可读、解析/模型错误和打包资源缺失都会以对应错误类别非零退出。

``expand-svg``
------------------------------

.. code-block:: text

   pyfcstm expand-svg -i <canonical.svg> [-o <output>]

``expand-svg`` 把规范形式的图 SVG（标签是点名字体的 ``<text>`` 元素）转换成自包含的 SVG，字形与标记都变成路径。结果在没有安装字体的环境里渲染效果相同，
但不能再按文本编辑。``Diagram.to_svg()`` 已经返回展开后的形式；这个命令用于别处产生的 SVG，例如编辑器预览。

.. list-table:: ``expand-svg`` 选项
   :header-rows: 1

   * - 选项
     - 默认
     - 取值
     - 含义
   * - ``-i``
     - 必填
     - 路径
     - 要展开的规范形式图 SVG；必须是 UTF-8 且包含 ``<svg``。
   * - ``-o``
     - 标准输出
     - 路径
     - 目标路径。
   * - ``-h, --help``
     - 不适用
     - 标志
     - 显示命令帮助。

输出和失败事实：看起来不是 SVG 文档的输入属于用法错误；输入不可读或不是 UTF-8、渲染运行时不可用、结果超过大小上限，都会作为错误报告并以非零状态退出。
这些事实来自 ``pyfcstm/entry/diagram.py``；本页不运行该命令，因为它需要渲染资源。

``visualize``
-------------

.. code-block:: text

   pyfcstm visualize -i <input-code> [-o <output>] [-t png|svg|pdf] [--renderer auto|local|remote]
   pyfcstm visualize --check [--renderer auto|local|remote]

``visualize`` 先构造 PlantUML 源码，再请求 ``plantumlcli`` 渲染最终文件。它适合本地预览，或适合把渲染器也纳入流程的文档产物。

.. list-table:: ``visualize`` 选项
   :header-rows: 1

   * - 选项
     - 默认
     - 取值
     - 含义
   * - ``-i, --input-code``
     - 除 ``--check`` 外必填
     - 路径
     - FCSTM DSL 入口文件。
   * - ``-o, --output``
     - 缓存路径
     - 路径
     - 渲染输出文件。省略时写入 pyfcstm 的可视化缓存目录。
   * - ``-l, --level``
     - ``normal``
     - ``minimal``、``normal``、``full``
     - 与 ``plantuml`` 共用的细节预设。
   * - ``-c, --config``
     - 无
     - ``key=value``；可重复
     - 细粒度 PlantUML 选项覆盖。
   * - ``-t, --type``
     - ``png``
     - ``png``、``svg``、``pdf``
     - 渲染图表类型。
   * - ``--renderer``
     - ``auto``
     - ``local``、``remote``、``auto``
     - 后端选择。``auto`` 先试本地，再试远程。
   * - ``-j, --java``
     - ``PATH`` 中的 ``java``
     - 路径
     - 本地渲染使用的 Java 可执行文件。
   * - ``-p, --plantuml, --plantuml-jar``
     - ``PLANTUML_JAR`` 或未设置
     - 路径
     - 本地渲染使用的 PlantUML jar。
   * - ``-r, --remote-host``
     - ``PLANTUML_HOST`` 或公开 PlantUML 服务
     - URL
     - 远程 PlantUML 服务基础地址。
   * - ``--check``
     - 关闭
     - 标志
     - 只检查渲染器可用性，不读取 DSL 文件。
   * - ``--open / --no-open``
     - ``--open``
     - 标志对
     - 是否用系统默认查看器打开渲染文件。
   * - ``--strict-open``
     - 关闭
     - 标志
     - 把查看器启动失败视为命令错误。
   * - ``-h, --help``
     - 不适用
     - 标志
     - 显示命令帮助。

输出和失败事实：

* 成功渲染会打印实际使用的渲染器和输出路径。
* 省略 ``-o`` 时，输出写入平台缓存目录：Linux 上是 ``$XDG_CACHE_HOME/pyfcstm/visualize`` 或
  ``~/.cache/pyfcstm/visualize``，macOS 上是 ``~/Library/Caches/pyfcstm/visualize``，Windows 上是
  ``%LOCALAPPDATA%\\pyfcstm\\visualize``。
* 如果 ``-o`` 带后缀，后缀必须和 ``--type`` 一致；无后缀输出路径会自动补上所选后缀。
* ``--check`` 在请求后端可用时返回 ``0``。对于 ``--renderer auto``，本地或远程任一可用即可。
* 在 CI、``PYFCSTM_NO_GUI`` 为真，或 Linux 上缺少显示环境变量时，``--open`` 会自动跳过。带 ``--strict-open`` 时，
  这种跳过会变成命令失败。
* 远程渲染会把生成的 PlantUML 文本发送给配置的 PlantUML 服务。不能离开本机的图表应使用 ``--renderer local``。

典型例子：

.. code-block:: bash

   pyfcstm visualize --check --renderer auto
   pyfcstm visualize -i machine.fcstm -t svg -o machine.svg --no-open
   pyfcstm visualize -i machine.fcstm --renderer local -p ./plantuml.jar --no-open
   pyfcstm visualize -i machine.fcstm --renderer remote -r http://www.plantuml.com/plantuml --no-open

.. _cli-region-models-zh:

含区域的模型
------------------------------

每个子命令都接受含区域（region）的模型。唯一保留的拒绝是 ``generate`` 遇到没有声明支持区域的模板。下表按子命令列出：命令对这类模型做什么、区域怎样出现在输出里、退出状态。
所有示例用的模型都是 :doc:`/tutorials/regions/index_zh` 的联锁控制器：根状态是 ``Controller``，拥有者 ``Controller.Running`` 有区域 ``Safety`` 与 ``Motion``。

.. list-table:: 各子命令对区域的行为
   :header-rows: 1
   :widths: 14 30 36 20

   * - 命令
     - 对区域做什么
     - 区域怎样出现在输出里
     - 退出状态
   * - ``simulate``
     - 运行模型，冷启动或热启动；热启动接受配置文本（见 :ref:`sim-region-hot-start-zh`）。
     - 位置是配置文本，例如 ``Controller.Running{Safety: Watching, Motion: Off}``，出现在 ``current``、``cycle`` 之后、历史表格和导出文件里。
     - ``0``；命令失败（``init`` 位置有误、事件名被拒绝、缺少输入）时为 ``1``。
   * - ``inspect``
     - 报告区域以及与区域有关的检查；``--enable-verify`` 按分支判断复合状态。
     - 人类摘要里有 ``regions:`` 块；JSON 报告里有 ``regions`` 列表（``index`` 从 0 数起，``name``、``path``、``owner_path``、``substates``、``initial_targets``、``aspect_before``、``aspect_after``）。
       顺序诊断是 ``I_REGION_BACKWARD_READ``\ （提示）与 ``W_REGION_BLIND_OVERWRITE``\ （警告）。
     - ``0``，报告带警告时也是 ``0``；模型无效时为 ``1``。
   * - ``bmc``
     - 用感知区域的转移关系检查模型；``active()`` 接受位置模式，例如 ``active("Controller.Running{Motion: On}")``；每个 SAT 见证都会回放。
     - 人类轨迹每个区域步一行，并打印每一帧的位置；JSON 见证帧带 ``configuration``，步带 ``local_cases``\ （见 :doc:`/reference/bmc_results/index_zh`）。
     - :doc:`/reference/bmc_results/index_zh` 里的 BMC 状态：性质成立为 ``0``，否定结论为 ``1``。
   * - ``generate``
     - 用 ``python``、``c``、``c_poll``、``cpp``、``cpp_poll`` 渲染。模板目录必须在 ``config.yaml`` 的 ``features`` 下列出 ``region``。
     - 生成文件与其他模型相同。被拒绝的运行不写任何文件：输出目录不会被创建。
     - ``0``；遇到下面的拒绝为 ``2``。
   * - ``plantuml``
     - 输出 PlantUML 源码。
     - 区域是并发分区：以注释 ``**region N: Name**`` 开头（``N`` 按书写顺序从 1 数起），同一拥有者的分区之间用 ``--`` 隔开。
     - ``0``。
   * - ``diagram``
     - 输出可移植 JSON，或 HTML、SVG、PNG、PDF。
     - 每个区域是其拥有者的子节点，带 ``region: true`` 和按书写顺序从 1 数起的 ``ordinal``。
     - ``0``。
   * - ``visualize``
     - 构建与 ``plantuml`` 相同的 PlantUML 源码并交给渲染器，所以含区域的模型与其他模型一样被画出来。
     - ``plantuml`` 输出里的分区和 ``region N: Name`` 注释出现在渲染出的图里。本页不运行它：它需要 Java 与 PlantUML jar，或可访问的服务器。
     - ``0``；没有可用渲染器时非零。

``expand-svg`` 没有对应的行，因为它读取的是 SVG 文件而不是模型。

``generate`` 的拒绝：

* 自定义模板的 ``config.yaml`` 没有 ``features`` 列表，或列表里没有 ``region``，只要模型声明了区域就会在写任何文件之前被拒绝。错误写到标准错误，退出状态 ``2``，由四部分组成：
  指出模板目录（与命令行里写的一致）的标题，指向第一个区域的诊断块，写给模板作者的一段（只有模板真的会渲染区域时才列出 ``features: [region]``），以及写给模型作者的一段（列出支持区域的内置模板，并给出一条使用其中之一的命令）。区域个数写在这些段落之前。
* 同一个模板渲染不含区域的模型时与以前一样。内置模板从不被拒绝。
* 列出 ``region`` 是模板作者的承诺；命令行不检查模板是否正确渲染区域。见 :doc:`/reference/template_config/index_zh`。

含区域模型的验收命令序列
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

下面的命令依次在控制器上运行，运行位置是本页目录的一份副本，所以不会留下文件。只有一部分输出重要时，其余部分用 ``...`` 表示；BMC 的求解耗时从不收录。

这些命令读取下面的文件。控制器在 ``Running`` 里有两个区域；``Safety`` 先写，所以每个周期它先运行，``Motion`` 看到的是同一周期的许可：

.. literalinclude:: /_models/controller.fcstm
   :language: fcstm
   :caption: controller.fcstm

对调后的控制器是同一个模型，两个区域按相反顺序书写；高亮的行是 ``Motion``\ ，它现在排在 ``Safety`` 前面，因此看到的是上一周期的许可：

.. literalinclude:: /_models/controller_swapped.fcstm
   :language: fcstm
   :caption: controller_swapped.fcstm
   :emphasize-lines: 12-18

BMC 步骤用到的两个查询：

.. literalinclude:: motor_reach.fbmcq
   :language: text

.. literalinclude:: motor_needs_permit.fbmcq
   :language: text

模板目录 ``listed_template`` 在 ``features`` 下列出 ``region``\ ，并把状态数和区域数写进一个文件；第二段记录里用到的 ``plain_template`` 是同一个目录，只是没有 ``features`` 这一行：

.. literalinclude:: listed_template/config.yaml
   :language: yaml
   :caption: listed_template/config.yaml

.. literalinclude:: listed_template/summary.txt.j2
   :language: text
   :caption: listed_template/summary.txt.j2

第一段记录运行模拟器。故障周期会在同一周期里把电机关掉：


.. code-block:: console

   $ pyfcstm simulate -i controller.fcstm --no-color -e "\
   cycle --input fault=0 --input requested=1; \
   cycle /Start --input fault=0 --input requested=1; \
   cycle --input fault=0 --input requested=1; \
   cycle --input fault=1 --input requested=1"
   ...
   Cycle: 2
   Current State: Controller.Running{Safety: Watching, Motion: Off}
   ...
   Cycle: 3
   Current State: Controller.Running{Safety: Watching, Motion: On}
   ...
   Cycle: 4
   Current State: Controller.Running{Safety: Watching, Motion: Off}
   ...

下一段记录先检查控制器，再检查对调后的控制器：

.. code-block:: console

   $ pyfcstm inspect -i controller.fcstm --color never
   [WARN] FCSTM Inspect Report: controller.fcstm
   ...
     regions: 2
       Controller.Running.Safety: order 0 in Controller.Running; 1 states
       Controller.Running.Motion: order 1 in Controller.Running; 2 states
   ...
   $ pyfcstm inspect -i controller_swapped.fcstm --color never
   ...
   [INFO] I_REGION_BACKWARD_READ
     Region 'Controller.Running.Motion' reads variable 'permit', which is produced by the later region 'Controller.Running.Safety'; it sees the value from the previous cycle.
   ...

下一段记录对控制器提出两个 BMC 问题：

.. code-block:: console

   $ pyfcstm bmc -i controller.fcstm -q motor_reach.fbmcq
   BMC reach <= 4: PROPERTY HOLDS WITHIN BOUND; WITNESS FOUND
   ...
   Property verdict: SATISFIED WITHIN BOUND (WITNESS FOUND)
   ...
     Replay: verified (5 frames, 4 steps).
   ...
   $ pyfcstm bmc -i controller.fcstm -q motor_needs_permit.fbmcq
   BMC forbid <= 4: PROPERTY GUARANTEED WITHIN BOUND; NO COUNTEREXAMPLE
   ...
   Property verdict: SATISFIED WITHIN BOUND (NO COUNTEREXAMPLE)
   ...

下一段记录生成代码。``summary.txt`` 说明 ``states: 7`` 与 ``regions: 2`` 从哪里来：模板统计 ``model.walk_states()``\ ，它给出 ``controller.fcstm`` 里写出的六个状态，加上强制转换 ``!Running -> Idle`` 展开出的门状态；以及 ``model.walk_regions()``\ ，它给出 ``Safety`` 和 ``Motion``\ ：

.. code-block:: console

   $ pyfcstm generate -i controller.fcstm --template python -o out
   $ LC_ALL=C ls out
   README.md
   README_zh.md
   machine.py
   $ pyfcstm generate -i controller.fcstm -t listed_template -o listed_out
   $ cat listed_out/summary.txt
   states: 7
   regions: 2

序列的最后一段记录输出 PlantUML 文本：

.. code-block:: console

   $ pyfcstm plantuml -i controller.fcstm
   ...
       state "Running" as s_0_controller_0_running <<composite>> {
           note as n_0_controller_0_running_0_safety
               **region 1<U+003A> Safety**
           end note
           state "Watching" as s_0_controller_0_running_0_safety_0_watching
           [*] --> s_0_controller_0_running_0_safety_0_watching
           --
           note as n_0_controller_0_running_0_motion
               **region 2<U+003A> Motion**
           end note
   ...

图形数据里的 ``region`` 和 ``ordinal`` 用公开的 Python 接口从同一个模型读出，因为 ``pyfcstm diagram`` 把整份可移植 JSON 打印在一行里：

.. testcode::

   from pyfcstm.model import load_state_machine_from_file

   diagram = load_state_machine_from_file("controller.fcstm").diagram().to_dict()
   running = diagram["rootState"]["children"][1]
   for child in running["children"]:
       print(child["qualifiedName"], child["region"], child["ordinal"])

.. testoutput::

   Controller.Running.Safety True 1
   Controller.Running.Motion True 2

每一块说明了什么：

* ``simulate``：``/Start`` 之后位置里有两个区域；故障周期在同一个周期里关断电机（``Motion`` 回到 ``Off``）。
* ``inspect``：两个区域按书写顺序出现；调换顺序的模型报 ``I_REGION_BACKWARD_READ``\ 。
* ``bmc``：电机可以运行，并且从不在没有许可时运行；每个 SAT 结果都经过回放。
* ``generate``：打包的 Python 模板写出 ``machine.py`` 和两个 README 文件；列出 ``region`` 的模板目录渲染出区域个数和状态个数。
* ``plantuml`` 与 ``diagram``：同样的两个区域按书写顺序出现，两处输出都从 1 数起。

这个序列不运行生成出的 ``machine.py``，也不渲染 PlantUML 文本或 HTML 查看器；这些由模板测试和图形检查负责。

失败或报告否定结论的命令在第二份记录里：

.. code-block:: console

   $ pyfcstm generate -i controller.fcstm -t plain_template -o out_plain
   Error: Template directory plain_template cannot render this model
   [ERROR] E_UNSUPPORTED_FEATURE
     generate with template directory 'plain_template' does not support region models yet.
   ...
   $ echo $?
   2
   $ test -e out_plain || echo "out_plain was not created"
   out_plain was not created
   $ pyfcstm bmc -i controller_swapped.fcstm -q motor_needs_permit.fbmcq
   BMC forbid <= 4: PROPERTY DOES NOT HOLD WITHIN BOUND; COUNTEREXAMPLE FOUND
   ...
   Property verdict: NOT SATISFIED WITHIN BOUND (COUNTEREXAMPLE FOUND)
   ...
     Replay: verified (5 frames, 4 steps).
   ...
   $ echo $?
   1

第一条命令是拒绝：退出状态 ``2``，且没有输出目录。第二条命令用同一个性质检查调换了区域顺序的控制器：``Motion`` 先于 ``Safety`` 运行，看到的是上一个周期的许可，
所以电机可能在 ``permit == 0`` 时运行；否定结论以 ``1`` 退出，见证已被回放。

命令证据卡片
----------------------

下面的表故意写得比普通帮助更具体。选项表定义精确形式；这些证据卡片说明正常运行和失败运行分别会产生什么信号。

顶层命令证据
~~~~~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 成功形式
   :header-rows: 1

   * - 场景
     - 命令
     - 预期信号
     - 副作用或原因
   * - 确认控制台脚本
     - ``pyfcstm --help``
     - 帮助以 Usage 开头，并列出所有公开命令。
     - 无。
   * - 确认模块形式兜底入口
     - ``python -m pyfcstm --help``
     - 帮助以 Usage: python -m pyfcstm 开头。
     - 无。
   * - 记录版本信息
     - ``pyfcstm -v``
     - 输出包含 Pyfcstm、版本号和维护者联系方式。
     - 无。

.. list-table:: 失败和边界形式
   :header-rows: 1

   * - 情况
     - 示例
     - 预期信号
     - 首要修复
   * - 缺少控制台脚本
     - ``pyfcstm --help``
     - shell 在 pyfcstm 启动前报告命令不存在。
     - 用目标解释器运行 python -m pyfcstm --help。
   * - 未知子命令
     - ``pyfcstm render``
     - Click 报告没有这个命令。
     - 运行 pyfcstm --help，并选择公开命令。
   * - 选项放在错误命令层
     - ``pyfcstm --format json inspect -i machine.fcstm``
     - Click 报告未知顶层选项。
     - 把命令选项移动到子命令后面。

证据规则：
  把这些例子当成行为探针。如果实现输出变化，更新这里的短信号，并保持选项 marker checker 为绿。

``simulate`` 证据
~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 成功形式
   :header-rows: 1

   * - 场景
     - 命令
     - 预期信号
     - 副作用或原因
   * - 确定性批处理轨迹
     - ``pyfcstm simulate -i traffic_light.fcstm -e "current; cycle; current"``
     - 转录包含 Cycle: 0、随后包含 Cycle: 1 和活跃状态。
     - 没有文件副作用。
   * - 显式事件周期
     - ``pyfcstm simulate -i machine.fcstm -e "cycle Start; current"``
     - 转录记录带事件的周期和结果活跃路径。
     - 没有文件副作用。
   * - 热启动
     - ``pyfcstm simulate -i machine.fcstm -e "init System.Active counter=10; cycle; current"``
     - 运行从请求的活跃路径和变量值开始。
     - 没有文件副作用。

.. list-table:: 失败和边界形式
   :header-rows: 1

   * - 情况
     - 示例
     - 预期信号
     - 首要修复
   * - 缺少输入
     - ``pyfcstm simulate``
     - Click 报告 Missing option '-i' / '--input-code'。
     - 用 -i 传入 DSL 文件。
   * - 未知批处理命令
     - ``pyfcstm simulate -i machine.fcstm -e "rewind"``
     - 模拟器把未知命令写入转录，批处理停止并非零退出。
     - 查阅模拟命令参考。
   * - 非法热启动值
     - ``pyfcstm simulate -i machine.fcstm -e "init System.Active counter=oops"``
     - 热启动验证拒绝非法赋值。
     - 为每个必需变量提供带类型含义的值。

证据规则：
  把这些例子当成行为探针。如果实现输出变化，更新这里的短信号，并保持选项 marker checker 为绿。

``inspect`` 证据
~~~~~~~~~~~~~~~~~~~~

.. list-table:: 成功形式
   :header-rows: 1

   * - 场景
     - 命令
     - 预期信号
     - 副作用或原因
   * - 人类可读报告
     - ``pyfcstm inspect -i traffic_light.fcstm``
     - 输出以 ``[OK] FCSTM Inspect Report`` 和计数摘要开头。
     - 没有文件副作用。
   * - JSON 报告
     - ``pyfcstm inspect -i traffic_light.fcstm --format json -o traffic_light.inspect.json``
     - JSON 包含 metrics、diagnostics、states、transitions 和图结构小节。
     - 写出请求的 JSON 文件。
   * - LLM Markdown 报告
     - ``pyfcstm inspect -i machine.fcstm --format llm-md -o machine.inspect.md``
     - 文件包含面向修复的紧凑事实和诊断。
     - 写出请求的 Markdown 文件。
   * - 结构与局部 SMT 验证报告
     - ``pyfcstm inspect -i machine.fcstm --enable-verify --smt-timeout-ms 2000``
     - 报告包含 inspect 允许范围内的验证诊断。
     - 除非使用 -o，否则没有文件副作用。

.. list-table:: 失败和边界形式
   :header-rows: 1

   * - 情况
     - 示例
     - 预期信号
     - 首要修复
   * - 缺少输入
     - ``pyfcstm inspect``
     - Click 报告 Missing option '-i' / '--input-code'。
     - 显式传入 DSL 文件。
   * - 非法格式
     - ``pyfcstm inspect -i machine.fcstm --format xml``
     - Click 报告 xml 不是 human/json/llm-json/llm-md 之一。
     - 选择文档列出的格式。
   * - 后缀不匹配警告
     - ``pyfcstm inspect -i machine.fcstm --format json -o machine.txt``
     - 格式仍为 json；后缀警告只是提示信息。
     - 使用匹配后缀以避免歧义。

证据规则：
  把这些例子当成行为探针。如果实现输出变化，更新这里的短信号，并保持选项 marker checker 为绿。

``generate`` 证据
~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 成功形式
   :header-rows: 1

   * - 场景
     - 命令
     - 预期信号
     - 副作用或原因
   * - Python 内置模板
     - ``pyfcstm generate -i traffic_light.fcstm --template python -o generated/python --clear``
     - 目录包含 machine.py、README.md 和 README_zh.md。
     - 清空并重写目标目录。
   * - C 内置模板
     - ``pyfcstm generate -i machine.fcstm --template c -o generated/c``
     - 目录包含生成 README 说明的 C 产物。
     - 只写文件；不编译。
   * - 自定义模板
     - ``pyfcstm generate -i machine.fcstm -t ./templates/my_target -o generated/my_target``
     - 文件遵循 config.yaml 和 .j2 输出路径规则。
     - 写出自定义输出树。

.. list-table:: 失败和边界形式
   :header-rows: 1

   * - 情况
     - 示例
     - 预期信号
     - 首要修复
   * - 同时给出两种模板输入
     - ``pyfcstm generate -i machine.fcstm --template python -t ./templates/python -o out``
     - 命令拒绝冲突的模板参数。
     - 只使用一个模板来源。
   * - 未知内置模板
     - ``pyfcstm generate -i machine.fcstm --template ruby -o out``
     - 模板查找报告名称不可用。
     - 使用文档列出的内置名称。
   * - 危险清空
     - ``pyfcstm generate -i machine.fcstm --template python -o . --clear``
     - 即使命令接受，该请求也具有破坏性。
     - 使用专门的生成目录。
   * - 损坏的自定义模板
     - ``pyfcstm generate -i machine.fcstm -t ./broken_template -o out``
     - 渲染器报告配置、导入、Jinja 或文件系统错误。
     - 先调试自定义模板，再怀疑 DSL。

证据规则：
  把这些例子当成行为探针。如果实现输出变化，更新这里的短信号，并保持选项 marker checker 为绿。

``plantuml`` 证据
~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 成功形式
   :header-rows: 1

   * - 场景
     - 命令
     - 预期信号
     - 副作用或原因
   * - 写出源码文件
     - ``pyfcstm plantuml -i traffic_light.fcstm -o traffic_light.puml``
     - 文件以 @startuml 开头，并包含根状态块。
     - 写出请求的 .puml 文件。
   * - 打印源码
     - ``pyfcstm plantuml -i traffic_light.fcstm``
     - 标准输出以 @startuml 开头。
     - 除非重定向，否则没有文件副作用。
   * - 密集审查源码
     - ``pyfcstm plantuml -i machine.fcstm -l full -c max_action_lines=3 -o machine.full.puml``
     - 源码包含允许显示的生命周期/动作细节。
     - 只写源码。

.. list-table:: 失败和边界形式
   :header-rows: 1

   * - 情况
     - 示例
     - 预期信号
     - 首要修复
   * - 未知配置键
     - ``pyfcstm plantuml -i machine.fcstm -c typo_option=true``
     - PlantUMLOptions 构造过程拒绝该键。
     - 使用封闭选项列表。
   * - 非法类型值
     - ``pyfcstm plantuml -i machine.fcstm -c max_depth=abc``
     - 取值解析器报告出错的键。
     - 使用整数，或省略该选项。
   * - 误以为会输出图片
     - ``pyfcstm plantuml -i machine.fcstm -o machine.svg``
     - 命令向该路径写入源码文本，而不是 SVG 图片数据。
     - 需要渲染图片时使用 visualize -t svg。

证据规则：
  把这些例子当成行为探针。如果实现输出变化，更新这里的短信号，并保持选项 marker checker 为绿。

``visualize`` 证据
~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: 成功形式
   :header-rows: 1

   * - 场景
     - 命令
     - 预期信号
     - 副作用或原因
   * - 检查后端
     - ``pyfcstm visualize --check --renderer auto``
     - 报告本地和/或远程渲染器可用性。
     - 不解析 DSL，也不写图表。
   * - 在 CI 中渲染 SVG
     - ``pyfcstm visualize -i traffic_light.fcstm -t svg -o traffic_light.svg --no-open``
     - 成功时报告渲染器和输出路径。
     - 写出 SVG 文件。
   * - 强制本地渲染器
     - ``pyfcstm visualize -i machine.fcstm --renderer local -p ./plantuml.jar --no-open``
     - 使用 Java 和提供的 PlantUML jar。
     - 写出请求路径或缓存输出。
   * - 强制远程渲染器
     - ``pyfcstm visualize -i machine.fcstm --renderer remote -r http://www.plantuml.com/plantuml --no-open``
     - 把生成的 PlantUML 源码发送到配置的服务。
     - 写出渲染产物。

.. list-table:: 失败和边界形式
   :header-rows: 1

   * - 情况
     - 示例
     - 预期信号
     - 首要修复
   * - 后缀/类型冲突
     - ``pyfcstm visualize -i machine.fcstm -o diagram.svg -t png --no-open``
     - 在渲染前失败，因为 .svg 与 png 不匹配。
     - 对齐文件后缀和 --type。
   * - 缺少本地 jar
     - ``pyfcstm visualize --check --renderer local``
     - 本地检查会说明缺少 PlantUML jar，或 Java/路径失败。
     - 设置 PLANTUML_JAR，或传入 -p。
   * - 无图形界面打开
     - ``pyfcstm visualize -i machine.fcstm --open``
     - 普通打开在 CI/无图形界面中会跳过；strict-open 会让它变成致命错误。
     - 脚本中使用 --no-open。
   * - 远程不可达
     - ``pyfcstm visualize --check --renderer remote -r http://example.invalid/plantuml``
     - 远程检查报告后端/网络失败。
     - 修复网络/主机，或改用本地。

证据规则：
  把这些例子当成行为探针。如果实现输出变化，更新这里的短信号，并保持选项 marker checker 为绿。


中文说明
~~~~~~~~

上表中的命令、文件名、选项、错误关键字保持原文，是为了可复制和可搜索。普通说明应使用中文术语；如果后续继续扩写本页，应避免把命令、选项、输出、失败这类概念反复写成英文普通说明。



逐选项决策卡片
--------------

前面的命令例子展示整条命令的行为；下面的卡片进一步落到选项层级，方便审查者判断一条命令是否用对了开关。每行都包含合法写法、边界或反例，以及运行后应该检查的证据。

.. list-table:: 顶层选项决策
   :header-rows: 1

   * - 选项
     - 合法写法
     - 边界或反例
     - 应检查的证据
   * - ``-h, --help``
     - ``pyfcstm --help``；``python -m pyfcstm --help``；``pyfcstm generate --help``。
     - ``pyfcstm --help generate`` 不是本 CLI 使用的 Click 写法；子命令帮助应把 ``--help`` 放在子命令后面。
     - 帮助输出列出 ``generate``、``inspect``、``plantuml``、``visualize`` 和 ``simulate``。
   * - ``-v, --version``
     - ``pyfcstm -v``；``pyfcstm --version``；``python -m pyfcstm -v``。
     - ``pyfcstm generate -v`` 不是子命令选项。
     - 标准输出包含项目版本和维护者信息，然后在任何子命令运行前退出。

.. list-table:: ``simulate`` 选项决策
   :header-rows: 1

   * - 选项
     - 合法写法
     - 边界或反例
     - 应检查的证据
   * - ``-i, --input-code``
     - ``-i traffic_light.fcstm``；``--input-code machines/control.fcstm``；带空格路径需要 shell 引号。
     - 省略它会在模拟器启动前被 Click 拒绝。
     - 最初几行转录会显示执行的命令和周期状态；不会创建输出文件。
   * - ``-e, --execute``
     - ``-e "current"``；``-e "cycle; current"``；``-e "init Root.Leaf timer=2; cycle Start; current"``。
     - shell 引号错误会在 pyfcstm 收到脚本前就把分号脚本拆开。
     - 批处理模式执行完脚本后退出，并打印适合日志保存的确定性转录。
   * - ``--no-color``
     - 可用于交互模式或批处理模式。
     - 它不改变模拟语义或活动状态选择。
     - 终端转录中不应出现 ANSI 转义序列。

.. list-table:: ``inspect`` 选项决策
   :header-rows: 1

   * - 选项
     - 合法写法
     - 边界或反例
     - 应检查的证据
   * - ``-i, --input-code``
     - ``-i traffic_light.fcstm``；``--input-code imported/root.fcstm``；编辑器任务正在使用的路径。
     - 缺失或不可读路径会被报告为受控 CLI 错误。
     - 报告会先给出根状态，或者给出读文件/解析失败；在此之前不要信任输出文件。
   * - ``-o, --output``
     - ``-o report.json``；``-o reports/model.inspect.md``；不传 ``-o`` 表示标准输出。
     - 父目录不存在会导致写文件错误；后缀不匹配可能给出警告，但不会改变所选格式。
     - 目标文件只包含所选 inspect 文本，警告走标准错误。
   * - ``--format``
     - ``human`` 面向终端阅读；``json`` 面向完整机器数据；``llm-json`` 和 ``llm-md`` 面向修复提示词。
     - ``xml`` 或 ``yaml`` 这类值会被 Click 拒绝。
     - 机器格式不含 ANSI 颜色，并足够稳定，适合脚本解析。
   * - ``--color``
     - ``auto`` 用于终端；``always`` 强制 human 标准输出着色；``never`` 用于日志。
     - 对 ``json``、``llm-json``、``llm-md`` 以及任何 ``-o`` 文件都会忽略颜色。
     - 只应在人类可读标准输出模式中检查 ANSI 序列。
   * - ``--enable-verify``
     - 当确实需要结构性或 SMT 本地 verify 事实时使用。
     - 默认关闭；开启它也不会加载 :mod:`pyfcstm.bmc` 或解析 ``.fbmcq`` 查询。
     - 诊断部分可能包含 verify 派生条目，但 inspect 仍受策略边界限制。
   * - ``--max-complexity-tier``
     - ``structural``；``smt_linear``；调用者接受成本时可用 ``smt_nonlinear_decidable``。
     - Click 会在解析模型前拒绝文档选项之外的值。
     - CLI 帮助会列出精确的合法层级；成功报告只包含所选层级预算内的算法。
   * - ``--max-call-count-scaling``
     - ``none``；``one``；``linear_in_transitions``；其他受允许的有限 taxonomy 值。
     - Click 会在解析模型前拒绝文档选项之外的值。
     - CLI 帮助会列出精确的合法规模值；验证结果保持在所选调用次数预算内。
   * - ``--smt-timeout-ms``
     - ``--smt-timeout-ms 2000``；``--smt-timeout-ms 0``；省略则使用默认求解器行为。
     - 负数会被 Click 整数范围校验拒绝。
     - SMT 本地检查会收到该超时；仅结构性运行不会因此变成穷尽验证。

.. list-table:: ``generate`` 选项决策
   :header-rows: 1

   * - 选项
     - 合法写法
     - 边界或反例
     - 应检查的证据
   * - ``-i, --input-code``
     - ``-i traffic_light.fcstm``；``--input-code machines/root.fcstm``；模型加载器可解析导入的文件。
     - 解析或模型错误会在模板输出可信之前停止生成。
     - 只有命令成功退出后，输出目录才可视为当前生成结果。
   * - ``--template``
     - ``--template python``；``--template c``；``--template cpp_poll``。
     - 未知名称会被 Click 拒绝，因为候选来自打包模板元数据。
     - 内置模板会先解压到临时目录，再交给渲染器。
   * - ``-t, --template-dir``
     - ``-t ./my_template``；``--template-dir /abs/template``；测试控制下的临时模板。
     - 它与 ``--template`` 互斥。
     - 渲染会读取该目录的 ``config.yaml``、``.j2`` 文件、静态文件和忽略规则。
   * - ``-o, --output-dir``
     - ``-o generated/python``；``--output-dir build/fcstm``；新的临时目录。
     - 权限错误或父目录问题会表现为文件系统/模板错误。
     - 目录只在渲染成功完成后才包含可信的生成产物。
   * - ``--clear, --clear-directory``
     - 只用于专门的生成目录，例如 ``generated/python``。
     - 不要指向源码树、仓库根目录或手工维护目录。
     - 旧输出会在渲染前被移除；审查者应先确认目标路径再接受该命令。

.. list-table:: ``plantuml`` 选项决策
   :header-rows: 1

   * - 选项
     - 合法写法
     - 边界或反例
     - 应检查的证据
   * - ``-i, --input-code``
     - ``-i traffic_light.fcstm``；``--input-code machines/control.fcstm``；文档夹具路径。
     - 无效 DSL 会阻止 PlantUML 源导出。
     - 成功输出以 ``@startuml`` 开头，并以 ``@enduml`` 结尾。
   * - ``-o, --output``
     - ``-o traffic_light.puml``；``-o build/diagram.txt``；省略则打印源码。
     - 后缀不会被解释为渲染类型；``machine.svg`` 也会收到 PlantUML 文本。
     - 应按文本检查文件，而不是按图片检查。
   * - ``-l, --level``
     - ``minimal`` 用于紧凑结构；``normal`` 用于平衡审查；``full`` 用于生命周期/动作审查。
     - 拼错的预设会被 Click 拒绝。
     - 生成源码只改变可见 PlantUML 事实，不改变模型语义。
   * - ``-c, --config``
     - ``-c show_events=false``；``-c max_depth=2``；``-c state_name_format=extra_name,name``。
     - 未知键、畸形 ``key=value`` 或非法类型值会在源码被接受前失败。
     - 输出源码应体现目标选项，例如隐藏事件或折叠深度。

.. list-table:: ``bmc`` 选项决策
   :header-rows: 1

   * - 选项
     - 合法写法
     - 边界或反例
     - 应检查的证据
   * - ``--max-group-reentries``
     - ``--max-group-reentries 32``；不写则取默认值 ``16``。
     - 只对含区域的模型起作用：它限制一个状态在一个周期内可以重新进入自己所在分组的次数。模型需要的次数更多时，命令以 ``2`` 退出，并给出指向本选项的 ``Hint:``\ ；小于 ``1`` 的值是用法错误。调大它会让公式变大。
     - 拒绝信息 ``Failed to compile BMC query <文件>: state '...' re-enters its own group more than N times``\ ；不会产出报告。
   * - ``--cone-slicing``
     - 显式启用保守切片；默认关闭。
     - 危险运算及其依赖保留；含 abstract 动作的模型跳过切片。变量多不代表一定可切。
     - 开启后检查 ``result.cone_slicing``；见证仍包含全部变量，回退与跳过原因可见。
   * - ``--solver-profile``
     - ``default`` 保留通用求解器；``logic`` 识别算术片段；``tactic`` 使用固定化简组合。默认是 ``default``。
     - ``--solver-profile fast`` 是用法错误，退出 ``2``；不可行解释和证明始终使用默认求解器。
     - JSON 的 ``result.solver_profile``、``result.solver_logic`` 和 ``result.solver_statistics``；SAT 见证必须重放通过。
   * - ``--solver-context``
     - ``fresh`` 把线性算术公式放进全新的 Z3 上下文求解，见证只由模型、查询、选项和 Z3 版本决定；``shared`` 在构造公式的上下文里求解。默认是 ``fresh``。
     - ``--solver-context other`` 是用法错误，退出 ``2``。线性算术之外的查询（变量相乘、除以或模以变量、乘方、开方）在两种设置下都在共享上下文里求解，因为 Z3 对它们可能答 ``unknown``，答不答得出还取决于项的内部编号。这个选项从不改变判定，只改变返回的是哪一条有效见证。
     - JSON 的 ``result.solver_context`` 记录求解器实际运行的位置，请求 ``fresh`` 时它也可能是 ``shared``。人类可读报告不打印它。
   * - ``--explain-infeasibility``
     - ``none`` 只要强制判定；``formal`` 要分类与源组冲突核；``proof`` 要逐步核验过的证明。
     - 该深度从不改变判定，所以它无法把不确定的运行变成确定的。规则目录中没有规则能闭合冲突核时，``proof`` 会降级为 ``formal``；把缺失的 ``proof`` 键当成错误处理的调用方会误读这一点。
     - ``Explanation:`` 给出实际达成的深度；请求未被满足时会出现 ``Explanation depth: requested proof, achieved formal`` 一行。在 JSON 中，比较 ``result.feasibility.explanation`` 下的 ``requested_mode`` 与 ``achieved_mode``。
   * - ``--color``
     - 终端用 ``auto``；日志与 CI 用 ``never``；需要让颜色穿过管道时（例如分页）用 ``always``。
     - ``auto`` 在管道中不产生颜色，环境中的 ``NO_COLOR`` 即使在 TTY 上也会禁用颜色。无论该选项如何设置，JSON 与 ``--output`` 文件都不带 ANSI 装饰。
     - 管道中 ``--color never`` 不产生转义字节；``--color always`` 会保留；``NO_COLOR=1`` 配 ``--color auto`` 不产生。

.. list-table:: ``visualize`` 选项决策
   :header-rows: 1

   * - 选项
     - 合法写法
     - 边界或反例
     - 应检查的证据
   * - ``-i, --input-code``
     - 渲染时必需：``-i traffic_light.fcstm``；只有 ``--check`` 可以省略。
     - ``pyfcstm visualize --renderer auto`` 在没有 ``--check`` 和 ``-i`` 时是受控错误。
     - 渲染运行会先从同一路径生成 PlantUML 源。
   * - ``-o, --output``
     - ``-o traffic_light.svg -t svg``；``-o traffic_light -t png``；省略则使用缓存输出。
     - ``-o diagram.svg -t png`` 这种后缀/类型不一致会在渲染前被拒绝。
     - 无后缀路径会补上所选后缀；省略路径会使用平台缓存目录。
   * - ``-l, --level`` 和 ``-c, --config``
     - 与 ``plantuml`` 相同的源内容塑形选项。
     - 它们不控制渲染器、文件类型、缓存路径或打开查看器行为。
     - 对比生成图片或 PlantUML 源，确认目标事实确实可见。
   * - ``-t, --type``
     - ``png`` 用于截图；``svg`` 用于可缩放文档；``pdf`` 用于可打印产物。
     - ``jpg`` 或 ``xml`` 会被 Click 拒绝。
     - 后端会写出所选扩展名和格式的产物。
   * - ``--renderer``
     - ``auto`` 先尝试本地再尝试远程；``local`` 需要 Java/JAR；``remote`` 使用配置的 HTTP 服务。
     - 如果本地渲染失败，``auto`` 可能联系远程服务。
     - 成功消息会说明本次实际使用的渲染器。
   * - ``-j, --java``
     - ``-j /usr/bin/java``；省略则使用 ``PATH`` 里的 ``java``。
     - 它只影响本地渲染，不影响远程渲染。
     - 本地失败会在 Java 或路径不可用时说明对应问题。
   * - ``-p, --plantuml, --plantuml-jar``
     - ``-p ./plantuml.jar``；``--plantuml-jar /opt/plantuml.jar``；``PLANTUML_JAR=/opt/plantuml.jar``。
     - jar 缺失或无效会使本地渲染不可用。
     - ``visualize --check --renderer local`` 会报告 jar 路径是否可用。
   * - ``-r, --remote-host``
     - ``-r http://www.plantuml.com/plantuml``；``PLANTUML_HOST=https://internal.example/plantuml``。
     - 远程渲染会把生成的 PlantUML 源发给该服务。
     - 机密图应使用本地渲染，或在项目策略里记录被允许的主机。
   * - ``--check``
     - ``pyfcstm visualize --check``；``--check --renderer local``；``--check --renderer remote``。
     - 它不读取 ``-i``，也不证明任何具体 DSL 文件可以渲染。
     - 退出状态只报告后端可用性。
   * - ``--open / --no-open``
     - ``--no-open`` 用于脚本和 CI；默认 ``--open`` 用于桌面预览。
     - 无图形环境会跳过查看器启动，除非设置 ``--strict-open``。
     - 渲染成功与查看器启动成功是两件事。
   * - ``--strict-open``
     - 当桌面预览本身就是目标产物时，和 ``--open`` 配套使用。
     - 除非 CI 明确提供图形打开器，否则不要在 CI 中使用。
     - 它会把渲染后的非致命图形跳过转换成命令错误。

失败分类
--------

.. list-table:: 常见失败
   :header-rows: 1

   * - 区域
     - 示例原因
     - 典型信号
     - 优先修复
   * - 输入文件
     - 路径不存在或不可读。
     - 非零退出，并显示 Click 错误或 Python 读文件错误。
     - 检查路径和工作目录。
   * - DSL 语法
     - FCSTM 语法无效。
     - 带源码位置的语法解析诊断。
     - 运行 ``inspect`` 获取诊断报告并修复 DSL。
   * - 模型导入
     - 状态重名、转换无效、引用无法解析，或声明无效。
     - 模型验证诊断。
     - 渲染或生成前先修复 DSL 语义问题。
   * - 模拟器命令层
     - 模型加载后出现未知批处理命令或事件名。
     - 文本模式打印错误转录，批处理非零退出；JSONL 模式把错误写入标准错误。
     - 根据错误消息修正模拟器命令脚本；批处理退出状态现在会反映失败。
   * - 输出路径
     - 权限不足、后缀不匹配，或 ``--clear`` 指向不安全目录。
     - 写文件前或写文件时非零退出。
     - 使用可写路径，并让 ``visualize -o`` 后缀与 ``--type`` 一致。
   * - 模板渲染
     - 模板缺失、``config.yaml`` 错误，或 Jinja 渲染错误。
     - ``generate`` 非零退出。
     - 优先尝试内置 ``--template``；自定义模板单独调试。
   * - 验证策略
     - ``inspect`` 请求了被禁止的复杂度或展开预算。
     - 模型解析前出现策略错误。
     - 自动 inspect 检查保持在结构性/线性预算内。
   * - 渲染后端
     - 缺少 ``plantumlcli``、Java、PlantUML jar，或网络服务不可达。
     - ``visualize --check`` 或渲染失败。
     - 配置本地渲染，或使用允许的远程渲染器。
