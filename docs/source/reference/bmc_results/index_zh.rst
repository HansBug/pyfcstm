.. _sec-reference-bmc-results-zh:

BMC 命令行与结果协议参考
========================

本页冻结 ``pyfcstm bmc`` 的进程与数据契约，覆盖每次调用的一份 FCSTM 模型和一份 FBMCQ
查询、人类可读报告（human report）、结构化 JSON 封装（JSON envelope）、见证
解码（witness decode）、运行时重放（runtime replay）、退出状态、错误和可下载的参考
模式（schema）。这是有界结果协议：有界结论（verdict）成功不等于无界证明。

本页的事实源是 :mod:`pyfcstm.entry.bmc`、与本页 reST 源文件并列维护的
``bmc_cli.schema.json``、:mod:`pyfcstm.bmc.witness` 和入口行为测试。
JSON 类型和必需键以模式为准；执行顺序、标准输出/标准错误、
文件副作用和退出状态以入口模块为准。

模式的版本由随它发布的那个版本决定，模式自身不带版本字段。它的 ``$id``
指向 ``main`` 分支上的一个路径，而那个路径会随发布移动；模式与 JSON 产物
都不带版本号。请用与所运行的 ``pyfcstm`` 同批发布的那份模式做校验：
``additionalProperties: false`` 承诺的是\ **本版本**\ 不会发出未声明的字段，
而不是字段集跨版本不变。某个版本可能新增字段。有界模型检查的解释面把
``explanation`` 加进了两个「对未知字段关闭」的定义 —— ``feasibility`` 与
``notCheckedFeasibility`` —— 并在两处都设为必需，所以较早的模式副本在这两处
都会拒绝本版本的产物。它新增的其余定义在那份副本里根本不存在，没有消费者
在对它们校验。

可用下面的本页目录直接定位选项、输出事务、结论矩阵、人类可读报告、JSON 封装、
见证、重放、错误或消费规则。``.fbmcq`` 语法和上下文合法性请查
:doc:`../bmc_query/index_zh`，不要从结果页反推语法规则。

.. contents:: 本页目录
   :local:
   :depth: 2

下面的注释是命令行参考检查器的同步标记。中英文页面有意使用
逐字相同的标记行。

.. cli-ref-command: name=bmc
.. cli-ref-option: command=bmc option=-i
.. cli-ref-option: command=bmc option=--input-code
.. cli-ref-option: command=bmc option=-q
.. cli-ref-option: command=bmc option=--query-file
.. cli-ref-option: command=bmc option=-o
.. cli-ref-option: command=bmc option=--output
.. cli-ref-option: command=bmc option=--json
.. cli-ref-option: command=bmc option=--timeout-ms
.. cli-ref-option: command=bmc option=--max-bound
.. cli-ref-option: command=bmc option=--max-group-reentries
.. cli-ref-option: command=bmc option=--cone-slicing
.. cli-ref-option: command=bmc option=--runtime-safety
.. cli-ref-option: command=bmc option=--no-runtime-safety

.. cli-ref-option: command=bmc option=--solver-profile choices=default,logic,tactic default=default
.. cli-ref-option: command=bmc option=--explain-infeasibility choices=none,formal,proof default=none
.. cli-ref-option: command=bmc option=--color choices=auto,always,never default=auto
.. cli-ref-option: command=bmc option=--help
.. cli-ref-boundary: command=bmc stdout stderr exit-status side-effects success-signal failure-taxonomy human json atomic-output witness replay dual-check response-cause packaging property-verdict color timing llm-consumption

调用形式与冻结选项面
--------------------

安装后的两种入口行为相同：

.. code-block:: text

   pyfcstm bmc -i machine.fcstm -q property.fbmcq [OPTIONS]
   python -m pyfcstm bmc -i machine.fcstm -q property.fbmcq [OPTIONS]

.. list-table:: 选项
   :header-rows: 1
   :widths: 22 18 20 40

   * - 选项
     - 取值
     - 必需/默认值
     - 精确行为
   * - ``-i, --input-code``
     - 路径文本
     - 必需
     - 使用支持导入的模型加载器加载一份 FCSTM 模型；不接受标准输入。
   * - ``-q, --query-file``
     - 路径文本
     - 必需
     - 读取并自动解码一份 FBMCQ 查询文件。CLI 不接受行内查询文本、标准输入或
       多查询文件。
   * - ``-o, --output``
     - 路径文本
     - 未设置；标准输出
     - 不写标准输出，改为把完整人类可读/JSON 报告写入 UTF-8 文件。原子替换已有文件，
       不创建缺失的父目录。
   * - ``--json``
     - 标志
     - 假；人类可读
     - 选择结构化 JSON 封装；有意不提供重叠的 ``--format``。
   * - ``--timeout-ms``
     - 整数，``>= 1``
     - 未设置；Z3 无超时
     - 为一次公共求解建立一个总预算，由所有分阶段 Z3 ``check()`` 共享；不限制加载、解析、
       展开、公式构造、见证解码或重放。
   * - ``--max-bound``
     - 整数，``>= 1``
     - 未设置；无 CLI 上限
     - 构造 ``BmcOptions(max_bound=N)``。查询边界大于 ``N`` 时，在关系
       构造前作为受控编译错误拒绝；不会改写或截断查询边界。
   * - ``--max-group-reentries``
     - 整数，``>= 1``
     - 未设置；引擎默认值 ``16``
     - 构造 ``BmcOptions(max_group_reentries=N)``。只影响含区域的模型：它限制一个状态在一个周期内
       可以重新进入自己所在分组的次数。模型需要的次数更多时，在构造关系的过程中作为受控编译错误
       拒绝，退出状态 ``2``\ ，并带一行指向本选项的 ``Hint:``\ 。
   * - ``--cone-slicing``
     - 布尔开关
     - 关闭
     - 删除与当前查询无关且可证明计算安全的整数赋值；保留控制流、初值及危险运算的依赖。
   * - ``--runtime-safety / --no-runtime-safety``
     - 布尔开关
     - 开启
     - 在求解性质之前，先检查边界内是否可达运行时错误：除零或取模为零、数学定义域错误、
       复数幂，或 ``int`` 写回被拒绝。可达时报告 ``runtime_error``，不评估性质。该检查
       始终在未做锥切片的模型上运行。``--no-runtime-safety`` 跳过检查，只在不触发错误
       的执行上评估性质。
   * - ``--solver-profile``
     - ``default``、``logic`` 或 ``tactic``
     - ``default``
     - 选择主求解器及其分阶段检查的构造方式；不可行解释、冲突核和证明检查始终
       使用默认求解器。语法区分大小写；未知值退出 ``2``。
   * - ``--explain-infeasibility``
     - ``none``、``formal`` 或 ``proof``
     - ``none``
     - 按给定深度请求可选的场景不可行解释。``none``\ 不增加任何求解工作，
       ``explanation`` 保持为空且 ``refinement_status`` 为 ``not_requested``；
       ``formal`` 发布分类与可靠源组冲突核（sound source core）；``proof``\ 额外
       构造逐步证明，在每一步都被核验过时发布它，在规则目录中没有规则能闭合该
       冲突核时降级为 ``formal``。实际达成的深度总会被报告，因此调用方能区分
       两者。该深度不改变强制判定。
   * - ``--color``
     - ``auto``、``always`` 或 ``never``
     - ``auto``
     - 只控制人类可读输出。``auto`` 要求终端输出、遵守 ``NO_COLOR``，并在
       ``TERM=dumb`` 时关闭颜色；``always`` 可以显式强制管道颜色。JSON 和
       ``--output`` 文件始终不含 ANSI 转义序列。
   * - ``-h, --help``
     - 标志
     - 可选
     - 打印 Click 帮助并以 ``0`` 退出，不加载任一输入。

两个数值选项的零值和负值都是 Click 用法错误（usage error）。缺少必需选项和未知选项
同样是用法错误，均退出 ``2``。路径按用户提供的字符串传递，JSON 也原样记录；CLI 不会
把它们规范化为绝对路径。

求解器配置与回退
----------------

``default`` 使用通用 ``z3.Solver()``，保持原有检查顺序和人类可读默认输出。
``logic`` 按 ``is-qflia``、``is-qflra``、``is-qflira``、``is-qfnia``、
``is-qfnra``、``is-nira`` 的顺序，用 Z3 探针识别完整查询涉及的算术片段，
包括初始化、环境约束和 response 后缀。命中后使用 ``SolverFor``，没有命中则
回退通用求解器；例如整数表达式 ``x / 3`` 可能没有探针命中。

``tactic`` 使用 ``simplify``、``propagate-values``、``solve-eqs``、``smt``
组合。它可改变搜索顺序和选出的见证，但见证仍须通过运行时重放。该组合不提供本项目
解释路径要求的假设冲突核，因此所有解释与证明检查均保留通用求解器。

Python 使用 ``solve_bmc_property(formula, solver_profile="logic")``；文件入口
``build_bmc_output`` 也接受同名参数。非法值在求解 API 中抛出 ``BmcBuildError``，
在文件入口中抛出 ``ClickErrorException``。配置不改变性质语义；不同求解策略仍可能
产生不同的耗时或不确定结果。遇到 ``unknown`` 或 ``timeout`` 时检查原因，并用
``default`` 对照重跑，不能把不确定结果当成安全证明。

新增三个结果字段属于本发行版的 JSON 契约；既有结论、见证和重放字段语义不变。
比较结果时应单独处理耗时与统计，不能要求它们逐字节相同。

实测对比
~~~~~~~~

仓库的 `求解器对比记录
<https://github.com/HansBug/pyfcstm/blob/dev/bmc-solver-profile/benchmarks/bmc/solving/outputs/runs/cd24a68e137b/report.md>`_
在 Linux x86_64、CPython 3.10.1、Z3 4.15.4 上运行，覆盖 51 条查询、四个对照臂，
每组用新进程重复五次，共 1,020 个样本。所有对照臂结论一致，260 个 SAT 样本均通过
重放，没有 ``unknown`` 或 ``timeout``。不同策略仍可能选择不同的合法见证。

.. list-table:: 相对默认配置的求解耗时
   :header-rows: 1

   * - 配置
     - 各查询 p50 的中位数
     - 中位改善
     - 最差单例退化
   * - ``default``
     - 12.036 ms
     - 对照
     - 对照
   * - ``logic``
     - 11.730 ms
     - 2.54%
     - 46.88%
   * - ``tactic``
     - 11.105 ms
     - 7.74%
     - 409.44%

两个可选配置均未同时满足事前登记的采纳条件：中位改善至少 15%，且每条查询的退化
不超过 10%。因此均保留为显式选项，默认配置不变；选用前应测量自己的模型。
``logic`` 的最差单例为 ``pump_supervisor_hooks/forbid``，从 4.245 ms 增至
6.235 ms；``tactic`` 的最差单例为 ``ratio_estimator/reach``，从 5.711 ms
增至 29.092 ms。当前默认配置的中位耗时比旧基线的 11.950 ms 高 0.72%。
这些数字只代表本次环境，不是性能保证；测量包含求解器准备和分阶段检查。

执行与输出事务
--------------

一次调用按固定顺序执行：

#. 使用支持导入的加载器加载 FCSTM 模型。
#. 读取并解码 FBMCQ 文件。
#. 编译恰好一条查询；如有 ``--max-bound``，在此应用。
#. 求解主性质目标。
#. 如果主结果为 UNSAT，检查 ``S_assume``，必要时继续检查 ``S_init`` 和
   ``K_N``；只有确认允许场景可行后，才解释主目标的 UNSAT。
#. 如果场景可行且性质暴露非假的边界不完整公式，在同一个总截止时间内
   执行该诊断检查。
#. 如果选出了 SAT 模型，使用结果绑定的解码器生成带角色信息的轨迹，并以
   ``abstract_handlers=None`` 交给 ``SimulationRuntime`` 重放。直接接收原始模型的
   ``decode_bmc_witness`` API 不包含结果绑定的 ``model_role`` 和 ``verdict`` 字段。
#. 计算最终退出码，一次性构造完整报告，再写标准输出或原子替换 ``--output``。
#. 以 JSON ``exit_code`` 记录的同一数值退出。

求解、强制 SAT 解码和强制 SAT 重放完成前不会输出报告。CLI 没有
``--no-replay`` 或 ``--no-incomplete-check`` 绕过选项。重放会记录抽象动作
调用，但 CLI 不注入可修改重放状态或变量的用户处理器。

.. list-table:: 输出路由与文件副作用
   :header-rows: 1
   :widths: 18 18 18 23 23

   * - 分支
     - 标准输出
     - 标准错误
     - ``--output``
     - 已有目标文件
   * - 有报告的结论，未指定 ``-o``
     - 完整报告
     - 空
     - 未使用
     - 不变
   * - 有报告的结论，指定 ``-o``
     - 空
     - 空
     - 完整报告
     - 原子替换；exit ``1``、``3``、``4`` 也会替换
   * - 受控输入/编译错误
     - 空
     - 简洁 Click 错误
     - 不创建、不修改
     - 保留
   * - Click 用法错误
     - 空
     - 用法和错误文本
     - 不创建、不修改
     - 保留
   * - 内部求解/解码/重放失败
     - 空
     - 内部错误横幅和回溯
     - 不产生半成品报告
     - 保留
   * - 输出写入失败
     - 空
     - 简洁 Click 错误
     - 不产生声称成功的载荷
     - 替换未完成时保留原目标

原子输出的含义是：检查目标位置，在目标目录创建临时文件，以 UTF-8 和 ``\n`` 换行编码，
写入、刷新、``fsync``、关闭，再调用 ``os.replace``。不会创建父目录。新文件的权限与
调用者 umask 下任何新文件一致，已有文件保持原来的权限。写入或替换失败时会删除临时
文件；若删除也失败，报告的仍是写入错误，删除失败以警告记入日志。原子替换是同文件
系统上的单文件操作，不是多文件事务，也不承诺目录元数据已经持久化。

退出状态与结论矩阵
-----------------------

退出优先级依次是重放不匹配 ``4``、可达运行时错误 ``5``、无定论 ``3``，然后才是
有界性质结论的 ``0`` 或 ``1``。决定性负结果不是进程/协议错误：它仍输出完整报告。

