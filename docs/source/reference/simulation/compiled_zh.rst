编译仿真参考
============

编译仿真（compiled simulation）通过工厂（factory）创建实例并回放用例（case）。

本页的类型都从 ``pyfcstm.simulate`` 导入。
参阅 :doc:`完整教程 </tutorials/compiled_simulation/index_zh>` 和 :doc:`运行原理 </explanations/compiled_simulation/index_zh>`。
普通单步、反馈循环、连续回放和独立用例的示例见 :doc:`../../how_to/simulation/compiled_zh`。

公共运行时接口
--------------

``SimulationRuntimeBase`` 是两个运行时的共同抽象基类。
抽象方法 ``cycle(events=None, *, trace=False, inputs=None, diagnostics=False)``
返回 ``CycleResult``。基类还声明了调用方可以读取的公共属性，包括
``state_machine``、``configuration``、``current_state``、``vars``、
``control_variables``、``outputs``、``parameters``、``last_inputs``、
``cycle_count``、``is_ended``、``is_error_state``、``error_info``、
``input_source_error`` 和 ``capabilities``。

.. list-table:: 运行时选择
   :header-rows: 1
   :widths: 34 33 33

   * - 操作
     - ``SimulationRuntime``
     - ``CompiledSimulationRuntime``
   * - 普通单步、有序多事件、事件短名、输入源和历史
     - 支持
     - 支持
   * - Python 抽象处理器、完整轨迹、候选决策诊断
     - 支持
     - 在采样前抛出 ``UnsupportedSimulationFeature``
   * - 绑定标量和连续回放
     - 不提供
     - 查询 ``runtime.capabilities`` 中的 ``"bind_step"`` 与 ``"run_many"``
   * - 独立用例
     - 每条用例创建独立运行时
     - 调用 ``factory.run_cases``

命令行仍然使用 ``SimulationRuntime``。编译工厂构建失败会明确报错，不会自动切换执行方式。
编译仿真由内置 C 模板负责迁移选择、有序并行区域、Delta、终止、算术和出错处理。
生成的动态库会直接在 Python 进程中执行。请只使用可信的模型、编译参数、启动器和工具链文件。

C 模板比较有符号 64 位整数与双精度浮点数时，保留整数的低位。
例如，\ ``int`` 输入值 ``9007199254740993`` 大于 ``9007199254740992.0``\ 。
编译仿真各执行方式中的守卫和动作都遵循这一规则。如果先把输入写入 ``float`` 变量，
比较前就可能已丢失最低位。请确保乘积、幂等整数中间结果也在有符号 64 位范围内。
详见 :doc:`原生目标限制 <../builtin_templates/index_zh>` 和
`整数范围 <https://github.com/HansBug/pyfcstm/issues/254>`_。

工厂、编译器和缓存
------------------

``CompiledSimulationFactory(model, *, compiler="auto", cache_dir=None)``
保存已解析的模型和构建请求。工厂使用期间请保持模型不变。
``prepare()`` 返回工厂自身。进入上下文、调用 ``create``、``pack_steps``、
``pack_cases`` 或 ``run_cases`` 时也会自动准备。同一工厂只加载一次模型。

.. list-table:: 编译器选择
   :header-rows: 1
   :widths: 30 70

   * - 请求
     - 行为
   * - ``"auto"``
     - CMake 优先遵从指定的工具链或 ``CC``。没有显式指定时，先探测默认系统编译器，
       再尝试可用的 Clang。两者都无法生成可用动态库时，选择已安装的 ``ziglang``。
   * - ``"system"``
     - 只使用系统探测路径，关闭 pip Zig 兜底。
   * - ``"zig"``
     - 直接使用通过 pip 安装的 Zig。
   * - 程序名、路径或命令参数序列
     - 使用指定的驱动程序和固定参数。显式选择失败或模型构建失败时直接报错。
       编译器需要能为当前 Python 解释器生成兼容的动态库。
   * - ``CompilerSpec(...)``
     - 可以指定额外参数、编译启动器、环境变量或 CMake 工具链文件。

下面是几种独立的配置示例。请按实际安装位置和编译器调整。

