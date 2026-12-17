FCSTM 仿真首次运行
==================

本页是 FCSTM 仿真器的短教程入口。它只保留最少概念、一段可复现批处理命令，以及后续应该阅读的任务指南或执行语义解释。

完成第一个模型后，如果想在 Python 中反复运行它，可以继续阅读 :doc:`../compiled_simulation/index_zh`。

仿真器检查什么
--------------

仿真器直接执行解析后的模型，适合在生成目标语言代码前检查行为。在一次仿真中：

* **叶状态** 可以成为当前可停止状态；
* **复合状态** 包含子状态，并通过初始转换选择子状态；
* **伪状态** 是自动路由状态，不是普通停止点；
* ``enter``、``during``、``exit`` 等生命周期动作会更新变量，转换负责移动当前状态。

完整执行顺序见 :doc:`../../explanations/execution_semantics/index_zh`。具体命令任务见
:doc:`../../how_to/simulation/index_zh`。精确命令、导出和 Python 应用程序接口事实见
:doc:`../../reference/simulation/index_zh`。

运行一段批处理转录
------------------

批处理模式和交互命令行使用同一套命令处理器。命令用分号分隔，所以一段短转录就能检查初始进入、可用事件、事件驱动转换、当前状态显示和历史输出：

模型是 ``example1_basic.full.fcstm``\ 。把 :download:`example1_basic.full.fcstm <example1_basic.full.fcstm>` 下载到一个空目录，就能在那里运行下面的命令。

.. literalinclude:: example1_basic.full.fcstm
   :language: fcstm
   :caption: ``example1_basic.full.fcstm``

.. code-block:: console

   $ pyfcstm simulate -i example1_basic.full.fcstm --no-color \
     -e "cycle; events; cycle Go; current; cycle; history 3"
   ────────────────────────────────────────────────────────────
   >>> cycle
   ────────────────────────────────────────────────────────────
   Cycle: 1
   Current State: Root.A
   Variables:
     counter = 1

   ────────────────────────────────────────────────────────────
   >>> events
   ────────────────────────────────────────────────────────────
   Available Events:
     • Go (Root.A.Go)

   ────────────────────────────────────────────────────────────
   >>> cycle Go
   ────────────────────────────────────────────────────────────
   Cycle: 2
   Current State: Root.B
   Variables:
     counter = 11

   ────────────────────────────────────────────────────────────
   >>> current
   ────────────────────────────────────────────────────────────
   Cycle: 2
   Current State: Root.B
   Variables:
     counter = 11

   ────────────────────────────────────────────────────────────
   >>> cycle
   ────────────────────────────────────────────────────────────
   Cycle: 3
   Current State: Root.B
   Variables:
     counter = 21

   ────────────────────────────────────────────────────────────
   >>> history 3
   ────────────────────────────────────────────────────────────
    Cycle  State   Delta  counter
   -------------------------------
      1    Root.A  False     1
      2    Root.B  False    11
      3    Root.B  False    21

第一次 ``cycle`` 会把机器初始化到 ``Root.A``\ ，``A`` 的 ``during`` 已经执行了一次，所以 ``counter`` 为 1。``events`` 随后显示当前状态可用的
``Go`` 事件。执行 ``cycle Go`` 后，当前状态变为 ``Root.B``\ ；之后不带事件的 ``cycle`` 仍停在 ``Root.B``\ ，短 ``history`` 表展示三次已记录周期。

尝试 Python 运行时循环
----------------------

如果要在 Python 测试或工具中嵌入 pyfcstm，运行时应用程序接口的路径也是一样的：解析 DSL、构建状态机模型、创建
``SimulationRuntime``，然后调用 ``cycle()``。每次调用都会返回循环结果（``CycleResult``）：兼容旧行为的
``value`` 当前为 ``None``，而 ``input_events``、``consumed_events`` 和 ``unconsumed_events`` 会说明本周期提供、使用和未使用的规范事件路径。

.. testcode::

   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import SimulationRuntime

   machine = load_state_machine_from_text("""
   def int counter = 0;

   state System {
       [*] -> Idle;

       state Idle {
           during {
               counter = counter + 1;
           }
       }

       state Active {
           during {
               counter = counter + 10;
           }
       }

       Idle -> Active : if [counter >= 5];
       Active -> Idle : if [counter >= 50];
   }
   """)

   runtime = SimulationRuntime(machine)
   print("Initial: state=%s, counter=%d" % (".".join(runtime.current_state.path), runtime.vars["counter"]))
   for i in range(1, 8):
       runtime.cycle()
       print("Cycle %d: state=%s, counter=%d" % (i, ".".join(runtime.current_state.path), runtime.vars["counter"]))

.. testoutput::

   Initial: state=System, counter=0
   Cycle 1: state=System.Idle, counter=1
   Cycle 2: state=System.Idle, counter=2
   Cycle 3: state=System.Idle, counter=3
   Cycle 4: state=System.Idle, counter=4
   Cycle 5: state=System.Idle, counter=5
   Cycle 6: state=System.Active, counter=15
   Cycle 7: state=System.Active, counter=25

这个例子只打印状态和变量。如果需要精确的 ``CycleResult`` 字段、事件输入形式、导出格式或公开运行时异常，请查
:doc:`../../reference/simulation/index_zh`。

旧主题去向
----------

旧版仿真指南把教程、任务指南和解释材料混在一个大页里。主要主题现在归位如下：

.. list-table:: 仿真主题去向
   :header-rows: 1

   * - 旧主题
     - 新位置
   * - Python 应用程序接口循环和事件注入
     - :doc:`../../how_to/simulation/index_zh`
   * - 批处理、交互命令行命令、``export`` 和输出格式
     - :doc:`../../how_to/simulation/index_zh`
   * - 热启动任务用法
     - :doc:`../../how_to/simulation/index_zh`
   * - 抽象处理器
     - :doc:`../../how_to/simulation/index_zh`
   * - 配置设置和命令行事实
     - :doc:`../../reference/simulation/index_zh`
   * - 测试、调试和最佳实践说明
     - :doc:`../../how_to/simulation/index_zh`
   * - 业务示例和长语义演练
     - :doc:`../../explanations/execution_semantics/index_zh`
   * - 执行顺序、复合状态进入、切面动作和伪状态
     - :doc:`../../explanations/execution_semantics/index_zh`
   * - 示例使用的 DSL 语法
     - :doc:`../../reference/dsl/index_zh`
   * - DSL 语义背景
     - :doc:`../../explanations/dsl_semantics/index_zh`

自定义数值输入生成器
--------------------

模型需要逐拍读取环境值时，可参照 :doc:`../../reference/simulation/inputs_zh` 的构造和
基类扩展示例，了解显式覆盖、相关输入向量以及采样失败时的推进契约。

下一步
------

* :doc:`/tutorials/regions/index_zh` 运行一个含有序并行区域的模型，并展示区域的书写顺序会改变一个周期的结果。