.. list-table:: 进程退出状态
   :header-rows: 1
   :widths: 10 30 30 30

   * - 退出状态
     - 含义
     - 报告行为
     - 修复/消费动作
   * - ``0``
     - 有界性质满足，且任何强制 SAT 重放均匹配。
     - 完整人类可读/JSON 报告。
     - 消费 ``result.outcome``；不要把结论推广到边界之外。
   * - ``1``
     - 决定性有界负结论。
     - 完整报告。
     - 消费 ``result.outcome``；不要把结论推广到边界之外。
   * - ``2``
     - 没有产出结果：Click 用法错误，或受控的输入、编译、读取、写入错误，包括模型触到的构造上限。
     - 标准错误上的错误；无报告。
     - 修复选项、文件或查询，或按 ``Hint:`` 行调高上限。
   * - ``3``
     - 求解器 ``unknown``/``timeout``、可行性检查无定论、场景不可行、
       ``response`` 边界 ``incomplete``，或运行时安全检查返回 ``unknown``/``timeout``。
     - 完整报告；场景不可行和可行性无定论分支的 ``witness``/``replay`` 为
       ``null``；SAT suffix 可以同时存在两者。
     - 先看 ``result.outcome``，再决定增加超时还是边界。
   * - ``4``
     - SAT 成功解码，且重放返回结构化结果，但 ``replay.ok == false``。
     - 完整结果、见证、重放和不匹配项。
     - 视形式化/运行时对齐为不可信，检查不匹配项。
   * - ``5``
     - 边界内可达运行时错误；性质未评估。错误前缀已解码，重放复现了该错误。
     - 完整结果、错误前缀见证和重放。
     - 修复出错的运算或约束其输入后重新运行。

.. list-table:: 有报告分支的完整矩阵
   :header-rows: 1
   :widths: 17 14 18 22 12 17

   * - 性质/目标分支
     - 主状态
     - ``result.outcome``
     - ``witness`` / ``replay``
     - 退出状态
     - 解释
   * - 见证极性：``reach``、``exists_always``、``cover``；目标 SAT
     - ``sat``
     - ``witness_found``
     - 对象 / 对象，重放通过
     - ``0``
     - 找到所需的有界见证。
   * - 见证极性；目标 UNSAT
     - ``unsat``
     - ``no_witness``
     - ``null`` / ``null``
     - ``1``
     - 边界内没有见证。
   * - 反例极性：``forbid``、``invariant``、``must_reach``、
       ``response``；目标 SAT
     - ``sat``
     - ``property_violated``
     - 对象 / 对象，重放通过
     - ``1``
     - 找到有界反例。
   * - 反例极性，非 ``response``；目标 UNSAT
     - ``unsat``
     - ``property_satisfied``
     - ``null`` / ``null``
     - ``0``
     - 边界内没有反例。
   * - ``response`` 目标 UNSAT；后缀检查 UNSAT 或不需要
     - ``unsat``
     - ``property_satisfied``
     - ``null`` / ``null``
     - ``0``
     - 没有完整窗口违反，也没有未覆盖的尾部触发条件。
   * - ``response`` 目标 UNSAT；后缀检查 SAT
     - ``unsat``
     - ``incomplete``
     - 对象 / 对象，重放通过
     - ``3``
     - 脱离的 ``incomplete_suffix`` 模型只提供有限前缀证据，不构成性质结论。
   * - ``response`` 目标 UNSAT；后缀检查 ``unknown`` 或 ``timeout``
     - ``unsat``
     - ``incomplete``
     - ``null`` / ``null``
     - ``3``
     - 后缀检查没有产生模型，因此有界尾部不足以给出确定的满足结论。
   * - 任意主目标 ``unknown``
     - ``unknown``
     - ``unknown``
     - ``null`` / ``null``
     - ``3``
     - 求解器没有确定结论；可用时由 ``reason`` 说明原因。
   * - 任意主目标 ``timeout``
     - ``timeout``
     - ``timeout``
     - ``null`` / ``null``
     - ``3``
     - 共享求解预算在主目标得出确定结论前耗尽。
   * - 任意主目标 SAT；解码成功；重放返回不匹配项
     - ``sat``
     - 由极性决定
     - 对象 / 对象，重放未通过
     - ``4``
     - 重放信任门禁覆盖性质自身的退出码。
   * - 运行时安全检查 SAT；重放复现错误
     - ``unknown``
     - ``runtime_error``
     - 对象 / 对象，重放通过
     - ``5``
     - 证据是 ``runtime_error_prefix`` 模型；性质未评估，主搜索没有运行。
   * - 运行时安全检查 ``unknown`` 或 ``timeout``
     - ``unknown``
     - ``runtime_safety_unknown`` 或 ``runtime_safety_timeout``
     - ``null`` / ``null``
     - ``3``
     - 无法判定是否可达运行时错误，因此不发布性质结论。

人类可读报告
--------------

人类可读输出先报告有界性质结论，再展示求解器机制。首行会根据性质极性明确区分见证、反例、有界保证、空场景和无定论检查：

.. code-block:: text

   BMC <kind> <= <bound>: PROPERTY HOLDS WITHIN BOUND; WITNESS FOUND
   BMC <kind> <= <bound>: GOAL UNREALIZABLE WITHIN BOUND; NO WITNESS
   BMC <kind> <= <bound>: PROPERTY DOES NOT HOLD WITHIN BOUND; COUNTEREXAMPLE FOUND
   BMC <kind> <= <bound>: PROPERTY GUARANTEED WITHIN BOUND; NO COUNTEREXAMPLE
   BMC <kind> <= <bound>: PROPERTY INCONCLUSIVE; PRIMARY CHECK UNKNOWN
   BMC <kind> <= <bound>: PROPERTY INCONCLUSIVE; PRIMARY CHECK TIMED OUT
   BMC <kind> <= <bound>: PROPERTY INCONCLUSIVE; RESPONSE HORIZON INCOMPLETE
   BMC <kind> <= <bound>: SCENARIO FEASIBILITY UNKNOWN; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: SCENARIO FEASIBILITY TIMED OUT; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: SCENARIO FEASIBILITY NOT CHECKED; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: SCENARIO INFEASIBLE; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: RUNTIME ERROR REACHABLE WITHIN BOUND; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: RUNTIME SAFETY CHECK UNKNOWN; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: RUNTIME SAFETY CHECK TIMED OUT; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: EVIDENCE/REPLAY MISMATCH; RESULT UNTRUSTED

首个报告区块随后显示 ``Scenario``、``Property verdict``、
``Semantic interpretation`` 和 ``Primary search``。
``Property verdict`` 是直接面向用户的有界结论：``SATISFIED WITHIN BOUND``
表示已建立所请求的性质结果，``NOT SATISFIED WITHIN BOUND`` 表示缺少必要见证或找到了反例，
``NOT EVALUATED`` 表示场景可行性不允许给出性质结论，``INCONCLUSIVE`` 表示有界搜索没有得到性质结论。
括号中的内容继续区分见证、缺少见证、反例和异常状态。response 查询还会显示
``Response horizon``；非 response 查询省略这一行。``Conclusion`` 使用带量词的自然语言说明用户结论。
存在 SAT 证据时，``Evidence`` 会标明 ``PRIMARY WITNESS``、``PRIMARY COUNTEREXAMPLE`` 或
``INCOMPLETE SUFFIX``，并报告重放结果。空场景会把 ``Failure boundary`` 标为 ``KERNEL``、
``INITIALIZATION``、``ASSUMPTIONS`` 或 ``NOT LOCALIZED``；这表示累积约束边界，不是最小不可满足核，
也不表示某一条源码约束自身必然矛盾。
已启动的场景可行性检查超时时，``Scenario`` 为 ``TIMED OUT``；已启动但结果未知时为 ``UNKNOWN``。
如果共享预算在假设阶段启动前耗尽，则为 ``NOT CHECKED``。响应义务越过当前边界时，
这是带有 SAT 后缀证据的合法不完整结果，而不是求解器异常；其 ``Evidence`` 会包含 ``Horizon reason``，说明响应义务仍超出当前边界。

对于共享预算在假设阶段启动前耗尽的情况，对应的性质行是
``Property verdict: NOT EVALUATED (SCENARIO FEASIBILITY NOT CHECKED)``；
只有已经启动并实际超时的可行性检查才使用
``NOT EVALUATED (SCENARIO FEASIBILITY TIMED OUT)``。

``Semantic interpretation`` 直接说明逻辑含义，不要求读者自行组合求解状态与性质极性。
它明确区分“场景约束不可满足”和“性质目标不可满足”：前者表示不存在任何可行执行，
因此性质没有被评估；后者只有在场景已经可行时才具有性质语义。对于反例极性，反例目标不可满足
表示在当前边界内每条可行执行都满足性质；对于见证极性，则表示当前边界内不存在满足目标的执行。
这仍然是有界结论，不是无界定理。

``GOAL UNREALIZABLE WITHIN BOUND`` 仅用于见证极性的目标在可行有界场景中没有任何满足执行。
其单独的 ``Property verdict: NOT SATISFIED WITHIN BOUND (NO WITNESS)`` 行与
``property_satisfied: false`` 一致；首行强调证据形式，并不表示已经找到一条具体反例轨迹。
``PROPERTY GUARANTEED WITHIN BOUND`` 仅用于反例极性的目标在给定边界内不存在反例。

随后 ``Solver`` 显示主检查状态与毫秒耗时；设置后还会显示所有分阶段检查共享的总超时预算、响应窗口检查状态与耗时、
求解器原因和低层诊断。SAT 结果再显示紧凑轨迹，每行采用 ``源状态 -> 目标状态 [分支；事件；调用]``。
事件和调用各预览前三项，其余项显示省略数量。重放不匹配会逐条显示路径和消息。
``PROPERTY GUARANTEED WITHIN BOUND`` 表示场景可行，且给定边界内每条允许执行都没有反例；它不是无界定理。

末段始终说明有界结果的限制，并引导使用 ``--json`` 获取完整见证、运行时轨迹、不匹配和稳定诊断。
各节之间恰好一个空行，报告末尾恰好一个换行。``--color auto`` 在终端中用绿色表示见证或有界保证，
红色表示缺少见证、发现反例或重放不匹配，黄色表示空场景、无定论、响应未完成和有界提醒，青色表示报告标签；
颜色不会进入 JSON 或文件。脚本和大语言模型集成必须使用 ``--json``，不得解析人类文案、ANSI 或实时耗时。

解释区块
~~~~~~~~

``--explain-infeasibility formal`` 或 ``proof`` 会在人类报告后追加一个解释区块。
``BmcSolveResult.__str__()`` 与 ``to_text()`` 使用同一个辅助函数渲染同一区块，
因此读者从任一入口看到的文本完全一致。对一个不可行场景的真实调用输出如下。写出模型及其查询的两条命令会把 ``effect.fcstm`` 与 ``needs_effect.fbmcq`` 留在工作目录里，供本页后面的例子使用：

.. code-block:: console

   $ echo 'def int retries = 0; state Controller { event Purge; state Idle; state Purging; [*] -> Idle; Idle -> Purging :: Purge effect { retries = retries + 1; } }' > effect.fcstm
   $ printf 'init state("Controller.Idle") where retries == 0;\nassume at 1: var("retries") == 5;\ncheck reach <= 1: active("Controller.Purging");\n' > needs_effect.fbmcq
   $ pyfcstm bmc -i effect.fcstm -q needs_effect.fbmcq \
       --explain-infeasibility formal --color never
   ...
   Explanation: PARTIAL FORMAL DOMAIN EXPLANATION
   Classification: assumptions conflict with the feasible prefix

   Why no execution exists:
     1. The listed source groups are jointly unsatisfiable in assumptions_prefix. A more specific value/state derivation is not available for this expression shape.
   Derivation: STRUCTURAL ONLY

   Conflict constraints:
     1. needs_effect.fbmcq:2:1-2:34
        assume at 1: var("retries") == 5;
     2. needs_effect.fbmcq:1:1-1:50
        init state("Controller.Idle") where retries == 0;
     3. effect.fcstm:1:1-1:21
        def int retries = 0;
     4. generated transition constraint at step 0

   The displayed core is sufficient for UNSAT and proven subset-minimal.
   Core scope: assumptions_prefix
   Reduction: subset_minimal
   Reason: subset-minimal source core published with a structural_only derivation

   Solver: UNSAT in ... ms
   ...
   $ echo $?
   3

``Explanation`` 给出实际达成的深度及其完整程度。``Classification`` 是机器字段
``classification`` 对应的读者可读句子。``Why no execution exists`` 是叙述；这里它只有
一句结构性的话，``Derivation: STRUCTURAL ONLY`` 表示没有构造更具体的取值或状态推导。
冲突约束的每一项要么用两行给出作者约束的
位置与其源码文本，要么给出生成的支撑组，说明它的类别首段——``domain``、
``transition``、``initial``、``assumption`` 或 ``definedness``\ ——以及它约束哪个
frame 或 step。生成组占一行，若它还带有位置之外的构造元数据（被跟踪的 case 组确实带），
则再加一行缩进列出。

这里用类别首段而不是该组所属的聚合公式，原因是聚合词表太小：它只提供 ``domain``、
``transition``、``initial`` 与 ``environment`` 四个词，而构造器实际发布的组需要五个名词，
其中两个根本不是聚合名——assumption 组的聚合名是 ``environment``\ ，这个词在报告其他任何
地方都不出现；definedness 组的聚合名则视发布它的阶段而定，来自 initialization 时是
``initial``\ 、来自 assumption 时是 ``environment``\ ，既没命名该组、在两处之间也不稳定。``Core scope`` 与 ``Reduction`` 说明证明了什么、最小化进行到哪一步，
``Reason`` 说明这个核是怎样发布的。同一个查询请求 ``proof`` 时，``Reason`` 会说明为什么没有得到证明，
那次运行在下文展示。

当请求的深度比实际达成的更深时会多出一行，因此请求 ``proof`` 而得到 ``formal``
的调用者能同时看到两者：

.. code-block:: text

   Explanation depth: requested proof, achieved formal

每个 core 都会报告自己的 scope 与 reduction，无论最小性是否已证明；区分两者的是
scope 上面那句话。上面的区块不带粒度、成员数、带标签的最小性行和解释耗时，
这些属于下文的证明区块，那个区块还带有编号的推理步骤。


分类与冲突核归约
~~~~~~~~~~~~~~~~

``classification`` 指出冲突落在场景的哪一部分。该词表是封闭的，报告打印的是面向
读者的短语而非机器取值：

.. list-table::
   :header-rows: 1
   :widths: 38 62

   * - ``classification``
     - 打印的短语
   * - ``kernel_conflict``
     - the model's own domain and transition rules conflict
   * - ``initialization_self_conflict``
     - initialization is internally inconsistent
   * - ``initialization_domain_conflict``
     - initialization conflicts with the frame domain
   * - ``initialization_kernel_conflict``
     - initialization conflicts with the transition relation
   * - ``assumptions_self_conflict``
     - the assumptions are internally inconsistent
   * - ``assumptions_domain_conflict``
     - the assumptions conflict with the frame domain
   * - ``assumptions_prefix_conflict``
     - assumptions conflict with the feasible prefix