.. code-block:: python

   from pathlib import Path
   from pyfcstm.simulate import CompilerSpec

   gcc = CompilerSpec(Path("/opt/gcc/bin/gcc"), compile_options=("-O2",))
   clang = CompilerSpec("clang", launcher=("ccache",), env={"CC": None})
   driver = CompilerSpec(("/opt/zig/zig", "cc"))
   sdk = CompilerSpec(toolchain_file="host.cmake", env={"CC": None})

将配置传给工厂的 ``compiler`` 参数。``launcher``、``compile_options`` 和
``link_options`` 按参数分别传入序列。编译和链接参数保留原始顺序与重复选项。
驱动的固定参数含空格或分号时，请使用包装程序。
``env`` 覆盖构建子进程的环境，值为 ``None`` 时移除该变量。
传入工具链文件时使用自动模式，并清除冲突的 ``CC``。
编译结果必须可以由当前解释器加载。工厂不会联网下载或安装编译器。

``pyfcstm[native]`` 提供版本匹配的 ``pyfcstm-native`` CPython 扩展、CMake 和 Ninja。
``pyfcstm[compiled]`` 额外提供 ``ziglang``。
主包版本为 ``V`` 时，两者均要求 ``pyfcstm-native==V``。驱动自身没有 Python 包依赖。
准备阶段发现二进制版本缺失或不一致时，会抛出阶段为 ``load`` 的 ``CompiledSimulationBuildError``。
替换扩展后需要重启解释器。

驱动面向启用全局解释器锁的标准 CPython。发布流程通过
`cibuildwheel <https://cibuildwheel.pypa.io/>`_ 从同一份源码包构建。
每个 wheel 安装后都要编译实际模型并运行反馈与回放测试。

.. list-table:: 驱动的 wheel 构建目标
   :header-rows: 1
   :widths: 20 52 28

   * - 操作系统
     - CPU
     - CPython
   * - Linux
     - x86-64, i686, AArch64
     - 3.7–3.14
   * - Linux
     - ARMv7
     - 3.9–3.14
   * - Windows
     - x64, x86
     - 3.7–3.14
   * - Windows
     - ARM64
     - 3.9–3.14
   * - macOS
     - Intel
     - 3.7–3.14
   * - macOS
     - Apple Silicon
     - 3.8–3.14

Linux 同时构建 ``manylinux`` 和 ``musllinux_1_2``。x86 和 AArch64 的 glibc
基线为 2.17，ARMv7 为 2.31。glibc x86-64、glibc AArch64（3.8 起）、
Windows x64、两种 macOS 还要经过全套依赖的离线安装与公共 API 验证。
Linux ARMv7 作业通过 QEMU 运行驱动测试。

部署前请核对全部依赖。例如，Windows ARM64 原生 Python 和 Alpine Linux
可能还需要自行从源码构建相应版本的 Z3。驱动 wheel 只包含扩展本身。
本原生矩阵不包含自由线程 CPython、PyPy 或 Windows 7。

默认本地缓存位于 ``~/.cache/pyfcstm/simulation``。目录应由自己控制、可写且允许加载动态库。
POSIX 下目录所有者必须是当前用户，组和其他用户不可写。Windows 下请设置私有访问权限。
缓存复用会检查生成的源码、模型布局、私有二进制接口、构建请求、工具和 CMake 跟踪的输入。
工具链文件配置编译或链接启动器时，缓存会跟踪实际程序和文件参数。
强制包含的头文件与响应文件还可能引入间接依赖。检测到这类选项时，新工厂会重新构建。
复用已打开的工厂可以省去渲染。新工厂仍会渲染并在加载前核对缓存文件。
如果自定义包装程序或开发工具使用了构建系统看不到的外部文件，修改这些文件后请换一个新的 ``cache_dir``。
删除缓存前先关闭使用它的对象，尤其是 Windows 上仍被占用的动态库。

Windows 上的编译工具在探测编译器时可能超出路径长度限制。
当 ``cache_dir`` 下的工具链目录路径超过 128 个 UTF-16 代码单元时，
工厂会改用私有临时目录构建。动态库和索引仍保存在指定缓存中。
重新打开同一模型可以直接命中缓存，换成新模型则需要重新配置 CMake。
经常更换模型时，建议使用较短的缓存路径，并将 Windows 临时目录也设在较短的路径下。

