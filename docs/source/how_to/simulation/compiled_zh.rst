用编译仿真器重复运行模型
========================

对同一份可信模型，准备一次工厂就可以创建多个独立实例。选择调用方式时，先看何时能确定下一拍输入。

.. list-table::
   :header-rows: 1
   :widths: 49 51

   * - 任务
     - 调用方式
   * - 查看一拍使用了哪些事件和输入
     - ``runtime.cycle(...)``
   * - Python 根据输出决定下一拍输入
     - 先调用 ``step = runtime.bind_step("reading")``，再重复调用 ``step(row)``
   * - 在当前实例上接着运行一段已知序列
     - ``runtime.run_many(rows, ...)``
   * - 每条用例都从自己的初始条件出发
     - ``factory.run_cases(cases, ...)``

准备环境
--------

选择提供配套 CPython wheel 的版本，在运行仿真的解释器环境中安装一个可选依赖组。
已有可用的 C 编译器和系统开发工具时，运行 ``python -m pip install "pyfcstm[native]"``。
在 Debian slim 等缺少编译器的环境下，可以把 Zig 一起装好。

.. code-block:: bash

   python -m pip install "pyfcstm[compiled]"

两个依赖组都提供驱动、CMake 和 Ninja。后者额外提供 Zig。自动模式优先检查系统编译器。
在 Windows 上使用 MSVC 时，从 Visual Studio 开发者命令行启动 Python。
原有的 ``SimulationRuntime`` 和 ``pyfcstm simulate`` 无需安装这些可选依赖。

下载 :download:`replay_cases.py`，运行 ``python replay_cases.py``。
预期输出为 ``division_by_zero steps 1``。第一条用例在测试段的第二拍故意触发除零错误，
第二条用例仍会成功。

对照普通单步并绑定反馈循环
--------------------------

这个模型用一个参数除以本拍采样的整数。函数接收 ``SimulationRuntimeBase``，
用同一个普通单步接口分别读取两种运行时的结果。

.. literalinclude:: replay_cases.py
   :language: python
   :end-before: def feedback(factory)

下面的函数先运行一拍，再让 Python 根据上一拍的读数决定下一拍的输入。
绑定函数接收包含全部输入的 **元组**。只有一列时也要写末尾的逗号。
最后两行输入接着同一实例的第 1,001 拍继续运行。

.. literalinclude:: replay_cases.py
   :language: python
   :start-at: def feedback(factory)
   :end-before: def replay(factory)

使用这两个高速调用时，设置 ``history_size=0``，并直接用数值常量绑定输入源。
需要推进序列、随机或自定义输入源，保留历史，或解析事件短名时，使用 ``cycle``。
已知全部输入时，可以直接把行序列传给 ``run_many``。需要多次回放时再预打包。

定位失败并单独回放
------------------

每条用例接收具体输入。前缀可以先把模型送到希望开始观察的位置。
第一条用例成功提交一拍前缀和一拍测试，随后除零失败，最后的读数仍为 6。
第二条用例用自己的参数重新启动，读数为 4。

.. literalinclude:: replay_cases.py
   :language: python
   :start-at: def replay(factory)
   :end-before: if __name__ ==

保存具体用例时一并保存对应版本的模型源码。单独重跑时用例编号总是 0，
即使原来在批次中排在后面。可以核对失败发生的阶段、拍号和错误种类。
回放时再开启逐拍列和迁移记录，即可查看失败前走过的路径。

.. literalinclude:: replay_cases.py
   :language: python
   :start-at: if __name__ ==

长时间运行时控制内存
--------------------

* 在调用方按块生成输入，例如每批 256 或 4,096 条用例。
  打包会在第一拍之前消耗完整个可迭代对象，无限生成器会一直停留在打包阶段。
* 保持工厂打开。相同的输入行可以复用不可变的 ``SimulationStep``，重复执行同一序列时可以复用已打包的缓冲区。
  用 ``batch.first_error`` 可以找到首个模型错误，省去把每一项都转成 Python 对象的开销。
* 默认的 ``record="last"`` 只保留选定变量的末值。需要逐拍数据时传 ``record="steps"``，
  需要已提交的迁移路径时传 ``transitions=True``。两者都会增加内存开销。
  模型可能提前终止，统计工作量前应检查 ``status`` 和 ``committed``。
* 输入行有误会在执行前抛出 ``BatchInputError``。先检查输入列、类型和事件路径。
  执行过程中的模型错误则记录在结果里。传 ``on_error="stop"`` 可以让后续用例保持未启动。

工具链选择、可用操作、缓存权限和结果字段见 :doc:`编译仿真参考 <../../reference/simulation/compiled_zh>`。