两个族的区别在于读者应该改什么。``initialization_*``\ 类冲突意味着 ``init`` 子句
根本无法满足，或者能满足却无法继续；``assumptions_*``\ 类冲突意味着是 ``assume``
子句让可行执行不复存在。``kernel_conflict`` 不牵涉这两者，它指向模型本身。

``reduction`` 说明冲突核发布前最小化推进到了哪一步：

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - ``reduction``
     - 含义
   * - ``raw``
     - 求解器自己给出的核，对 UNSAT 可靠但未收缩。
   * - ``partial_minimized``
     - 已证明可删的成员被删掉了，但预算在检验完每个剩余成员之前耗尽。
   * - ``subset_minimal``
     - 每个剩余成员都被检验过，一个也删不掉。

``subset_minimality`` 是这个断言本身，取 ``proven`` 或 ``not_proven``，且只有
``subset_minimal`` 携带 ``proven``。这个区分对决定改哪里的读者很重要：``raw``
核可能包含根本不属于该冲突的成员。


证明区块
~~~~~~~~

这个区块只有在确实有东西可解释时才出现：场景必须不可行，且请求的深度必须高于
``none``。可行场景没有冲突，``none`` 没有请求解释，所以两者都不打印标题——在那里
找不到标题是预期结果，不是字段缺失。

区块出现时，它的标题行是由两个事实\ **拼出来**\ 的，不是从一张清单里挑出来的，而
这条规则覆盖全部情形：

**产出了东西时**\ ，标题命名\ *实际达成*\ 的深度与它的完整程度——``COMPLETE`` 或
``PARTIAL``，接 ``FORMAL DOMAIN EXPLANATION`` 或 ``VERIFIED DOMAIN PROOF``。

**什么都没产出时**\ ——``achieved_mode`` 为 ``none``——没有已达成的深度可命名，于是
标题命名\ *被请求*\ 的深度，后接 ``NOT ACHIEVED``。

下面的运行覆盖规则的两半。最前面的命令写出第二个小模型和它的查询（``effect.fcstm`` 与 ``needs_effect.fbmcq`` 来自上面的例子），这些文件留在工作目录里，供本页后面的例子使用：

.. code-block:: console

   $ echo 'def int retries = 0; def int pressure = 0; state Controller { event Purge; state Idle; state Purging; state Vented; [*] -> Idle; Idle -> Purging :: Purge; Purging -> Vented; }' > latch.fcstm
   $ printf 'assume at 1: var("retries") == 1;\nassume at 1: var("retries") == 2;\ncheck reach <= 2: active("Controller.Vented");\n' > two_values.fbmcq
   $ pyfcstm bmc -i latch.fcstm -q two_values.fbmcq \
       --explain-infeasibility proof --color never
   ...
   Explanation: COMPLETE VERIFIED DOMAIN PROOF
   ...
   $ echo $?
   3
   $ pyfcstm bmc -i latch.fcstm -q two_values.fbmcq \
       --explain-infeasibility formal --color never
   ...
   Explanation: COMPLETE FORMAL DOMAIN EXPLANATION
   ...
   $ echo $?
   3
   $ pyfcstm bmc -i effect.fcstm -q needs_effect.fbmcq \
       --explain-infeasibility proof --color never
   ...
   Explanation: PARTIAL FORMAL DOMAIN EXPLANATION
   Explanation depth: requested proof, achieved formal
   ...
   Reason: the formal explanation is structural_only, but no rule in the catalog closes this core.
   ...
   $ echo $?
   3

最后两条命令只给求解器一毫秒的预算。工作能否在这一预算内完成取决于机器的速度和负载，所以文档检查不运行它们。下面是两次记录下来的运行：

.. code-block:: bash

   pyfcstm bmc -i latch.fcstm -q two_values.fbmcq \
       --explain-infeasibility proof --color never --timeout-ms 1
   pyfcstm bmc -i latch.fcstm -q two_values.fbmcq \
       --explain-infeasibility formal --color never --timeout-ms 1

.. code-block:: text

   Explanation: PROOF EXPLANATION NOT ACHIEVED
   ...
   Explanation: FORMAL EXPLANATION NOT ACHIEVED
   Reason: component probe did not start: budget exhausted before the probe started; ...
   ...
   (both commands end with exit status 3)

把规则套用到未展示的那个组合上：一个已构造但报告为 ``partial`` 的证明，标题会是
``PARTIAL VERIFIED DOMAIN PROOF``——因为达成的是 ``proof``，完整程度是 ``partial``。

这里没有对应的运行，原因不是语料缺用例，而是\ **当前实现产不出它**\ ，后者是更强的
说法。构造 ``BmcInfeasibilityExplanation`` 的九处代码里，只有一处设置
``achieved_mode="proof"``，而它同时把 ``status`` 硬编码为 ``complete``：证明要么闭合，
要么整体降级为 ``formal``。所以这个组合被冻结交付表允许、也被规则命名，但今天没有任何
代码发出它。请把这一行读作规则对深度阶梯预留形状给出的答案，而不是你应当期待看到的输出。

中间那种最容易意外：请求 ``proof`` 而降级时显示的是 ``FORMAL`` 标题，因为实际达成的
是 ``formal``。最后那种在没有任何证明的情况下标题里出现 ``PROOF``，因为什么都没达成，
可命名的只剩请求本身。

``Explanation depth:`` 只在标题本身让这一对变得有歧义时出现，也就是降级那种情形——
标题命名达成的深度，该行补上被请求的深度。它在 ``NOT ACHIEVED`` 形状里不出现，因为
标题已经命名了请求；请求被满足时也不出现。因此消费方应当在 JSON 里比较
``requested_mode`` 与 ``achieved_mode``，而不是去找那一行——它只在三种形状之一里存在。

``formal`` 深度上的 ``COMPLETE`` 意思是该档承诺的内容都产出了——一个分类与一个源组
冲突核——而不是"找到了证明"。把它读成"工具已经做完了"，正是这张表要防的误解。

最后一行需要仔细读。当 ``achieved_mode`` 为 ``none`` 时没有任何产出可供命名，于是
标题报告的是\ *请求*\ 的深度加上 ``NOT ACHIEVED``——也就是说，请求 ``proof`` 却什么
都没到达时，显示的是 ``PROOF EXPLANATION NOT ACHIEVED``，尽管并不存在证明。而降级到
``formal`` 是另一种情形：确实有产出，所以由达成的深度命名，显示 ``FORMAL`` 标题。
两种情形下差异都由 ``Explanation depth:`` 行报告，那才是可靠的分支依据。


``--explain-infeasibility proof`` 会构造证明，并在每一步都被核验过时发布它。区块
开头是 ``COMPLETE VERIFIED DOMAIN PROOF`` 而不是
``PARTIAL FORMAL DOMAIN EXPLANATION``，推理是编号的而非概括的。针对
``latch.fcstm`` 和一个把同一变量在同一帧钉成两个值的查询：

.. code-block:: console

   $ pyfcstm bmc -i latch.fcstm -q two_values.fbmcq \
       --explain-infeasibility proof --color never
   ...
   Explanation: COMPLETE VERIFIED DOMAIN PROOF
   Classification: the assumptions are internally inconsistent

   Why no execution exists:
     1. At frame 1, retries must equal 1.
     2. At frame 1, retries must equal 2.
     3. Therefore one value cannot be two things at once. No execution satisfies these query requirements, and the property was not evaluated.

   Conflict constraints:
     1. two_values.fbmcq:1:1-1:34
        assume at 1: var("retries") == 1;
     2. two_values.fbmcq:2:1-2:34
        assume at 1: var("retries") == 2;

   The displayed core is sufficient for UNSAT and proven subset-minimal.
   Core scope: assumptions_component
   Core granularity: source_group
   Core size: 2
   Reduction: subset_minimal
   Subset minimality: proven

   Proof strength:
     Input constraints: subset-minimal
     Reasoning graph: dependency-pruned
     Every reasoning step: checked against the encoded model semantics

   Review surfaces:
     assumption  two_values.fbmcq:1:1-1:34
     assumption  two_values.fbmcq:2:1-2:34
     No automatic repair has been selected.

   Explanation time: ... ms

   Solver: UNSAT in ... ms
   ...
   $ echo $?
   3

与 ``formal`` 区块的三处差异属于契约而非外观。标题写的是\ **已核验**\ 的证明，
所以那些句子背后的每一步都经过下文某种方法的检查。``Why no execution exists``
是按依赖顺序读出的证明，一步一条具体的句子，以矛盾收尾，而上面的 ``formal`` 区块只有一句
结构性的话和一行 ``Derivation: STRUCTURAL ONLY``。而 ``Reason:`` 行不存在：
``Subset minimality`` 与 ``Proof strength`` 之间没有这样一行，因为完整证明
没有“为何提前停止”可解释，而 ``formal`` 区块总要说明它做不到什么。证明区块还多出
``Core granularity``、``Core size``、``Subset minimality``，``Proof strength`` 与
``Review surfaces`` 两节，以及每次运行都不同的 ``Explanation time``。

收尾那句话报告的是"不存在任何执行，因此属性未被求值"。空场景与属性被违反是两个
不同的结论；读者不能把这个区块当作反例。


证明词表
~~~~~~~~

证明的每一步是一个节点。``kind`` 说明节点的用途：

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - ``kind``
     - 含义
   * - ``input``
     - 把一个冲突核成员重述为归一化事实。恰好一个成员，且每个子集极小
       （subset minimal）成员恰好有一个 ``input`` 节点。
   * - ``derived``
     - 从已建立的事实产出一个新事实。
   * - ``contradiction``
     - 唯一的根，表明已建立的事实无法同时成立。

``rule_id`` 指出是哪条规则产出了该节点的结论。目录是封闭的；需要目录之外读法的
查询会降级为 ``formal``，而不是临时发明一条。

「可达」一列记录当前是否已知有查询能产出携带该规则的节点。\ **没有任何规则不可达**\ ：每一条都
能被某个用户写得出的查询点亮。其中三条曾有一段时间在等第四条，解开它们的是什么，详见
:doc:`/explanations/bmc_solving/index_zh`。

结论不为矛盾本身的那些规则就是产出 ``derived`` 节点的规则，因此这类冲突上发布的证明是一条
链而不是一把扇：子集极小成员各一个 ``input`` 节点，每一步一个 ``derived`` 节点，加上唯一的
``contradiction`` 根。没有链能到达的冲突仍然发布那把扇，消费方两种形状都要接受。

.. list-table::
   :header-rows: 1
   :widths: 26 12 62

   * - ``rule_id``
     - 可达
     - 它得出什么结论
   * - ``source_fact``
     - 是
     - ``input`` 节点自身的事实，取自它重述的那个冲突核成员。
   * - ``case_condition_entailment``
     - 是
     - 同一个转移 case，但条件已被消去。一个 case 的赋值只在该 case 适用时成立，所以
       必须先从冲突核成员把条件立起来，赋值才能用——这件事由求解器完成，对着成员\ **自身
       的约束**\ 做，而不是对着它们已发布的事实。节点会点名蕴含该条件的成员，并记
       ``solver_entailment``；``condition`` 是整个键被移除而非置空，因为求值规则按键判断。
   * - ``transition_assignment``
     - 是
     - 一次转换的 effect 在下一帧赋给某变量的值。步关系把该赋值发布为
       ``transition_case``，绑定证明它与该组的恰好一条要求等价，而
       ``case_condition_entailment`` 提供这条规则要读的无条件形态。
   * - ``equality_substitution``
     - 是
     - 把已知值代入另一个事实后的结果，用于操作数仍是符号的情形。
   * - ``arithmetic_evaluation``
     - 是
     - 一个算术步骤留在变量里的值。它消费一个 ``arithmetic_expression`` 事实，而该事实
       由 ``transition_assignment`` 产出。
   * - ``interval_intersection``
     - 是
     - 不存在同时满足此处全部界限的值。
   * - ``state_domain_exhaustion``
     - 是
     - 某一帧已经没有可处于的状态。
   * - ``definedness_failure``
     - 是
     - 某个运算在此处要求的取值上无法保持有定义。
   * - ``incompatible_equalities``
     - 是
     - 同一个槽位被要求持有两个不同的值。
   * - ``boolean_complement``
     - 是
     - 同一个要求同时被要求成立又被排除。经事件断言可达：``assume event("Root.A.Go", 0) == true``
       与 ``assume event("Root.A.Go", 0) == false`` 会发布两个 ``proposition`` 事实，
       ``identity`` 相同而 ``holds`` 相反。步号是 ``identity`` 的一部分，所以同一事件
       在两个步上是两个主体而非一个。写在状态上的对立式\ **不**\ 触发它，也不需要触发它：
       ``assume at 1: active("Root.A")`` 配 ``assume at 1: !active("Root.A")`` 发布的是两个
       只在 ``excluded`` 上相反的 ``state_membership`` 事实，由下面的
       ``excluded_state_selected`` 闭合。状态断言不改走 ``proposition``，因为穷尽帧状态域的
       那条规则正是读这些排除，改了它会失去唯一的前提来源。
   * - ``excluded_state_selected``
     - 是
     - 某一帧被要求处于它同时排除的状态。两个前提来自同一个已发布事实类的两种读法：成立的
       状态要求读作该帧状态槽上的等式，被排除的读作排除。此前的规则都不适用——状态槽上的
       等式不是第二个等式，单个状态也不是一个域。
   * - ``preceding_value_entailment``
     - 是
     - 某变量在「某要求陈述它的那一帧」的前一帧持有同一个值。只保持变量的步骤说不出任何
       事实能复述的话，所以这里改问求解器「核成员强制了什么」，并点名强制它的那些成员。
       方向是反向的，因为陈述该值的要求是单个成员，这正是引用接缝能记录的形态；向前传递的
       前提会是派生节点，而派生节点代表其子树用到的全部成员。

其中六条由入库的 benchmark 语料
``benchmarks/bmc/infeasibility/cases/handwritten/`` 行使，其报告记录了哪个用例产出了
哪条规则。入库报告的测量早于 ``boolean_complement`` 变为可达，因此只记录其中五条；
走到第六条的用例是同一份语料里的 ``event_conflict.fbmcq``\ 。算术链那几条规则，连同
``excluded_state_selected`` 与 ``preceding_value_entailment``\ ，由
:doc:`/explanations/bmc_solving/index_zh` 给出的查询走到，尚无对应的语料用例。实测
比值请从那里读，而不要从本页读：它是那份语料在某个版本上的性质，不是工具的性质。