准备前或关闭后，``factory.build_info`` 为 ``None``。准备后可以查看缓存结果
（``miss``、``disk`` 或 ``memory``）、``render_seconds`` 和 ``load_seconds``。
其中的 ``library`` 提供实际编译器、参数、版本、选择来源、目标、动态库路径、
``configure_seconds`` 和 ``build_seconds``。磁盘和内存命中时，配置与构建耗时均为零。
``CompiledSimulationBuildError`` 包含 ``stage``、``compiler`` 和限制长度的 ``log``。
排障时可先查看失败阶段，对外分享日志前请移除敏感路径和参数。

运行中的实例
------------

``factory.create(abstract_error_mode="raise", history_size=None, initial_state=None, initial_vars=None, parameters=None, input_source=None)``
创建独立实例。冷启动可以只覆盖部分初值。热启动需要提供全部持久变量和参数，
使用同一模型的状态对象、状态路径或配置。声明的每个输入都需要按 :doc:`inputs_zh` 在构造时绑定。
``history_size=None`` 保留全部普通单步历史，正整数限制条数，设为零时关闭历史并清空已有记录。
编译实例对外提供的变量映射是只读快照。

* ``cycle`` 可以覆盖当拍输入，仍会采样和推进原输入源。
  如果输入源推进失败，实例保留上次提交的状态，并记录 ``input_source_error``。
  需要新建实例才能继续。模型表达式错误沿用仿真异常。
* ``bind_step`` 和 ``run_many`` 要求关闭历史，且模型无输入或直接用数值常量绑定输入源。
  即便是常量输入模式对象，也有自己的采样生命周期。零输入模型绑定了集成输入源时也需使用普通单步。
  重新开启历史会禁用已有的绑定。
* ``runtime.bind_step(observe, *, inputs=None, event_choices=())`` 返回接收单个元组的函数。
  选择一个持久变量或输出。默认按声明顺序传输入，显式指定顺序时必须恰好包含每个输入一次。
  整数列使用内置 ``int``，浮点列使用有限的内置 ``float`` 或 ``int``，不接受布尔值。
  事件表非空时，在元组末尾追加从 0 开始的事件编号，``-1`` 表示无事件。
  表中事件不可重复。模型终止后继续调用只返回最后的值，不再增加拍数。
* ``runtime.run_many(steps, *, observe=(), record="last", transitions=False)``
  从当前实例继续执行并返回一份 ``RunResult``。遇到首个模型错误或终止时停止。
  可用 ``factory.pack_steps(steps)`` 得到可复用的 ``PackedSteps``。
  中断后查看 ``cycle_count`` 可以确定已提交的长度。
  打包期间，输入生成器可以读取上次提交的快照。整段输入会在执行前打包。
  如果每拍输入都依赖上一拍的结果，请用逐拍绑定。
* 并发运行时每条执行路径使用独立实例。工厂与实例都支持上下文管理和重复调用 ``close()``。
  关闭工厂后不能通过它启动新工作，已有实例仍持有动态库。关闭实例后它的绑定失效。

在绑定调用中传入事件
----------------------

设置非空事件表后，每一行都要多传一个整数。这里的 ``0`` 指向事件表第一项 ``Count.Start``，
``-1`` 表示不触发事件。即使这一拍没有事件，也不能省去最后一列。

.. testcode::

   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import CompiledSimulationFactory

   model = load_state_machine_from_text("""
       input int add;
       output int total = 0;
       state Count {
           event Start;
           [*] -> Idle;
           state Idle;
           state On { during { total = total + add; } }
           Idle -> On : /Start;
       }
   """)
   with CompiledSimulationFactory(model) as factory:
       with factory.create(input_source={"add": 0}, history_size=0) as live:
           step = live.bind_step("total", event_choices=("Count.Start",))
           print(step((2, -1)), step((5, 0)), step((3, -1)))

.. testoutput::

   0 5 8

第一拍进入 ``Idle``，输入 2 没有累加。第二拍收到启动事件，进入 ``On`` 并立即加 5。
第三拍不带事件，继续加 3。若一拍需要多个有序事件，请改用 ``cycle`` 或 ``SimulationStep``。

事件表接受完整路径或当前模型的事件对象。上面的表只有一项。``step((3,))`` 缺少事件编号，
``step((3, 1))`` 选择了不存在的第二项，两者都会抛出 ``ValueError``。
``step((3, True))`` 用布尔值作为编号，会抛出 ``TypeError``。这三种错误都让计数停留在第三拍。
在同一个上下文中改用 ``step((3, -1))`` 重试，第四拍得到 11。
如果模型没有可供观测的持久变量，``capabilities`` 中就没有 ``bind_step``。

