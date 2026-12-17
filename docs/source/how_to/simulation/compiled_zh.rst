用编译仿真器重复运行模型
========================

编译仿真（compiled simulation）把模型编译成本机代码。对同一份可信模型，准备一次工厂就可以创建多个独立实例。选择调用方式时，先看何时能确定下一拍输入。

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

选择提供配套 CPython 预构建包（wheel）的版本，在运行仿真的解释器环境中安装一个可选依赖组。
已有可用的 C 编译器和系统开发工具时，运行 ``python -m pip install "pyfcstm[native]"``。
在 Debian slim 等缺少编译器的环境下，可以把 Zig 一起装好。

.. code-block:: bash

   python -m pip install "pyfcstm[compiled]"

两个依赖组都提供驱动、CMake 和 Ninja。后者额外提供 Zig。自动模式优先检查系统编译器。
在 Windows 上使用 MSVC 时，从 Visual Studio 开发者命令行启动 Python。
原有的 ``SimulationRuntime`` 和 ``pyfcstm simulate`` 无需安装这些可选依赖。

下载 :download:`replay_cases.py`，运行 ``python replay_cases.py``。
第一条用例在测试段的第二拍故意触发除零错误，
第二条用例仍会成功。

.. code-block:: console

   $ python replay_cases.py
   division_by_zero steps 1

先迁移构造方式，再优化循环
----------------------------

先保留原来的 ``cycle`` 调用，把业务函数的参数标成共同抽象基类（abstract base class）
``SimulationRuntimeBase``。下面的脚本可以直接运行。原先用 ``SimulationRuntime`` 创建实例，
迁移后改用 ``factory.create``。给两边相同的初值和输入，逐拍核对计数、状态配置、
已消费事件和输出。

.. testcode::

   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import (
       CompiledSimulationFactory, SimulationRuntime, SimulationRuntimeBase,
   )

   model = load_state_machine_from_text("""
       input int add;
       output int total = 0;
       state Count {
           [*] -> On;
           state On { during { total = total + add; } }
       }
   """)

   def sample(runtime: SimulationRuntimeBase, value):
       tick = runtime.cycle(inputs={"add": value})
       return (runtime.cycle_count, str(runtime.configuration),
               tick.consumed_events, runtime.outputs["total"])

   options = dict(input_source={"add": 0}, history_size=0)
   baseline = SimulationRuntime(model, **options)
   with CompiledSimulationFactory(model) as factory:
       with factory.create(**options) as live:
           for value in (2, 3, 0):
               expected = sample(baseline, value)
               actual = sample(live, value)
               assert actual == expected
               print(*actual)
           print("bind_step" in live.capabilities)

.. testoutput::

   1 Count.On () 2
   2 Count.On () 5
   3 Count.On () 5
   True

第三拍的输出没变，但计数变了。只比末值会漏掉这类差别。对有状态的输入源，
给双方分别创建一个源，或预先保存相同的具体输入。覆盖单拍输入仍会推进底层输入源。
对于浮点输出，按业务精度设置容差。先在 C 模板的数值范围内比较。

* 依赖 Python 抽象处理器、轨迹或决策诊断的代码继续用 ``SimulationRuntime``。
  构建失败会报错，不会自动切换到普通仿真器。
* 常量输入源和零历史使本例的 ``bind_step`` 可用。把 ``history_size`` 改为 8 再试，
  最后一行变为 ``False``，前三拍仍可运行。更改历史设置后重新检查 ``capabilities``。
* 下一段回到 ``replay_cases.py`` 中用除数计算读数的模型。独立测试看 :doc:`random_cases_zh`，
  多进程和计时看 :doc:`performance_zh`，离线部署看 :doc:`container_zh`。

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

从仓库源码或离线目录安装
------------------------

使用尚未发布的仓库版本时，先准备仓库构建资源所需的常规依赖、本机 C 编译器和 Python 开发头文件。
在新环境中进入仓库根目录执行下面的命令。这里先构建通用驱动，首次运行模型时再编译模型。