``verification_method`` 说明是谁认可了这一步；这个划分是证明的信任边界，不是标签：

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - ``verification_method``
     - 检查了什么
   * - ``core_binding``
     - 归一化事实被重新编码，并与冲突核成员做双向检查：``group => fact`` 与
       ``fact => group`` 都必须被驳倒。任一方向返回 unknown、超时或不成立，都会
       让该证明无法进入 ``complete``。仅 ``input`` 节点使用。
   * - ``core_binding_unit``
     - 该成员所属的组按 case 各持一条要求，因此它是一个合取式，任何单条事实都蕴含
       不了它的全部。事实被重新编码后与该合取式中的\ **一条**\ 要求做双向检查，
       节点通过 ``unit_index`` 与 ``unit_count`` 指明是哪一条。若一条事实同时等价于
       两条要求，它谁也没有指认，此时绑定被拒绝而不是择一。仅 ``input`` 节点使用。
   * - ``rule_checker``
     - 一个独立检查器不复用构造它的代码，从前提重新推导出该结论。``derived``
       与根节点使用。
   * - ``solver_entailment``
     - 该步骤的规则与边条件由求解器判定，而不是由检查器判定，因为要问的是冲突核成员
       的约束，而不是检查器看得到的已发布事实。节点的 ``item_ids`` 点名求解器用到的
       成员，且它们是已发布冲突核的子集。``derived`` 与根节点使用。

证明还会陈述它对自身形状的断言。``input_minimality`` 为 ``subset_minimal``：输入
恰好是子集极小的冲突核，一个成员一个节点；缺失、多余或重复的输入会被拒绝而不是
发布。``graph_minimality`` 为 ``dependency_pruned``：发布的每个节点都可从根到达。
``verification_status`` 为 ``verified``，且这是它唯一的取值——未核验的图根本不会
被发布。


解释类型
~~~~~~~~

Python 调用方通过冻结的 dataclass 读取同样的内容，而不是去解析报告文本：

.. list-table::
   :header-rows: 1
   :widths: 34 66

   * - 类型
     - 它携带什么
   * - :class:`~pyfcstm.bmc.BmcInfeasibilityExplanation`
     - ``requested_mode``、``achieved_mode``、``status``、``reason``、
       ``classification``、``elapsed_ms``，以及 core、narrative 与 proof。
   * - :class:`~pyfcstm.bmc.BmcConflictCore`
     - ``scope``、``granularity``、``items``、``reduction`` 与
       ``subset_minimality``。
   * - :class:`~pyfcstm.bmc.BmcCoreItem`
     - 一个冲突核成员：稳定 id、语义角色、约束引用与归一化事实。
   * - :class:`~pyfcstm.bmc.BmcConstraintRef`
     - 该成员来自哪个阶段的哪个公式。
   * - :class:`~pyfcstm.bmc.BmcSourceRef`
     - 该成员写在哪个文档的什么位置。
   * - :class:`~pyfcstm.bmc.BmcConflictNarrative`
     - ``derivation_status``、``headline`` 与 ``reasoning_steps``。
   * - :class:`~pyfcstm.bmc.BmcReasoningStep`
     - 一句话，附带它所读的冲突核成员与证明节点。
   * - :class:`~pyfcstm.bmc.BmcConflictProof`
     - ``scope``、``root_id``、``nodes``、``input_minimality``、
       ``graph_minimality`` 与 ``verification_status``。
   * - :class:`~pyfcstm.bmc.BmcProofNode`
     - ``stable_id``、``kind``、``rule_id``、``premise_ids``、``conclusion``、
       ``item_ids``、``human_text`` 与 ``verification_method``。

.. code-block:: python

    from pyfcstm.bmc import BmcConflictProof, BmcProofNode, solve_bmc_property

    result = solve_bmc_property(
        model, query_text, infeasibility_explanation="proof"
    )
    explanation = result.feasibility.explanation
    if explanation is not None and explanation.proof is not None:
        proof: BmcConflictProof = explanation.proof
        for node in proof.nodes:
            assert isinstance(node, BmcProofNode)
            print(node.stable_id, node.rule_id, node.verification_method)

同一个对象在 JSON 中位于 ``result.feasibility.explanation``；它的 ``proof`` 键在
低于 ``proof`` 的任何深度下为 ``null``，在 ``proof`` 深度但发生降级时同样为
``null``。


解释状态与降级
~~~~~~~~~~~~~~

``requested_mode`` 是调用方请求的深度，``achieved_mode`` 是实际产出的深度。
``status`` 说明已达成深度的完整程度：

.. list-table::
   :header-rows: 1
   :widths: 22 78

   * - ``status``
     - 含义
   * - ``complete``
     - 已达成深度产出了它承诺的全部内容。
   * - ``partial``
     - 只产出了一部分。``reason`` 说明是什么让它停在那里。
   * - ``unknown``
     - 该深度依赖的某个检查返回了不确定结果。
   * - ``timeout``
     - 解释预算在达到该深度之前耗尽。

深度、status 与载荷字段的组合并非任意。完整集合是一张十四行矩阵，由公开构造器强制；
与其在这里复述它——本页早先的版本试过并且写错了——读者需要的是这两条事实：

* ``complete`` 意味着该深度交付了它承诺的内容，所以 ``achieved_mode`` 为 ``none``
  时永远不是 ``complete``。构造这种组合会抛出
  ``achieved_mode 'none' cannot be complete; it is partial, unknown or timeout``。
* ``reason`` 是例外，且值得知道，因为降级的结果正是通过它解释自己的：``complete``
  从不携带它——没有什么要解释的——而 ``partial``、``unknown``、``timeout`` 一定携带。
  这一条在全部十四条签名、三种达成深度上都成立。
* 其余载荷字段不要去推断。``classification``、``core``、``narrative`` 与 ``proof``
  请按"是否存在"来读，而不是从 ``status`` 预测；上文逐个记录了它们，且每个都可为空。

:class:`~pyfcstm.bmc.BmcInfeasibilityExplanation` 会拒绝矩阵之外的组合并给出指明问题
的消息，所以构造它的消费方立刻就会知道，而只读取结果的消费方根本不需要这张矩阵。

因此，请求 ``proof`` 而发生降级时，``achieved_mode`` 报告为 ``formal``，并由
``reason`` 指明原因。针对一个转换效果让 ``retries`` 加一的模型，以及一个假设了另一个取值的查询（上面的 ``effect.fcstm`` 与 ``needs_effect.fbmcq``\ ）：

.. code-block:: console

   $ pyfcstm bmc -i effect.fcstm -q needs_effect.fbmcq \
       --explain-infeasibility proof --color never
   ...
   Explanation: PARTIAL FORMAL DOMAIN EXPLANATION
   Explanation depth: requested proof, achieved formal
   ...
   Reason: the formal explanation is structural_only, but no rule in the catalog closes this core.
   ...
   $ echo $?
   3

降级不等于失败：``formal`` 区块仍然给出分类、子集极小的冲突核以及每个源位置。
对某些冲突，它给出的信息甚至\ **多于**\ 证明——参见
:doc:`/explanations/bmc_solving/index_zh` 中的边界说明。


直接打印 Python 结果对象
------------------------

直接使用 ``str(result)`` 或 ``result.to_text()`` 打印 ``BmcSolveResult`` 时，
也会使用与 CLI 相同的语义词汇。摘要位于规范字段表之前，因此 Python 调用方无需先解释原始
``SAT``/``UNSAT`` 字段，就能直接看到极性、有界结论、场景状态、响应窗口和可用模型角色：

需要生成面向人的程序化报告时，可以直接读取 ``result.property_verdict``，无需解析 ``str(result)``；它返回与
``Property verdict`` 行完全相同的规范文本。该属性由 ``result.outcome`` 推导，并在括号中保留证据类型区别；
它是展示文本，不是新增的 JSON 业务字段。

下面的脚本打印上面例子里 ``effect.fcstm`` 的结果：

.. testcode::

   from pyfcstm.bmc import compile_bmc_query, solve_bmc_property
   from pyfcstm.model import load_state_machine_from_text

   model = load_state_machine_from_text(open("effect.fcstm").read())
   query = 'check reach <= 2: active("Controller.Purging");'
   print(solve_bmc_property(compile_bmc_query(model, query)))

.. testoutput::

   BmcSolveResult: PROPERTY HOLDS WITHIN BOUND; WITNESS FOUND
   Scenario: FEASIBLE
   Property verdict: SATISFIED WITHIN BOUND (WITNESS FOUND)
   Semantic interpretation: A satisfying witness execution exists within the bound; this is existential evidence, not a universal guarantee.
   Primary search: WITNESS = SAT
   Conclusion: At least one admissible execution satisfies the reach objective within 2 macro-steps.
   Evidence:
     Model role: PRIMARY WITNESS
     Model evidence: SAT model available.

   Details:
   BmcSolveResult
   field... value
   ...

同一映射也覆盖 ``NO WITNESS``、``COUNTEREXAMPLE FOUND``、``PROPERTY GUARANTEED``、
场景不可行、场景可行性未知/超时、主检查未知/超时以及响应窗口未完成。
求解结果对象不拥有运行时重放；``BmcReplayResult`` 仍然是独立对象，负责打印重放成功或不匹配详情。
CLI 将两个对象组合起来，在必要时输出 ``RESULT UNTRUSTED``。

对于无法得出结论的结果，``Evidence`` 还会直接给出可操作的原因。
场景可行性结果会标明 ``ASSUMPTIONS`` 阶段，以及 ``UNKNOWN``/``TIMED OUT`` 状态和求解器原因；
如果共享超时预算在该阶段启动前已经耗尽，也会明确说明该阶段 ``NOT CHECKED``。
主检查为 ``unknown``/``timeout`` 时会显示 ``Primary reason``；响应窗口未完成时，会针对开放、未知、超时、禁用或未检查的后缀检查显示
``Horizon reason``。这些信息属于 CLI 与 ``str(result)``/``result.to_text()`` 共用的公开文本表现，
并不只隐藏在低层 ``Details`` 表格中。

JSON 封装
-------------

JSON 使用 UTF-8、两空格缩进、递归键排序、保留非 ASCII 字符，并以一个换行结尾。模式
中声明 ``additionalProperties: false`` 的每个对象都拒绝未声明键。原始 Z3 模型和
完整 SMT 公式有意不输出。

.. list-table:: 顶层 JSON 字段
   :header-rows: 1
   :widths: 20 22 15 43

   * - 字段
     - 类型/允许值
     - 始终存在
     - 含义
   * - ``input``
     - 对象
     - 是
     - ``model_path`` 和 ``query_path`` 是用户提供的路径字符串。
   * - ``property``
     - 对象
     - 是
     - 编译后性质身份：``kind``、``polarity``、``bound``、可空
       ``case_label`` 和仅 ``response`` 使用的 ``response_window``。
   * - ``result``
     - 对象
     - 是
     - 规范 ``BmcSolveResult`` 摘要。
   * - ``witness``
     - 对象或 ``null``
     - 是
     - CLI 选出主模型或后缀模型时为带角色信息的轨迹；没有模型角色时为 ``null``。
   * - ``replay``
     - 对象或 ``null``
     - 是
     - 选出模型角色时为运行时重放结果，否则为 ``null``。
   * - ``exit_code``
     - ``0, 1, 3, 4`` 之一
     - 是
     - 有报告分支的准确进程退出码镜像。用法错误和仅标准错误的错误没有封装。

``property.kind`` 是 ``reach``、``forbid``、``invariant``、``must_reach``、
``exists_always``、``response``、``cover`` 之一；``property.polarity`` 是
``witness`` 或 ``counterexample``；``bound`` 是至少为 1 的整数；``case_label`` 是
字符串或 ``null``；``response_window`` 对 ``response`` 是正整数，对其他类别是 ``null``。

