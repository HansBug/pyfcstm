用编译仿真定位并重放一条失败用例
====================================

流量计用固定体积除以采样间隔。我们先逐拍操作它，再检查三组相互独立的输入，
最后单独重放其中一组除零的用例。整个过程只需要编译一次模型。

编译仿真（compiled simulation）需要配套的驱动（driver）。请选择已提供该扩展的版本。已有 C 编译器和对应开发环境时，
安装 ``pyfcstm[native]`` 即可。若希望一起安装 Zig，可以执行下面的命令。
从仓库源码安装或某些平台缺少预构建包（wheel）时，参阅
:doc:`安装与排障 </how_to/simulation/compiled_zh>`。

.. code-block:: bash

   python -m pip install "pyfcstm[compiled]"

先用一个文件跑通第一拍
------------------------

把下面的脚本保存为 ``count.py``，运行 ``python count.py``。工厂（factory）准备可复用的模型代码，
实例（instance）保存这次仿真的状态。准备时会加载本机代码，只对可信模型执行这一步。

.. testcode::

   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import CompiledSimulationFactory

   model = load_state_machine_from_text("""
       input int add;
       output int total = 0;
       state Count {
           [*] -> On;
           state On { during { total = total + add; } }
       }
   """)
   with CompiledSimulationFactory(model) as factory:
       with factory.create(input_source={"add": 2}) as live:
           live.cycle()
           print(live.cycle_count, live.configuration, live.outputs["total"])

.. testoutput::

   1 Count.On 2

第一拍就进入 ``Count.On`` 并执行 ``during``。在同一实例上再调用一次 ``live.cycle()``，
总数会从 2 变成 4。重新调用 ``factory.create`` 并传入相同的输入源，新实例的第一拍仍得到 2。
如果准备失败，先按 :doc:`安装与排障 </how_to/simulation/compiled_zh>` 检查版本与编译器。

换成带事件的流量计
--------------------

把 :download:`meter.fcstm` 和 :download:`measure.py` 保存到同一目录。
执行 ``python measure.py`` 后，可以对照下面四行输出阅读代码。

.. code-block:: console

   $ python measure.py
   live 6 [2.0, 12.0]
   cases ['completed', 'error', 'completed']
   division_by_zero 1 steps 1
   replay [4.0]

下文分段展示同一份脚本。需要批量生成输入时，可直接转到 :doc:`/how_to/simulation/random_cases_zh`。

先跑两拍，确认启动过程
----------------------

.. literalinclude:: meter.fcstm
   :language: text

第一拍进入 ``Meter.Idle``。第二拍传入根状态声明的事件，进入
``Meter.Running``，算出 12 / 2。两个仿真器都可以传给下面的
``start`` 函数。除了检查数值，还要看状态路径和实际消费的事件，
这样即使数值碰巧相同，也能及时发现漏掉了启动步骤。

.. literalinclude:: measure.py
   :language: python
   :end-before: def compare

根据反馈选输入，再接着执行
--------------------------

.. literalinclude:: measure.py
   :language: python
   :start-at: def compare
   :end-before: def isolate

绑定的函数接收按输入列排列的元组。只有一个输入时，``(3,)`` 里的逗号也要保留。
读到 4 后，调用方决定下一拍用 4 秒，得到流量 3。剩下两拍的输入已经确定，
一起交给同一实例就能得到 2 和 12。此时累计执行了六拍。
关闭历史并使用常量输入源才能走这两条快速路径。
需要逐拍调用 Python 输入源或保留历史时，继续使用 ``cycle``。

独立执行三组输入
----------------

.. literalinclude:: measure.py
   :language: python
   :start-at: def isolate
   :end-before: def replay

每组都从头启动，先运行相同的两拍前缀。所有输入都由调用方提供。
中间一组先成功提交了间隔为 3 秒的一拍，随后遇到 0 秒，最后一次成功的流量仍是 4。
用例编号从零开始，拍号也从所属阶段的零开始。前缀有独立计数。
默认策略会接着运行下一组，所以第三组仍会成功。

只检查失败的那一组
------------------

.. literalinclude:: measure.py
   :language: python
   :start-at: def replay

序列化的 JSON 包含前缀。把它和模型原文、包版本一起保存，之后就能重放。
单独重放时用例编号变成 0。失败的那一拍没有提交，因此测量段只记录了一个流量值。
要看进入测量段之前走过的路径，可以单独检查 ``result.prefix_transitions``。

试着把 0 秒改成 2 秒，中间一组就会成功，最终流量是 6。此时没有错误需要重放，
可以在 ``isolate`` 读取错误之前打印 ``batch[1].last`` 并返回，
在主程序里直接调用 ``isolate(factory)``。

继续阅读 :doc:`/how_to/simulation/compiled_zh` 了解如何分批执行和选择编译器，
阅读 :doc:`/explanations/compiled_simulation/index_zh` 了解两份本机库的分工，
或在 :doc:`/reference/simulation/compiled_zh` 查阅接口细节。