.. code-block:: bash

   make build_assets
   python -m pip install ./native ".[native]"
   python -m pip check
   python docs/source/tutorials/compiled_simulation/measure.py

离线部署时，找一台操作系统、C 库、CPU 和 Python ABI 都相同的联网机器，
把两条命令里的 ``X.Y.Z`` 换成实际版本。第一条在联网机构建完整的包目录，
包括只发布源码的依赖。复制到目标机后执行第二条，安装时只允许使用预构建包。

.. code-block:: bash

   python -m pip wheel -w wheels "pyfcstm[compiled]==X.Y.Z"
   python -m pip install --no-index --find-links=wheels --only-binary=:all: "pyfcstm[compiled]==X.Y.Z"

精简镜像也可以这样准备。为运行用户提供可写的主目录、临时目录和允许加载本机代码的私有缓存，
在最终镜像中以该用户身份运行教程。Alpine 需要 ``musllinux`` 预构建包或自行构建的兼容包。
在 Alpine 和 Windows ARM64 上要单独确认 Z3。若缺少目标平台的 Zig 预构建包，
可改用系统编译器和 ``pyfcstm[native]``。驱动预构建包只覆盖扩展本身。
详见 :doc:`平台矩阵 </reference/simulation/compiled_zh>`。

确认编译器与模型文件
--------------------

沿用上面解析得到的 ``model``。把 GCC 路径换成与当前解释器架构匹配的编译器。
使用 MSVC 时，从目标架构对应的开发者命令行启动。
使用 Apple Clang 时，先安装命令行工具并确认 SDK 可用。

.. code-block:: python

   from pathlib import Path
   from pyfcstm.simulate import CompilerSpec, CompiledSimulationFactory

   spec = CompilerSpec(Path("/opt/gcc/bin/gcc"), env={"CC": None})
   cache = Path.home() / ".cache" / "meter"
   with CompiledSimulationFactory(model, compiler=spec, cache_dir=cache) as factory:
       info = factory.build_info
       print(info.cache, info.library.origin, info.library.compiler)
       print(info.library.path)
       print(info.render_seconds, info.library.configure_seconds,
             info.library.build_seconds, info.load_seconds)

指定 ``compiler="system"`` 可要求使用本机编译器。指定 ``compiler="zig"``
可强制使用已安装的 Zig。若使用 CMake 工具链文件，可传入
``CompilerSpec(toolchain_file="host.cmake", env={"CC": None})``。
重复执行时尽量复用已打开的工厂。清理旧缓存前，在所有进程中关闭实例并释放输入包与工厂。
Windows 仍锁定 DLL 时，可以先切换到新的私有目录。

排查准备阶段的错误
------------------

读取 ``CompiledSimulationBuildError`` 的 ``stage``、``compiler`` 和保留末尾信息的
``log`` 属性。使用同一个解释器和模型重现。

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - 现象
     - 检查方法
   * - 编译前报 ``load``
     - 执行 ``python -m pip show pyfcstm pyfcstm-native``。
       根据提示安装精确版本的可选依赖组，随后重启 Python 或笔记本内核。
       用 pip 升级文件不会替换已经加载的旧扩展。
   * - ``discovery`` 或 ``configure``
     - 检查编译器路径、``CC``、SDK 和目标架构。
       清除不需要的覆盖设置，显式选择会停用自动回退。
   * - ``build``
     - 查看末尾的编译错误、选项和剩余磁盘空间。报告问题时附上模型源码和工具版本。
   * - ``cache`` 或动态库加载失败
     - 尝试本机文件系统上的新私有目录。检查权限、挂载选项、运行库依赖与 CPU 架构。
   * - ``UnsupportedSimulationFeature``
     - 检查 ``capabilities``。反馈绑定和连续回放需要数值常量输入源以及 ``history_size=0``。
       轨迹、决策诊断或处理器回调请使用 ``SimulationRuntime``。

还可以从 :doc:`完整示例 </tutorials/compiled_simulation/index_zh>` 入手，
或了解 :doc:`编译与执行原理 </explanations/compiled_simulation/index_zh>`。