.. list-table:: ``result`` 字段
   :header-rows: 1
   :widths: 24 24 52

   * - 字段
     - 类型/值
     - 契约
   * - ``node``
     - 固定为 ``bmc_solve_result``
     - 规范节点判别字段。
   * - ``kind``, ``polarity``
     - 与 ``property`` 相同的闭集
     - 从已求解公式复制的身份。
   * - ``status``
     - ``sat``、``unsat``、``unknown``、``timeout``
     - 主目标求解器状态；不能直接当作通用成功标志。
   * - ``property_satisfied``
     - 布尔值或 ``null``
     - 考虑极性的有界结论；无定论时为 ``null``。
   * - ``witness_found``
     - 布尔值
     - 仅见证极性目标 SAT 时为真。
   * - ``counterexample_found``
     - 布尔值
     - 仅反例极性目标 SAT 时为真。
   * - ``incomplete``
     - 布尔值
     - 主目标 ``unknown``/``timeout`` 或 ``response`` 边界未决时为真。
   * - ``outcome``
     - ``property_satisfied``、``property_violated``、``witness_found``、
       ``no_witness``、``incomplete``、``timeout``、``unknown``、
       ``scenario_infeasible``、``feasibility_timeout``、
       ``feasibility_unknown``、``runtime_error``、``runtime_safety_unknown``、
       ``runtime_safety_timeout``
     - 稳定的消费方分类，应与 ``exit_code`` 一起使用。
   * - ``reason``
     - 字符串或 ``null``
     - 仅主目标 ``unknown``/``timeout`` 时保存原始原因；SAT/UNSAT 时为 ``null``。
   * - ``cone_slicing``
     - 对象；仅开启切片时出现
     - ``enabled`` 固定为 true；``retained_count`` 是保留的持久变量数；
       ``dropped_variables`` 是尝试删除的变量名列表；``skipped_reason`` 为 null、
       ``abstract_actions`` 或 ``no_removable_variables``；``fallback`` 表示是否已
       使用完整模型重跑。跳过时删除列表为空；关闭时整个字段不存在。
   * - ``solver_profile``
     - ``default``、``logic`` 或 ``tactic``
     - 请求的主求解器配置；默认是 ``default``。
   * - ``solver_logic``
     - ``QF_LIA``、``QF_LRA``、``QF_LIRA``、``QF_NIA``、``QF_NRA``、``NIRA`` 或 null
     - ``logic`` 实际选中的片段。未识别片段时回退默认求解器并记录 null；
       ``default`` 和 ``tactic`` 始终为 null。
   * - ``solver_context``
     - ``fresh`` 或 ``shared``
     - 本次调用的求解器实际运行的位置：``fresh`` 是本次调用的所有求解器共用的
       全新 Z3 上下文，``shared`` 是构造公式的上下文。线性算术之外的查询即使
       请求了 ``fresh`` 也记录 ``shared``。``fresh`` 让返回的见证和 Z3 搜索计数
       只由模型、查询、选项和 Z3 版本决定。
   * - ``solver_statistics``
     - 非空字符串键到有限非负数的对象
     - 主检查刚完成时读取的 Z3 统计；未开始检查时为空对象。键随 Z3 版本与配置变化，
       缺项不代表零。``rlimit count`` 和 ``num allocs`` 是上下文累计值，不能当成
       本次查询的工作量。手动构造结果时默认空对象。
   * - ``elapsed_ms``
     - 有限数值，``>= 0``
     - 主检查墙钟时间；本质上不确定。
   * - ``timeout_ms``
     - 正整数或 ``null``
     - 本次调用中所有分阶段检查共享的一次总超时预算。
   * - ``has_model``
     - 布尔值
     - 仅主目标有 SAT 模型时为真；原始模型不输出。
   * - ``incomplete_status``
     - 状态枚举或 ``null``
     - 独立边界不完整检查的状态。
   * - ``incomplete_reason``
     - 字符串或 ``null``
     - 次检查无定论原因；次检查 SAT/UNSAT 时为 ``null``。公式暴露次检查时，CLI 总会启用它。
   * - ``has_incomplete_model``
     - 布尔值
     - 仅次检查有 SAT 模型时为真；原始模型不输出。
   * - ``incomplete_elapsed_ms``
     - 有限数值或 ``null``
     - 次检查实际执行时的耗时。
   * - ``total_elapsed_ms``
     - 有限且至少为 0 的数值
     - Python 侧公共求解端到端区间，包含分阶段结果对象的构造耗时。
   * - ``feasibility``
     - 对象
     - ``K_N``、``S_init``、``S_assume`` 的阶段证据；已检查的
       ``unknown``/``timeout`` 不能升级成 ``scenario_infeasible``。
   * - ``available_model_roles``
     - 封闭角色字符串数组
     - ``primary_witness``、``primary_counterexample``、
       ``incomplete_suffix`` 或 ``runtime_error_prefix``。
   * - ``runtime_safety``
     - 对象或 ``null``
     - 关闭检查时为 ``null``。否则 ``status`` 为 ``safe``、``violated``、``unknown``、
       ``timeout`` 或 ``not_applicable``\ （没有会出错的运算）；``sites`` 是检查的运算数；
       ``elapsed_ms`` 是检查的求解时间；``reason`` 只在 ``unknown``/``timeout`` 时给出；
       ``error`` 是第一个出错的运算，含 ``step``\ （变量初值时为 ``null``）、目录中的
       ``kind`` 和 ``location``。
   * - ``diagnostics``
     - 字符串数组
     - 求解器/公式诊断；可含不确定的 ``incomplete_elapsed_ms=...``。

黄金测试对 ``elapsed_ms`` 和次检查耗时诊断应固定假值或检查范围，不能精确
比较实时耗时。键集合、枚举、可空性和其他稳定值仍应精确检查。

可行性与模型角色
------------------

``result.outcome == "scenario_infeasible"`` 表示已经证明 ``S_assume`` 不可满足。
这不是性质失败：``property_satisfied`` 为 ``null``，没有可用模型角色，并且会跳过
response suffix 检查。``S_assume`` 可行时，主目标 SAT 模型会被标记为
``primary_witness`` 或 ``primary_counterexample``；主目标 UNSAT 且 ``Psi_q`` SAT 的
response 结果会被标记为 ``incomplete_suffix``。该轨迹可以用于重放有限前缀，但脱离的
性质结论仍然是 ``incomplete``。

``timeout_ms == null`` 表示不向 Z3 设置超时。有限值是一次公共总预算，由主目标、可行性、
定位和 suffix 检查共同消耗；预算耗尽后不会启动后续检查。

模式同时保留不可行定位的证据边界：当 ``infeasible_stage == "initialization"`` 时，
``kernel`` 前缀必须是经过检查的 SAT 证据，``initialization`` 必须是经过检查的 UNSAT
证据；当 ``infeasible_stage == "assumptions"`` 时，``kernel`` 前缀必须为 SAT（可以是
推断证据），``initialization`` 必须是经过检查的 SAT，``assumptions`` 必须是经过检查的
UNSAT。``origin == "inferred"`` 只能表示可信的更强结果已经蕴含了 SAT 事实，不能代替
区分首个不可行阶段所必需的求解器检查。

对于非空 ``available_model_roles`` 的当前结果，``witness`` 和 ``replay`` 都必须使用
带角色信息的形状，并且携带与结果完全相同的角色；角色数组为空时，两者都必须为
``null``。这样即使每个对象单独看都符合结构，外部封装也不能拼接来自不同模型通道的
证据。当前形状与兼容旧调用的形状依靠字段集合区分，不依靠载荷版本字段。

运行时安全与错误前缀
--------------------

运行时安全检查（runtime-safety check）判断是否存在某条可接受的执行，到达一个会被运行时
拒绝的运算。每次守卫求值和每个动作块都是一个求值点，按仿真器实际求值的顺序排列：
源状态处按声明顺序惰性选择的候选，推测验证在每个嵌套选择处对全部候选的急切检查，
以及位于之后失败、最终不会形成宏步分支的路径上的动作块。第 ``k`` 步的错误需要一个
合法的 ``k`` 步前缀，以及直到第 ``k`` 步的假设实例；对之后的帧不做任何假设，因为
运行时根本不会产生它们。

错误可达时，结果唯一的模型角色是 ``runtime_error_prefix``。其见证包含出错步骤之前
已完成的步骤，并在 ``verdict.runtime_error`` 中给出出错步骤的事件和输入及错误位置。
重放先执行该前缀，再执行一个周期，必须在同一步、由同一类运算（守卫或动作）引发
同一种错误；否则就是重放不匹配，退出状态为 ``4``。

.. code-block:: fcstm

   input int d;
   state Root {
       [*] -> A;
       state A;
       state B;
       state C;
       A -> B : if [d == 1];
       A -> C : if [10 / d > 1];
   }

对 ``check reach <= 2: active("Root.B");``\ ，第一个守卫不成立时第二个守卫会除以
``d``\ ，所以 ``d == 0`` 就是一个错误：

.. code-block:: console

   $ echo 'input int d; state Root { [*] -> A; state A; state B; state C; A -> B : if [d == 1]; A -> C : if [10 / d > 1]; }' > division.fcstm
   $ echo 'check reach <= 2: active("Root.B");' > division.fbmcq
   $ pyfcstm bmc -i division.fcstm -q division.fbmcq --color never
   BMC reach <= 2: RUNTIME ERROR REACHABLE WITHIN BOUND; PROPERTY NOT EVALUATED
   Scenario: NOT CHECKED
   Property verdict: NOT EVALUATED (RUNTIME ERROR REACHABLE)
   ...
   Evidence:
     Runtime error: division_by_zero at step 1
     Runtime error location: guard g1 in transition Root.A::1::A->C
     Model role: RUNTIME ERROR PREFIX
     Model evidence: SAT error-prefix model available.
     Replay: runtime error reproduced: transition guard evaluation failed: division by zero

   Runtime safety check: VIOLATED in ... ms over 1 operation(s)
   Solver: NOT RUN
   Solver reason: property not evaluated: runtime safety violated
   Feasibility: kernel=not_checked, initialization=not_checked, assumptions=not_checked
   ...
   $ echo $?
   5

进程退出状态为 ``5``。在 JSON 中，同一个错误以三种角色出现（只保留承载它的字段）：

.. code-block:: json

   {
     "result": {"outcome": "runtime_error", "runtime_safety": {"status": "violated", "sites": 1,
       "error": {"kind": "division_by_zero", "location": "guard g1 in transition Root.A::1::A->C", "step": 1}}},
     "witness": {"model_role": "runtime_error_prefix", "verdict": {"runtime_error": {
       "events": [], "inputs": {"d": 0}, "kind": "division_by_zero",
       "location": "guard g1 in transition Root.A::1::A->C", "step": 1}}},
     "replay": {"runtime_error": {"kind": "division_by_zero",
       "message": "transition guard evaluation failed: division by zero"}}
   }

把第一个守卫改成 ``d == 0`` 后，除法受到保护：检查报告 ``safe``\ ，性质照常评估。

.. list-table:: 运行时错误示例与边界
   :header-rows: 1
   :widths: 34 26 40

   * - 模型片段
     - 查询
     - 报告
   * - ``A -> B : if [d == 1]; A -> C : if [10 / d > 1];``
     - ``check reach <= 2: active("Root.B");``
     - 退出状态 ``5``\ ；``guard g1 in transition Root.A::1::A->C`` 处
       ``division_by_zero at step 1``。
   * - ``def float x = sqrt(0 - 1); state Root;``
     - ``check reach <= 1: active("Root");``
     - 退出状态 ``5``\ ；``initializer for x`` 处 ``math_domain at initialization``\ ；
       轨迹行为 ``init: RUNTIME ERROR math_domain (initializer for x)``\ ，
       ``verdict.runtime_error.step`` 为 ``null``。
   * - ``def int x = 0;`` 与 ``enter { x = x / 2; }``\ ，配合
       ``init cold havoc *;`` 和 ``assume at 0: var("x") == 7;``
     - ``check reach <= 2: terminated();``
     - 退出状态 ``5``\ ；``writeback of x after action block state_enter in state Root.A``
       处 ``writeback_non_integral at step 0``\ ：``7 / 2`` 为 ``3.5``\ ，``int`` 拒绝该值。
   * - 第一行的模型，第一个守卫改为 ``d == 0``
     - 同一查询
     - ``runtime_safety.status`` 为 ``safe``\ ；除法从不会被求值，性质照常评估。
   * - 第一行的模型，加上 ``--no-runtime-safety``
     - 同一查询
     - ``runtime_safety`` 为 ``null``\ ，性质只在不触发错误的执行上评估：退出状态 ``0``\ ，
       给出见证。

见证字段
------------

角色化轨迹的 ``frames[*].vars`` 和抽象调用 ``snapshot`` 仅包含持久状态与输出。
``initial.parameters`` 保存完整固定配置。每个非结束步的 ``inputs`` 按模型声明顺序
保存完整数值输入，包括未读取的输入；吸收步的 ``inputs`` 和 ``input_reads`` 为空。
``input_reads`` 是按声明顺序排列、无重复的输入子集，包含当前路径、选择路径所需的
守卫及显式假设的读取证据。它是来源信息，不声称模拟器独立重建了读取日志。

回放使用 ``ReplayInputPattern``，执行前校验完整输入和参数名称集合。在原有帧、
事件和调用核对之外，还将输入与周期结果、``last_inputs`` 和已提交历史比较。
缺失的见证输入不会由零值或随机采样补齐。

选出的见证轨迹可能对应主模型或后缀模型。CLI 输出使用带角色信息的形状，根节点包含
``model_role`` 和 ``verdict``；直接接收原始模型的 ``decode_bmc_witness`` API 输出不含
这两个字段的兼容形状。在带角色信息的形状中，``model_role`` 位于见证根节点，不位于
``solver`` 内。下面说明根节点及嵌套记录的必需字段。

.. list-table:: 见证根节点与嵌套记录
   :header-rows: 1
   :widths: 24 25 51

   * - 路径/记录
     - 字段
     - 含义与约束
   * - ``witness.property``
     - ``kind``、``polarity``、``bound``、``case_label``、``response_window``
     - 与封装中的性质形状相同。
   * - ``witness.solver``
     - ``model_status``、``primary_status``、``incomplete_status``、耗时和原因字段
     - 选中的模型状态为 SAT；``incomplete_suffix`` 的主状态为 UNSAT、次状态为 SAT；
       已完成的 SAT/UNSAT 检查原因为 ``null``。
   * - ``witness.model_role`` 和 ``witness.verdict``
     - 封闭角色和脱离的结论对象
     - 角色与结论必须一致；suffix 重放不能被提升为性质结论。
   * - ``witness.initial``
     - ``mode``、``state``、``sentinel``、``vars``、``parameters``
     - 重放初始化元数据。状态可为 ``null``；哨兵为 ``init``、``terminated`` 或
       ``null``；变量是 JSON 稳定映射。
   * - ``witness.frames[]``
     - ``index``、``state_id``、``state``、``sentinel``、``terminated``、``vars``
     - 解码后的符号帧。哨兵帧的状态标识/路径为 ``null``；``terminated``
       与哨兵一致。
   * - ``witness.steps[]``
     - ``index``、``source_frame``、``target_frame``、``case_label``、
       ``case_kind``、``progress``、``source_state``、``target_state``、
       ``delta``、``gamma``、``input_events``、``event_reads``、
       ``abstract_calls``、``consumed_events``、``unconsumed_events``、
       ``inputs``、``input_reads``
     - 一个解码后的宏步。哨兵对应的源/目标状态可为 ``null``。
       事件消费有顺序；未消费事件等于重放输入减去已消费事件。
   * - ``witness.diagnostics``
     - 字符串数组
     - 解码诊断。

含区域（region）的模型里，帧、步、起点与调用记录还带有可选字段，见\ :ref:`含区域的模型一节 <bmc-results-region-fields-zh>`\ ；不含区域的模型里它们从不出现。

每个事件对象有 ``path``\ （全限定事件路径）、``reason``\ （解码来源）和布尔值
``model_value``。重放的 ``input_events`` 只包含值为真且原因为
``case_positive``、``explicit_true_assumption`` 或 ``property_support`` 的事件。
调试用 ``event_reads`` 使用 ``negative_case_read``、``explicit_false_assumption`` 或
``model_debug``，不作为重放输入。

每条抽象调用记录有 ``ordinal``、``action_name``、``stage``、``role``、
``state``、``active_leaf``、可空 ``named_ref`` 和调用前变量 ``snapshot``。
``active_leaf`` 是调用执行时的运行时状态路径：存在活跃叶状态时为该叶状态，否则为该
调用的宿主状态路径。进入或离开复合状态、以及执行声明在复合状态上的普通 ``during``
动作时不存在活跃叶状态，此时 ``active_leaf`` 等于 ``state``。
``named_ref`` 是调用点处的具名 ``ref`` 动作；调用点本身不是具名 ``ref`` 时为
``null``\ ：只有调用点能为自己这次调用命名，因此从匿名 ``ref`` 起始的引用链，
无论中途经过多少具名动作都保持 ``null``\ 。CLI 在重放
中记录调用，但不提供用户处理器行为。JSON 稳定映射允许 ``null``、布尔值、有限数值、
字符串、数组和字符串键嵌套对象；非有限数值与原始 Python/Z3 对象
不是公开 JSON 值。模式的复用 ``stringMap`` 有意较宽，而当前见证发射器把
帧/运行时 ``vars`` 和调用 ``snapshot`` 的值限制为有限整数或浮点数。消费方可以
依赖模式有效性，但不能自行构造一个只满足模式上限的轨迹，就假定 Python
构造器一定接受其中每一种值。