独立用例和观测
--------------

``factory.run_cases(cases, *, observe=(), record="last", transitions=False, on_error="continue")``
按输入顺序执行独立用例。调用方负责提供具体输入，仿真器不内置用例生成器或性质判定器。

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - 类型
     - 契约
   * - ``SimulationStep(inputs, events=())``
     - 完整输入映射和有序事件。事件可以重复，使用规范全路径或属于该模型的事件对象。
       单独的映射表示无事件的一行，无输入时可以写 ``{}``。
   * - ``SimulationCase(steps, *, prefix=(), initial_state=None, initial_vars=None, parameters=None)``
     - 独立启动的初始条件、前缀和测试段。只提供行序列时，按默认值冷启动且无前缀。
   * - ``PackedCases``
     - ``factory.pack_cases(cases)`` 校验整批用例并创建模型专用缓冲区。
       ``packed.case(i)`` 取回具体用例，可通过 ``case.to_dict()`` 和
       ``SimulationCase.from_dict(data)`` 保存及重建。
   * - ``BatchResult``
     - 支持长度查询、索引、切片、迭代和 ``first_error`` 的只读序列。
       索引时才构造对应的结果对象。空批次长度为零，工厂关闭后结果仍可读。

``observe`` 是互不重复的持久变量名序列，例如 ``("reading",)``。
每份 ``RunResult`` 提供以下字段。

* ``status`` 取值为 ``completed``、``ended``、``error`` 或 ``not_run``。
  最后一种表示前例出错并且设置了 ``on_error="stop"``，当前用例尚未启动。
  默认会重新初始化并继续下一条用例。
* ``prefix_committed`` 和 ``committed`` 分别统计前缀和测试段的已提交拍数。
  Delta 与终止拍都算一拍。前缀已终止时，测试段提交数为零。
* ``last`` 保存选定变量最后提交的值。空序列返回启动时的值。
  初始化失败或未启动时为 ``None``。``record="steps"`` 还提供只读的测试段逐拍列
  ``columns`` 和 ``delta_flags``。
* ``transitions=True`` 增加按拍排列的 ``prefix_transitions`` 和 ``transitions``。
  每个 ``CommittedTransition`` 包含当前模型对应的 ``transition_id``，
  以及可选的 ``event_id`` 和事件路径 ``event``。
* ``error`` 为 ``None`` 或 ``RunError``。错误包含 ``case_index``、``phase``、
  ``step_index``、``kind`` 和 ``message``。索引从零开始。
  阶段为 ``init``、``prefix`` 或 ``steps``。初始化失败没有拍号。连续回放没有用例编号。

无效的具体输入行会在执行前抛出 ``BatchInputError``，可以查看其中的用例编号、阶段和拍号。
无效的观测配置也可能抛出 ``ValueError``。内存不足、中断及构建失败会单独抛出。

验证失败的定位与修复
----------------------

以下反例故意在第二行遗漏 ``add``。连续回放没有用例编号。即使首行合法，
整段验证失败时也不会推进实例。补全输入后可在原实例上重新执行。

.. testcode::

   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import BatchInputError, CompiledSimulationFactory

   model = load_state_machine_from_text("""
       input int add;
       output int total = 0;
       state Count {
           [*] -> On;
           state On { during { total = total + add; } }
       }
   """)
   with CompiledSimulationFactory(model) as factory:
       with factory.create(input_source={"add": 0}, history_size=0) as live:
           try:
               live.run_many([{"add": 2}, {}])
           except BatchInputError as error:
               # The second row of run_many omits the required input.
               print(error.case_index, error.phase, error.step_index, live.cycle_count)
           fixed = live.run_many([{"add": 2}, {"add": 3}], observe=("total",))
           print(fixed.status, fixed.committed, fixed.last["total"])

.. testoutput::

   None steps 1 0
   completed 2 5

与此不同，:doc:`流量计 </tutorials/compiled_simulation/index_zh>` 的除零发生在执行中，
先前成功的拍仍已提交。:doc:`水箱示例 </how_to/simulation/random_cases_zh>`
还展示了运行成功但不符合应用预期的情况。
