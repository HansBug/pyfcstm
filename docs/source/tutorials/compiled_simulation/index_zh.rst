用编译仿真定位并重放一条失败用例
====================================

流量计用固定体积除以采样间隔。我们先逐拍操作它，再检查三组相互独立的输入，
最后单独重放其中一组除零的用例。整个过程只需要编译一次模型。

请选择已提供编译仿真扩展的版本。已有 C 编译器和对应开发环境时，
安装 ``pyfcstm[native]`` 即可。若希望一起安装 Zig，可以执行下面的命令。
从仓库源码安装或某些平台缺少 wheel 时，参阅
:doc:`安装与排障 </how_to/simulation/compiled_zh>`。

.. code-block:: bash

   python -m pip install "pyfcstm[compiled]"

把 :download:`meter.fcstm` 和 :download:`measure.py` 保存到同一目录。
准备模型时会向解释器进程加载本机代码，请只使用可信的模型。
执行 ``python measure.py`` 后，可以对照下面四行输出阅读代码。

.. code-block:: text

   live 6 [2.0, 12.0]
   cases ['completed', 'error', 'completed']
   division_by_zero 1 steps 1
   replay [4.0]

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