重放字段与信任边界
---------------------

仅当 ``mismatches`` 为空时 ``replay.ok`` 为真。完整重放对象包含：

.. list-table:: 重放记录
   :header-rows: 1
   :widths: 25 28 47

   * - 路径/记录
     - 字段
     - 含义
   * - ``replay``
     - ``ok``、``runtime_trace``、``mismatches``
     - 结构化对齐结论、运行时观测和全部不匹配项。
   * - ``runtime_trace.frames[]``
     - ``index``、``state``、``terminated``、``vars``
     - 重放后的公开运行时帧；与见证帧不同，没有符号 ``state_id`` 或
       哨兵字段。
   * - ``runtime_trace.steps[]``
     - ``index``、``input_events``、``consumed_events``、
       ``unconsumed_events``、``abstract_calls``、``delta``
     - 实际运行时事件账目、仅提交 Delta 结果和记录的抽象调用。
   * - ``mismatches[]``
     - ``path``、``expected``、``actual``、``message``、``tolerance``
     - 一项比较失败。期望值/实际值是 JSON 值；容差是非负数值或 ``null``。

重放是针对已解码有界轨迹的运行时对齐判据，不是独立无界证明。因为 CLI 使用
``abstract_handlers=None``，成功也不验证任意用户抽象处理器实现。只有重放
返回带不匹配项的 ``BmcReplayResult`` 才产生退出状态 ``4``。若在结果形成前抛异常，则属于
内部失败：退出状态 ``70``、打印回溯、无半成品 JSON/人类可读报告。

模拟器可能拒绝执行已解码见证里求解器模型允许的一步：它的搜索触到结构性安全上限（例如嵌套的所有者超过 64 层），或者在
``--no-runtime-safety`` 跳过检查时，它不肯计算模零这样的表达式。这种拒绝本身就是一项不匹配：路径是 ``steps[<序号>]``\ ，
``actual`` 写着模拟器的错误类名和消息，所以报告是完整的，退出状态是 ``4``\ 。

.. _bmc-results-region-fields-zh:

含区域的模型
------------

含 ``region`` 块的模型没有唯一的当前状态，一个宏步会按书写顺序运行多个分支。结果协议用一小组\ *可选*\ 字段描述这件事。这些字段在不含区域的模型里全部不出现，所以按旧形状写的消费方照常工作；模式文件里没有一个字段被标为必需。示例使用本页旁边的模型（``region_job.fcstm``、``controller.fcstm``、``region_calls.fcstm``、``region_nested.fcstm``、``region_safety.fcstm``、``region_reentry.fcstm`` 与 ``region_plain.fcstm``），每个例子都运行真实的命令或脚本。每个查询先用 ``echo`` 写进 ``.fbmcq`` 文件，JSON 结果保留在工作目录里，供后面的脚本读取。

.. literalinclude:: /_models/region_job.fcstm
   :language: fcstm
   :caption: region_job.fcstm，下面见证示例所用的模型

下面脚本读取的五份结果先生成出来。\ ``controller.fcstm`` 是共用的控制器模型：

.. code-block:: console

   $ echo 'check reach <= 6: active("Job.Next");' > job_next.fbmcq
   $ pyfcstm bmc -i region_job.fcstm -q job_next.fbmcq --json -o job.json
   $ echo 'check cover <= 3: case("Controller.Idle::transition::Controller.Running::0");' > ctrl_case.fbmcq
   $ pyfcstm bmc -i controller.fcstm -q ctrl_case.fbmcq --json -o ctrl.json
   $ echo 'init state("Job.Run{Work: Busy}"); check reach <= 1: true;' > hot.fbmcq
   $ pyfcstm bmc -i region_job.fcstm -q hot.fbmcq --json -o hot.json
   $ echo 'check reach <= 2: called("Root.Run.B.B1.BEnter");' > calls.fbmcq
   $ pyfcstm bmc -i region_calls.fcstm -q calls.fbmcq --json -o calls.json
   $ echo 'check reach <= 2: active("Root.Busy");' > plain.fbmcq
   $ pyfcstm bmc -i region_plain.fcstm -q plain.fbmcq --json -o plain.json

.. list-table:: 只在含区域的模型里出现的字段
   :header-rows: 1
   :widths: 30 17 53

   * - 路径
     - 类型（模式）
     - 出现条件与含义
   * - ``witness.frames[].configuration``
     - 字符串，``minLength`` 为 1
     - 该帧整台机器配置的文本，例如 ``Job.Run{Prep: Wait, Work: Busy}``。冷启动的哨兵第 0 帧上没有（那时还没有配置），不含区域的模型里一律没有。
   * - ``witness.initial.configuration``
     - 字符串，``minLength`` 为 1
     - 热启动起步时的配置，等待中的区域写成 ``[init]``。冷启动与终止起点没有。
   * - ``witness.steps[].local_cases``
     - ``localCase`` 数组
     - 该步运行的情形，按执行顺序排列。不含区域的模型里没有。
   * - ``local_cases[].scope``
     - 字符串或 ``null``
     - 该情形所在的拥有者（owner）或区域的路径；在所有区域之外运行的情形为 ``null``。
   * - ``local_cases[].kind``
     - ``initial``、``transition`` 或 ``fallback``
     - 封闭集合。``fallback`` 表示状态留在原地（区域里没有移动、只执行 ``during``）。
   * - ``local_cases[].label``
     - 字符串，模式 ``^[^:]+::[^:]+::[^:]+::[0-9]+$``
     - ``source::kind::target::ordinal``。区域结束时目标是 ``__region_done__``；冷启动的源是 ``__init__``。
   * - ``witness.steps[].abstract_calls[].configuration``
     - 字符串，``minLength`` 为 1
     - 调用那一刻的整台机器（处理器作为 ``ctx.configuration`` 拿到的位置）。
   * - ``replay.runtime_trace.frames[].configuration``
     - 字符串，``minLength`` 为 1
     - 回放该步之后仿真器所在的配置。冷启动的第 0 帧是根状态，例如 ``Job``。

``case_label`` 与 ``witness.property.case_label`` 不是新字段，但含义略有变化：对含区域的模型，``case_label`` 是\ *在所有区域之外*\ 运行的那个情形（``scope`` 为 ``null`` 的情形）的标签，该步没有这样的情形时为 ``null``。下面的脚本读取 ``controller.fcstm`` 在 ``cover`` 目标 ``Controller.Idle::transition::Controller.Running::0`` 下的结果：

.. testcode::

   import json

   witness = json.load(open("ctrl.json"))["witness"]
   for step in witness["steps"]:
       print("step %d: case_label=%s" % (step["index"], step["case_label"]))
       for case in step["local_cases"]:
           print("    %s %s %s" % (case["scope"], case["kind"], case["label"]))

.. testoutput::

   step 0: case_label=__init__::initial::Controller.Idle::0
       None initial __init__::initial::Controller.Idle::0
   step 1: case_label=Controller.Idle::transition::Controller.Running::0
       None transition Controller.Idle::transition::Controller.Running::0
       Controller.Running initial Controller.Running::initial::Controller.Running.Safety.Watching::0
       Controller.Running initial Controller.Running::initial::Controller.Running.Motion.Off::0
   step 2: case_label=None
       Controller.Running.Safety transition Controller.Running.Safety.Watching::transition::__region_done__::1
       Controller.Running.Motion transition Controller.Running.Motion.Off::transition::__region_done__::0
       Controller.Running transition Controller.Running::transition::Controller.Idle::0

第 1 步里有离开 ``Idle`` 的情形（作用域为 ``null``），所以 ``case_label`` 指向它，后面按书写顺序跟着拥有者的两个 ``initial`` 情形。第 2 步只在拥有者及其区域内运行，所以 ``case_label`` 为 ``null``。对每一步都按 ``case_label`` 查找的消费方，必须处理这类步骤上的 ``null``。

``region_job.fcstm`` 六步里的 ``local_cases`` 展示书写顺序和三种类别：

.. testcode::

   import json

   witness = json.load(open("job.json"))["witness"]
   for step in witness["steps"]:
       print("step %d: case_kind=%s" % (step["index"], step["case_kind"]))
       for case in step["local_cases"]:
           print("    %s %s %s" % (case["scope"], case["kind"], case["label"]))

.. testoutput::

   step 0: case_kind=initial
       None initial __init__::initial::Job.Run::0
       Job.Run initial Job.Run::initial::Job.Run.Prep.Wait::0
       Job.Run initial Job.Run::initial::Job.Run.Work.Idle::0
   step 1: case_kind=transition
       Job.Run.Prep fallback Job.Run.Prep.Wait::fallback::Job.Run.Prep.Wait::0
       Job.Run.Work transition Job.Run.Work.Idle::transition::Job.Run.Work.Busy::0
   step 2: case_kind=fallback
       Job.Run.Prep fallback Job.Run.Prep.Wait::fallback::Job.Run.Prep.Wait::0
       Job.Run.Work fallback Job.Run.Work.Busy::fallback::Job.Run.Work.Busy::0
   step 3: case_kind=transition
       Job.Run.Prep fallback Job.Run.Prep.Wait::fallback::Job.Run.Prep.Wait::0
       Job.Run.Work transition Job.Run.Work.Busy::transition::__region_done__::0
   step 4: case_kind=transition
       Job.Run.Prep transition Job.Run.Prep.Wait::transition::Job.Run.Prep.Ready::0
   step 5: case_kind=transition
       Job.Run.Prep transition Job.Run.Prep.Ready::transition::__region_done__::0
       Job.Run transition Job.Run::transition::Job.Next::0

第 5 步的读法：``Prep`` 先完成（它写在前面），然后拥有者 ``Job.Run`` 继续前往 ``Job.Next``。``case_kind`` 属于整步：第 1 步（一个区域回退、一个区域移动）是 ``transition``，第 2 步（每个区域都回退）是 ``fallback``。

.. testcode::

   import json

   witness = json.load(open("job.json"))["witness"]
   for frame in witness["frames"]:
       print("frame %d: %s" % (frame["index"], frame.get("configuration")))

.. testoutput::

   frame 0: None
   frame 1: Job.Run{Prep: Wait, Work: Idle}
   frame 2: Job.Run{Prep: Wait, Work: Busy}
   frame 3: Job.Run{Prep: Wait, Work: Busy}
   frame 4: Job.Run{Prep: Wait, Work: [done]}
   frame 5: Job.Run{Prep: Ready, Work: [done]}
   frame 6: Job.Next

.. testcode::

   import json

   for name in ("job", "plain"):
       witness = json.load(open(name + ".json"))["witness"]
       print(name, "frame keys:", sorted(witness["frames"][1]))
       print(name, "step keys:", sorted(witness["steps"][0]))
   print("case_label of step 0:", witness["steps"][0]["case_label"])

.. testoutput::

   job frame keys: ['configuration', 'index', 'sentinel', 'state', 'state_id', 'terminated', 'vars']
   job step keys: ['abstract_calls', 'case_kind', 'case_label', 'consumed_events', 'delta', 'event_reads', 'gamma', 'index', 'input_events', 'input_reads', 'inputs', 'local_cases', 'progress', 'source_frame', 'source_state', 'target_frame', 'target_state', 'unconsumed_events']
   plain frame keys: ['index', 'sentinel', 'state', 'state_id', 'terminated', 'vars']
   plain step keys: ['abstract_calls', 'case_kind', 'case_label', 'consumed_events', 'delta', 'event_reads', 'gamma', 'index', 'input_events', 'input_reads', 'inputs', 'progress', 'source_frame', 'source_state', 'target_frame', 'target_state', 'unconsumed_events']
   case_label of step 0: __init__::initial::Root.Idle::0

``frame 0: None`` 是没有 ``configuration`` 键的冷启动哨兵（脚本对缺失的键打印 ``None``）。同一个查询在不含区域的模型上，帧的键是 ``index, sentinel, state, state_id, terminated, vars``，步的键里没有 ``local_cases``，``case_label`` 照常存在（第 0 步是 ``__init__::initial::Root.Idle::0``）：没有新增，也没有改名。

热启动会记录构造出的位置：

.. testcode::

   import json

   initial = json.load(open("hot.json"))["witness"]["initial"]
   print(initial["configuration"])
   print(initial["state"])

.. testoutput::

   Job.Run{Prep: [init], Work: Busy}
   Job.Run

``initial.state`` 是拥有者的路径，``initial.configuration`` 带有状态路径给不出的信息：每个区域的位置。

见证里的调用
~~~~~~~~~~~~

``region_calls.fcstm``\ （``check reach <= 2: called("Root.Run.B.B1.BEnter");``，第 0 步）里的每条调用记录都带有处理器本会看到的配置：

.. testcode::

   import json

   step = json.load(open("calls.json"))["witness"]["steps"][0]
   print(sorted(step["abstract_calls"][0]))
   for call in step["abstract_calls"]:
       print(call["ordinal"], call["action_name"], call["stage"], call["role"], call["state"], call["active_leaf"], call["configuration"])

.. testoutput::

   ['action_name', 'active_leaf', 'configuration', 'named_ref', 'ordinal', 'role', 'snapshot', 'stage', 'state']
   0 Root.Run.RunEnter enter state_enter Root.Run Root.Run Root.Run{A: [init], B: [init]}
   1 Root.Run.A.A1.AEnter enter state_enter Root.Run.A.A1 Root.Run.A.A1 Root.Run{A: A1, B: [init]}
   2 Root.Run.A.A1.AWork during leaf_during Root.Run.A.A1 Root.Run.A.A1 Root.Run{A: A1, B: [init]}
   3 Root.Run.B.B1.BEnter enter state_enter Root.Run.B.B1 Root.Run.B.B1 Root.Run{A: A1, B: B1}
   4 Root.Run.B.B1.BWork during leaf_during Root.Run.B.B1 Root.Run.B.B1 Root.Run{A: A1, B: B1}
   5 Root.Run.GroupTail during aspect_during_after Root.Run Root.Run Root.Run{A: A1, B: B1}

第一次调用看到两个区域都在等待；``AEnter`` 看到 ``A`` 已就位、``B`` 在等待；``BEnter`` 看到 ``B1`` 已经在配置里；整组的 ``>> during after``\ （``aspect_during_after``）把拥有者同时报告为 ``state`` 与 ``active_leaf``，因为它包住两个区域。配置文本背后的规则见 :doc:`../bmc_query/index_zh`\ 。

回放比较什么
~~~~~~~~~~~~

回放在 ``SimulationRuntime`` 里运行解码出的各步，并按帧、按步比较下列项目；任何差异都是 ``replay.mismatches`` 的一项，进程以 ``4`` 退出：

.. list-table:: 含区域的模型的回放比较
   :header-rows: 1
   :widths: 24 36 40

   * - 项目
     - 比较对象
     - 说明
   * - 每一帧的配置
     - ``witness.frames[].configuration`` 与仿真器的配置
     - 两边都按文本记录，所以差异就是文本差异。
   * - 变量
     - 帧的 ``vars`` 与仿真器的变量
     - ``active()`` 与历史的隐藏变量都是普通变量。
   * - 事件与输入
     - 已消费与未消费的事件、完整的数值输入
     - 与不含区域的模型相同。
   * - 抽象调用
     - 动作、状态、``active_leaf``、阶段、角色、调用前的变量与 ``configuration``
     - 仿真器交给处理器的是同一个状态；整组 ``>> during after`` 的统计规则见 :doc:`../bmc_query/index_zh`\ 。
   * - 提交的转换
     - 每一步提交的转换与仿真器提交的转换
     - ``local_cases`` 里的标签就靠它检查。

不一致是工具自身的缺陷，不是关于模型的结论；通过的运行的结果是 ``replay ok: True, mismatches: []``，两边各帧的配置完全相同：

.. testcode::

   import json

   replay = json.load(open("job.json"))["replay"]
   print("replay ok: %s, mismatches: %s" % (replay["ok"], replay["mismatches"]))
   print([frame["configuration"] for frame in replay["runtime_trace"]["frames"]])

.. testoutput::

   replay ok: True, mismatches: []
   ['Job', 'Job.Run{Prep: Wait, Work: Idle}', 'Job.Run{Prep: Wait, Work: Busy}', 'Job.Run{Prep: Wait, Work: Busy}', 'Job.Run{Prep: Wait, Work: [done]}', 'Job.Run{Prep: Ready, Work: [done]}', 'Job.Next']


人读报告
~~~~~~~~

人读报告在给出该步源配置与目标配置的那一行下面，为区域步的每个局部情形打印一行。局部情形的作用域写成相对于最外层拥有者的路径：拥有者自己写它的最后一个名字（``Run:``），更深的写它之下的路径（``Prep:``、``Work.Inner.X:``）。在所有区域之外运行的情形没有作用域前缀。

.. code-block:: console

   $ pyfcstm bmc -i region_job.fcstm -q job_next.fbmcq
   ...
     5: Job.Run{Prep: Ready, Work: [done]}
          -> Job.Next [transition]
          Prep: Ready -> [done] [transition]
          Run: [start] -> Job.Next [transition]
   ...
   $ echo 'check reach <= 2: active("Root.Run{Work: Inner{X: x2}}");' > nested.fbmcq
   $ pyfcstm bmc -i region_nested.fcstm -q nested.fbmcq
   ...
     1: Root.Run{Work: Inner{X: x1, Y: y1}, Aux: a1}
          -> Root.Run{Work: Inner{X: x2, Y: y1}, Aux: a1} [transition]
          Work.Inner.X: x1 -> x2 [transition]
          Work.Inner.Y: y1 -> y1 [fallback]
          Aux: a1 -> a1 [fallback]
   ...

左侧的 ``[start]`` 是拥有者的初始转换或它继续前行的起点，右侧的 ``[done]`` 是区域结束。报告里的 ``Solver:`` 耗时行不是确定的，所以上面用 ``...`` 表示它。

诊断与构建上限
~~~~~~~~~~~~~~

.. list-table:: 属于含区域模型的失败
   :header-rows: 1
   :widths: 24 28 48

   * - 失败
     - 触发条件
     - 观察到的文本（标准错误；退出状态 ``2``；标准输出为空）
   * - ``invalid_start_position``
     - ``init state(...)`` 的文本不是模型的一个位置
     - ``Failed to compile BMC query <文件>: invalid_start_position at initial.state_path: all regions are done at 'Job.Run'; a finished owner cannot be hot-started.``
   * - ``invalid_active_pattern``
     - ``active(...)`` 的文本不是模型的模式
     - ``Failed to compile BMC query <文件>: invalid_active_pattern at property.predicate: state 'Job.Run' has no region 'Zed'.``
   * - ``expression_too_deep``
     - 一个表达式嵌套超过 100 层；用 ``&&`` 连接 100 项可以接受，101 项被拒绝
     - ``Failed to compile BMC query <文件>: expression_too_deep at query: an expression nests deeper than 100 levels; split the chain of operators across several assume or check clauses.``
   * - 组重入上限
     - 同一个拥有者在一个周期内、在变化的取值上重入自己的组超过 ``max_group_reentries`` 次（默认 16）
     - ``Failed to compile BMC query <文件>: state 'Root.Owner' re-enters its own group more than 16 times inside one cycle, so the relation cannot be bounded``\ ，随后是 ``Hint: pass --max-group-reentries N to unroll deeper``
   * - 伪状态环
     - 经过伪状态的环，其动作在每一圈都会执行。含区域和不含区域的模型都可能遇到，没有任何选项能放宽它
     - ``Failed to compile BMC query <文件>: the model has a loop through pseudo states whose actions run on every pass, so the relation cannot be bounded``\ （没有 ``Hint:`` 行，因为只有修改模型才有用）

前三种失败来自下面的命令写出并读取的查询文件（100 项和 101 项的查询太长，不便手敲，用一段短脚本生成）：

.. testcode::

   from pathlib import Path

   for terms in (100, 101):
       query = "check reach <= 1: " + " && ".join(["true"] * terms) + ";\n"
       Path("deep_%d.fbmcq" % terms).write_text(query)


.. code-block:: console

   $ echo 'init state("Job.Run{Prep: [done], Work: [done]}"); check reach <= 1: true;' > bad_start.fbmcq
   $ pyfcstm bmc -i region_job.fcstm -q bad_start.fbmcq
   Error: Failed to compile BMC query bad_start.fbmcq: invalid_start_position at initial.state_path: all regions are done at 'Job.Run'; a finished owner cannot be hot-started.
   $ echo $?
   2
   $ echo 'check reach <= 1: active("Job.Run{Zed: Wait}");' > bad_pattern.fbmcq
   $ pyfcstm bmc -i region_job.fcstm -q bad_pattern.fbmcq
   Error: Failed to compile BMC query bad_pattern.fbmcq: invalid_active_pattern at property.predicate: state 'Job.Run' has no region 'Zed'.
   $ echo $?
   2
   $ pyfcstm bmc -i region_job.fcstm -q deep_100.fbmcq
   BMC reach <= 1: PROPERTY HOLDS WITHIN BOUND; WITNESS FOUND
   ...
   $ pyfcstm bmc -i region_job.fcstm -q deep_101.fbmcq
   Error: Failed to compile BMC query deep_101.fbmcq: expression_too_deep at query: an expression nests deeper than 100 levels; split the chain of operators across several assume or check clauses.
   $ echo $?
   2

组重入上限由 ``--max-group-reentries`` 控制（默认 16）。模型超过它时，在构造关系的过程中被拒绝，退出状态 ``2``\ ，并带一行指出该选项的 ``Hint:``\ 。调高上限只对在上限之内会停止重入的模型有用；这个模型永远不会停，所以更大的值同样被拒绝：

.. code-block:: console

   $ echo 'check reach <= 1: terminated();' > term.fbmcq
   $ pyfcstm bmc -i region_reentry.fcstm -q term.fbmcq
   Error: Failed to compile BMC query term.fbmcq: state 'Root.Owner' re-enters its own group more than 16 times inside one cycle, so the relation cannot be bounded
   Hint: pass --max-group-reentries N to unroll deeper
   $ echo $?
   2
   $ pyfcstm bmc -i region_reentry.fcstm -q term.fbmcq --max-group-reentries 4
   Error: Failed to compile BMC query term.fbmcq: state 'Root.Owner' re-enters its own group more than 4 times inside one cycle, so the relation cannot be bounded
   Hint: pass --max-group-reentries N to unroll deeper
   $ echo $?
   2

.. literalinclude:: region_reentry.fcstm
   :language: fcstm
   :emphasize-lines: 7

模型是 ``region_reentry.fcstm``：``Owner`` 的组在启动的那个周期就结束，``Owner -> Owner`` 在 ``n`` 增长的同时重新进入它，最多 20 次（高亮的守卫 ``n < 20``）。这个上限是精确的：回到相同取值的循环被当作循环拒绝，而不是计数；取值在变的循环被逐次展开，从不近似。通过 Python 接口，:class:`pyfcstm.bmc.BmcOptions` 接受 ``max_group_reentries``\ （正整数；``bool``、``0``、负数和字符串都被拒绝）。脚本把守卫 ``n < 20`` 换成 ``n < 3``，让组恰好经过 3 次：

.. testcode::

   from pathlib import Path

   from pyfcstm.bmc import BmcBuildError, BmcEngine, BmcOptions, build_bmc_core_formula
   from pyfcstm.model import load_state_machine_from_text

   # The same model with the guard n < 3: the group passes 3 times.
   text = Path("region_reentry.fcstm").read_text().replace("n < 20", "n < 3")
   model = load_state_machine_from_text(text)
   for limit in (3, 4):
       print("max_group_reentries=%d with a group that passes 3 times:" % limit)
       engine = BmcEngine(model, BmcOptions(max_group_reentries=limit))
       try:
           build_bmc_core_formula(engine.prepare("check reach <= 1: terminated();"))
       except BmcBuildError as err:
           print("  BmcBuildError:", err)
       else:
           print("  built")
   for value in (0, -1, True, "16"):
       try:
           BmcOptions(max_group_reentries=value)
       except BmcBuildError as err:
           print("max_group_reentries=%r: BmcBuildError: %s" % (value, err))

.. testoutput::

   max_group_reentries=3 with a group that passes 3 times:
     BmcBuildError: state 'Root.Owner' re-enters its own group more than 3 times inside one cycle, so the relation cannot be bounded; raise BmcOptions.max_group_reentries to unroll it deeper.
   max_group_reentries=4 with a group that passes 3 times:
     built
   max_group_reentries=0: BmcBuildError: max_group_reentries must be a positive integer.
   max_group_reentries=-1: BmcBuildError: max_group_reentries must be a positive integer.
   max_group_reentries=True: BmcBuildError: max_group_reentries must be a positive integer.
   max_group_reentries='16': BmcBuildError: max_group_reentries must be a positive integer.

经过 ``k`` 次的组需要至少 ``k + 1`` 的上限。默认值不属于规范化后的选项，非默认值属于。调高上限会把组展开得更深、公式更大，所以只调到模型需要的程度。

运行时安全与已知限制
~~~~~~~~~~~~~~~~~~~~

运行时安全检查覆盖任何区域在一个周期里可能运行的每个运算，包括没有被选中的候选的探测：走到死路的路径上的转换效果、被更高优先级候选挡住的续接的条件，以及续接目标的进入动作。``region_safety.fcstm`` 只在一条会走到死路的候选里除以输入；默认运行会报告它：

.. code-block:: console

   $ echo 'check reach <= 2: active("Root.Run{R: A}");' > safety.fbmcq
   $ pyfcstm bmc -i region_safety.fcstm -q safety.fbmcq
   BMC reach <= 2: RUNTIME ERROR REACHABLE WITHIN BOUND; PROPERTY NOT EVALUATED
   ...
     Runtime error: modulo_by_zero at step 1
     Runtime error location: action block transition_effect in transition Root.Run.R.C::0::INIT_STATE->J
     Model role: RUNTIME ERROR PREFIX
     Model evidence: SAT error-prefix model available.
     Replay: runtime error reproduced: operation assignment to 'x' evaluation failed: ...modulo by zero
   ...
   $ echo $?
   5
   $ pyfcstm bmc -i region_safety.fcstm -q safety.fbmcq --json -o safety.json
   $ echo $?
   5

.. testcode::

   import json

   result = json.load(open("safety.json"))["result"]["runtime_safety"]
   print(result["status"])
   print(result["error"])

.. testoutput::

   violated
   {'kind': 'modulo_by_zero', 'location': 'action block transition_effect in transition Root.Run.R.C::0::INIT_STATE->J', 'step': 1}

已知限制。这类模型的核心关系在仿真器报错的那个周期里是可满足的：走到死路的路径上的求值错误，或者被更高优先级候选挡住的续接候选里的求值错误，不是关系的错误，而仿真器会求值并失败。报告这些情形的是运行时安全检查，所以请保持它开启。使用 ``--no-runtime-safety`` 时，同一个查询会找到见证，而仿真器拒绝执行求值失败的那一步。这次拒绝是 ``steps[1]`` 处的重放不匹配，所以报告是完整的，结论不可信，退出状态是 ``4``\ ：

.. code-block:: console

   $ pyfcstm bmc -i region_safety.fcstm -q safety.fbmcq --no-runtime-safety
   BMC reach <= 2: EVIDENCE/REPLAY MISMATCH; RESULT UNTRUSTED
   ...
     Mismatch steps[1]: the simulator refused this macro-step: SimulationRuntimeExpressionError: operation assignment to 'x' evaluation failed: ...modulo by zero
   ...
   $ echo $?
   4

末尾那条仿真器消息的措辞随解释器版本（含补丁版本）而变：\ ``integer modulo by zero`` 与 ``integer division or modulo by zero`` 都会出现。

不要把那里的退出状态读成关于性质的结论：重放没有确认这份见证。不含区域的模型也有同样的两种情形，运行时安全检查同样会报告它们。

双检查与 ``response`` 原因边界
-----------------------------------

每种性质都执行一次主检查。只有公式具有非假的边界不完整观察时才执行
第二次检查；当前非平凡情形是 ``response``。所有分阶段检查共享一次完整的 ``--timeout-ms``
总预算；后续检查只能使用剩余预算，预算耗尽后不会启动新的检查。

.. list-table:: ``response`` 双检查解释
   :header-rows: 1
   :widths: 18 20 20 16 26

   * - 主检查
     - 次不完整检查
     - 结果
     - 退出状态
     - 说明
   * - SAT
     - 任意/不影响决定性
     - ``property_violated``
     - ``1`` 或重放 ``4``
     - 完整反例已经决定性质结论。
   * - UNSAT
     - UNSAT 或公式为假
     - ``property_satisfied``
     - ``0``
     - 没有完整违反，也没有未覆盖的后缀触发条件。
   * - UNSAT
     - SAT
     - ``incomplete``
     - ``3``
     - 未覆盖的触发窗口可能延伸出边界。
   * - UNSAT
     - ``unknown`` 或 ``timeout``
     - ``incomplete``
     - ``3``
     - 后缀诊断无定论。
   * - ``unknown``/``timeout``
     - 任意
     - ``unknown``/``timeout``
     - ``3``
     - 主目标自身无定论。

``response`` 反例可能来自未定义触发条件，也可能来自已定义触发条件的完整窗口内没有
响应。二者属于同一个反例目标；当前都会产生 SAT、
``property_violated``，且重放匹配时退出状态为 ``1``。``result.outcome`` 和见证轨迹
均不提供稳定、机器可读的原因判别字段。人可以结合原查询和轨迹
检查；脚本不得推断或依赖协议中不存在的原因分类。

错误分类
--------------

.. list-table:: 失败与可观测性
   :header-rows: 1
   :widths: 22 34 28 8 8

   * - 类别
     - 来源
     - 可观测契约
     - 退出状态
     - 报告
   * - Click 用法错误
     - 缺少必需选项、未知选项、非整数或非正数值
     - 标准错误上的用法/错误文本
     - ``2``
     - 无
   * - 受控模型输入
     - 主模型缺失、文件系统/权限错误、解码错误、FCSTM 文法错误、模型
       验证错误
     - 以受控模型操作开头的简洁标准错误
     - ``2``
     - 无
   * - 受控查询输入
     - FBMCQ 文件缺失、读取失败、解码失败
     - 简洁标准错误
     - ``2``
     - 无
   * - 受控 BMC 编译输入
     - 查询解析/绑定错误、不支持的查询、用户触发的定义域/编码/构造
       验证、``max_bound`` 策略拒绝
     - 标准错误上的 ``Failed to compile BMC query <文件>: ...``\ ；有选项能调高上限时带 ``Hint:`` 行
     - ``2``
     - 无
   * - 决定性负结论
     - 见证极性未找到见证，或 SAT 反例
     - 完整选定格式报告；标准错误为空
     - ``1``
     - 有
   * - 无定论结论
     - 求解器 ``unknown``/``timeout``、``response`` 边界不完整
     - 完整选定格式报告；标准错误为空
     - ``3``
     - 有
   * - 结构化重放不匹配
     - 解码成功，重放返回一项或多项不匹配
     - 完整结果、见证和重放报告
     - ``4``
     - 有
   * - 输出失败
     - 目标位置检查、临时文件创建、UTF-8 写入、刷新/同步或替换失败
     - 标准错误上的 ``Error: cannot write <路径>: ...`` 或 ``Error: Failed to write BMC output file <路径>: ...``
     - ``2``
     - 无成功报告
   * - 内部一致性失败
     - 内部 BMC 哨兵、求解不变量失败、见证解码异常、
       重放异常或其他意外异常
     - ``Error: internal error in pyfcstm ...`` 横幅和回溯；保留缺陷哨兵
     - ``70``
     - 无

识别的内部 BMC 文本哨兵是 ``internal BMC bug:``、``internal error:`` 和
``internal BMC witness consistency error``，不会被降级成用户输入错误。退出状态 ``4`` 绝不
用于异常；它只表示一个已完整构造、可检查的不匹配结果。

可复现示例
----------

示例使用本页旁边的 ``region_plain.fcstm``\ ，它的根状态是 ``Root``\ 。每个查询都用 ``echo`` 写进一个只包含所示语句的文件。

**例 1：正向见证。** 在 ``reach.fbmcq`` 中写入
``check reach <= 1: active("Root");``：

.. code-block:: console

   $ echo 'check reach <= 1: active("Root");' > reach.fbmcq
   $ pyfcstm bmc -i region_plain.fcstm -q reach.fbmcq --json -o reach.json
   $ echo $?
   0

.. testcode::

   import json

   payload = json.load(open("reach.json"))
   print(payload["exit_code"])
   print(payload["result"]["outcome"], payload["result"]["status"])
   print(payload["replay"]["ok"], payload["replay"]["mismatches"])
   print(payload["witness"]["model_role"], payload["witness"]["verdict"]["outcome"])

.. testoutput::

   0
   witness_found sat
   True []
   primary_witness witness_found

脚本只打印要紧的字段；完整载荷可通过可下载的参考模式校验。

**例 2：反例是负结论，不是 CLI 错误。** 在 ``forbid.fbmcq`` 中写入
``check forbid <= 1: active("Root");``：

.. code-block:: console

   $ echo 'check forbid <= 1: active("Root");' > forbid.fbmcq
   $ pyfcstm bmc -i region_plain.fcstm -q forbid.fbmcq --json > result.json
   $ echo $?
   1

.. testcode::

   import json

   payload = json.load(open("result.json"))
   print(payload["result"]["status"], payload["result"]["outcome"])
   print(type(payload["witness"]).__name__, type(payload["replay"]).__name__)

.. testoutput::

   sat property_violated
   dict dict

``result.json`` 完整存在：``status`` 为 ``sat``，``outcome`` 为
``property_violated``，见证/重放都是对象；标准错误为空。

**例 3：** ``response``\ 边界不完整。在 ``response.fbmcq`` 中写入
``check response <= 1: trigger true -> within 2 false;``：

.. code-block:: console

   $ echo 'check response <= 1: trigger true -> within 2 false;' > response.fbmcq
   $ pyfcstm bmc -i region_plain.fcstm -q response.fbmcq --json -o response.json
   $ echo $?
   3

.. testcode::

   import json

   payload = json.load(open("response.json"))
   result = payload["result"]
   print(result["status"], result["incomplete_status"], result["outcome"], payload["exit_code"])
   print(payload["witness"]["model_role"])

.. testoutput::

   unsat sat incomplete 3
   incomplete_suffix

标准输出和标准错误均为空；``response.json`` 的主 ``status: unsat``、
``incomplete_status: sat``、``outcome: incomplete``，且 ``exit_code: 3``。
由于后缀模型可用，``witness`` 和 ``replay`` 是带有
``model_role: incomplete_suffix`` 的角色感知对象；它们只描述可执行前缀，不会把脱离的
结果提升为性质结论。如需确定边界，应增大查询边界。

**例 4：策略拒绝只写标准错误，并保留输出文件。** 在 ``large.fbmcq`` 中写入
``check reach <= 2: active("Root");``，并假设 ``result.json`` 已存在：

.. code-block:: console

   $ echo 'check reach <= 2: active("Root");' > large.fbmcq
   $ cp result.json before.json
   $ pyfcstm bmc -i region_plain.fcstm -q large.fbmcq --max-bound 1 \
       --json -o result.json
   Error: Failed to compile BMC query large.fbmcq: max_bound policy rejected query_bound=2 with max_bound=1.
   $ echo $?
   2
   $ cmp result.json before.json && echo "result.json is unchanged"
   result.json is unchanged

命令退出 ``2``，不输出 JSON，并保持旧 ``result.json`` 不变。``-o`` 的父目录不存在时
同样失败，不会自动创建目录。

模式下载与消费方检查
--------------------

:download:`下载规范的 BMC JSON Schema
<bmc_cli.schema.json>`。

这个模式是参考资料，不是运行时依赖。Sphinx 通过上面的下载链接发布它；不要根据
当前页面的渲染后网址推测模式网址。它有意不放入 ``pyfcstm`` wheel、源码发行包或
独立可执行文件。需要结构校验的消费方应下载或随自己的集成固定保存这份参考模式，
再读取本地副本：

.. code-block:: python

   import json
   from pathlib import Path

   schema = json.loads(
       Path("bmc_cli.schema.json").read_text(encoding="utf-8")
   )

使用 ``jsonschema`` 时，先把模式自身按 Draft 2020-12 校验，再校验完整矩阵中各个有
报告分支的代表性封装。tools-only BMC 文档检查负责校验该资料，并拒绝
``pyfcstm/entry`` 下重新出现副本。模式的 ``$id`` 是标识符；消费方在校验时不应依赖
联网获取它。

消费方规则
----------

* 先按进程退出状态和 JSON 报告是否存在分支。仅凭退出状态 ``1`` 无法区分负结论与
  仅标准错误失败。
* JSON 存在时，验证 ``payload.exit_code`` 等于进程退出状态。
* 使用 ``result.outcome`` 和 ``result.polarity``；绝不能把 SAT 当作通用成功。
* 退出状态 ``3`` 是一个进程类别，但在调整超时或边界前，要区分 ``timeout``、``unknown``、
  可行性失败、场景不可行和 ``response`` 不完整。无定论的 response 结果仍可能包含
  suffix 模型。
* 退出状态 ``4`` 是可检查的信任失败；不要与异常或性质反例混淆。
* 不要解析人类可读表格、依赖实时耗时、期待原始模型/公式、推断 ``response``
  原因，也不要假设重放能证明已解码有界轨迹之外的行为。

.. _sec-bmc-cone-measurements-zh:

切片性能实测
------------

采用默认事件策略解码结果时，切片求解会复用返回前已经验证的完整见证。
每次解码返回独立副本；显式指定事件策略时重新解码。CLI 仍对输出见证执行普通的
运行时重放。复用同时覆盖主见证与 response 不完整后缀，不改变 JSON 契约。

首轮 `五臂基准报告 <https://github.com/HansBug/pyfcstm/blob/7f8c88d3/benchmarks/bmc/solving/outputs/runs/2db089114bb5/report.md>`_ 绑定干净提交 ``2db08911``，在 Linux x86_64、
CPython 3.10.1、Z3 4.15.4 上完成 1,275 个样本。51 条查询中 32 条实际切片、
19 条未切片；H0 全部通过，325 个 SAT 见证重放成功，零失败、零切片回退。

.. list-table:: 切片与同提交 default 臂对比
   :header-rows: 1

   * - 指标
     - default
     - 切片
     - 结论
   * - 可切子集公式 DAG p50
     - 2,399 节点
     - 2,253 节点
     - 缩减 6.09%，未达到 20% 门槛
   * - 可切子集求解 p50
     - 15.650 ms
     - 15.528 ms
     - 改善 0.78%，通过不退化超过 5% 的门槛
   * - 不可切子集构建＋求解 p50
     - 263.482 ms
     - 262.975 ms
     - 改善 0.19%，通过开销增长不超过 5% 的门槛

T3 未达标，因此默认仍关闭。这里沿用 runner 的离散 p50：排序后取零基下标
``round(0.5 * (n - 1))``，32 条查询取第 17 个值。每条查询先统计五次采样的
p50，再按实际切片分组汇总。

总体接近持平不代表单例没有退化。最大求解退化为
``codex_traffic_emergency_priority/invariant``：10.178 → 23.586 ms，增长
131.73%。开启切片会增加原始运行时验证与见证回填成本；可切且有见证的查询中，
对外解码重放 p50 从 11.650 增至 17.184 ms。选择开关时应测量自己的模型与完整
调用路径。关闭时结果 JSON 不增加切片字段；选项对象
``BmcOptions.to_canonical()`` 新增 ``cone_slicing=False`` 键。

后续 `六臂正式 run <https://github.com/HansBug/pyfcstm/blob/4d9bd08f/benchmarks/bmc/solving/outputs/runs/9e68e7458e79/report.md>`_
绑定干净实现提交 ``9e68e745``，并把首轮切片实现纳入同轮对照。
1,530 个样本 H0 全通过，390 个 SAT 见证重放成功，零失败、零回退。
见证复用没有改变 DAG 大小。T3 仍未达标：可切子集 DAG p50 仅缩减 6.09%；
求解 p50 增长 4.47%，在 5% 限制内；未切子集构建＋求解 p50 增长 6.87%，
超过 5% 门槛。切片仍默认关闭。

.. list-table:: 从模型加载到最终回放的 API 时间，按查询 p50 汇总
   :header-rows: 1

   * - 分组
     - default
     - 首轮切片
     - 见证复用
   * - 全部 51 条查询
     - 431.160 ms
     - 433.596 ms
     - 430.809 ms
   * - 13 条 SAT 查询
     - 585.459 ms
     - 617.659 ms
     - 617.733 ms
   * - 38 条 UNSAT 查询
     - 388.716 ms
     - 390.939 ms
     - 411.468 ms
   * - 6 条实际切片的 SAT 查询
     - 322.510 ms
     - 287.274 ms
     - 276.408 ms

这里的 API 时间不含调用前导入、解释器启动及 JSON 报告序列化。实际切片的 SAT
查询中，对外解码回放 p50 相对首轮实现从 16.997 降到 4.415 ms，但完整 API p50
仅改善 3.78%，全部查询汇总仅改善 0.64%。内部回填验证与独立输出回放仍保留。
相对 default 的最差求解退化仍是 traffic invariant：10.331 → 24.089 ms，增长
133.18%，但其完整 API 时间由 1,254.490 降至 1,155.686 ms。大模型仍由构造成本
主导，例如 VTOL reach 构造约 26,869 ms，求解约 126 ms。

完整 API 最大退化发生在未切片查询 ``claude_vtol_mission_supervision/reach``：
相对 default 增长 5.85%，相对首轮切片增长 5.25%；它也决定了未切子集计时中位数。
一次 `90 样本诊断复测 <https://github.com/HansBug/pyfcstm/blob/4d9bd08f/benchmarks/bmc/solving/outputs/runs/9e68e7458e79-unsliced-control/report.md>`_
未复现该幅度：相对 default，构建＋求解增长 0.42%，完整 API 增长 0.89%。
此路径不会进入见证复用，构造代码也未因复用而改变。这支持计时波动的解释，但没有
证明具体环境原因，更不能覆盖正式 run 的门槛失败结果。

独立的 `完整 API／CLI profiling <https://github.com/HansBug/pyfcstm/blob/4d9bd08f/benchmarks/bmc/solving/outputs/witness_profiles/9e68e7458e79/report.md>`_
计入报告序列化，并将带插桩的阶段诊断与无插桩计时分开。实际切片 SAT 调用从两次
解码、三次回放降到一次解码、两次回放。本组开启切片的 SAT CLI 完整调用变化介于
改善 3.97% 与退化 1.31% 之间，未改路径的对照也有波动。复用为每个结果保留一份
完整轨迹，并向调用方返回副本。这些数据证实重复工作减少，不代表普遍提速；
是否开启应测量自己的模型及完整调用路径。
