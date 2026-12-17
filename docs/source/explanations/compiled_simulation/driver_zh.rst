Python 如何调用生成的 C 模型
==============================

Python 执行 ``step((5,))`` 时，究竟是哪份文件在运行？安装好的扩展负责读元组，
另一份动态库（shared library）负责把 5 加到当前状态里。
先按 :doc:`/how_to/simulation/compiled_zh` 准备环境。下面的完整示例只使用公开接口。

.. testcode::

   from pathlib import Path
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
   options = dict(input_source={"add": 0}, history_size=0)
   with CompiledSimulationFactory(model) as factory:
       print(Path(factory.build_info.library.path).is_file())
       packet = factory.pack_steps([{"add": 3}])
       with factory.create(**options) as a, factory.create(**options) as b:
           step = a.bind_step("total")
           print(step((2,)), step((5,)))
           first = a.run_many(packet, observe=("total",))
           second = b.run_many(packet, observe=("total",))
   print(first.last["total"], second.last["total"])

.. testoutput::

   True
   2 7
   10 3

第一行检查缓存中的 **模型库** 文件是否存在。要定位文件，可直接打印该路径。
在 ``a`` 上连续调用两次后总数为 7。同一个输入包随后给两个实例分别加 3。
关闭两个实例和工厂后，依然可以读出 10 和 3。把第二次绑定调用的输入改成 1，
试着预测最后一行，结果应为 ``6 3``。

两个入口分别在什么时候使用
----------------------------

.. graphviz:: calls_zh.dot
   :align: center
   :alt: Python 导入配套扩展，扩展打开模型库并取得函数表，再对指定实例调用推进函数。

图中把首次查找符号和重复调用函数分开画。动态库是包含机器码的文件。
操作系统把它映射到当前进程，返回标识这份映射的句柄（handle）。
符号（symbol）是加载器可以在库里查找的名字。

1. 准备工厂时，CPython 通过 ``PyInit__driver`` 入口导入已安装的
   ``pyfcstm_native._driver`` 扩展。主包核对扩展内部记录的版本。
   只安装驱动（driver）还没有 ``Count`` 的迁移逻辑。
2. :doc:`构建和缓存流程 <index_zh>` 提供模型库。Linux 常用 ``.so``，
   macOS 常用 ``.dylib``，Windows 常用 ``.dll``。它导出 ``pyfcstm_model_api``，
   没有 Python 模块初始化入口。命中内存中的句柄时，下一个工厂可以复用这份映射。
3. 需要打开新句柄时，驱动在 POSIX 系统上用 ``dlopen`` 与 ``dlsym``，
   在 Windows 上用 ``LoadLibraryExW`` 与 ``GetProcAddress``。
   找到的入口函数返回指向 ``FCModel`` 函数表的指针。创建实例前，驱动核对二进制接口（ABI）编号、
   表大小、模型键和列布局。两列同样宽的整数即使交换含义，大小也不会变，布局校验可以发现这种差异。
   这些检查无法保证加载不可信代码的安全性。
4. 函数指针（function pointer）保存可执行代码的地址。函数表把这些地址和字段描述放在一起。
   下面摘自 ``native/src/pyfcstm_native/binding.c``，供阅读实现时对照，省略了校验及错误处理。

.. code-block:: c

   status = api->advance(state, event, event != NULL, session->inputs, 0);

这里的 ``state`` 属于实例 ``a``。没有事件，事件数量为零，输入缓冲区里是 5，
末尾的标志位表示无需详细记录。返回码描述执行成败。驱动另外读取预先选定的 ``total`` 字段，
构造 Python 整数 7 返回。这一拍无需查找符号，也无需调用编译器。

谁保证代码和数据仍然有效
--------------------------

下表的本机对象名称供维护者阅读实现时使用。应用程序使用左列的公开操作。
内部二进制接口可以随配套版本一起变化。

.. list-table:: 返回 Python 后保留的对象
   :header-rows: 1
   :widths: 24 23 53

   * - 公开操作
     - 本机对象
     - 持有的资源
   * - 准备工厂
     - ``Library``
     - 加载器句柄和通过校验的函数表。最后一个持有者释放后才释放句柄。
   * - ``create``
     - ``Session``
     - 模型库引用、独立状态和带类型的输入缓冲区。
   * - ``bind_step``
     - ``Binding``
     - 可调用对象保留实例、列顺序、事件选项和输出字段。
   * - ``pack_steps`` 或 ``pack_cases``
     - ``Packet``
     - 模型库引用和经过校验的专用缓冲区。模型键不同会被拒绝。
   * - ``run_many`` 或 ``run_cases``
     - ``Results``
     - 提交计数、错误及请求的数据。读取已保存的观测值无需保持实例打开。

关闭工厂后，不能再通过它发起新工作，已有实例仍可调用模型。关闭实例后，即使 Python 还保存着
绑定函数，也不能再用它推进仿真。保留输入包可能使 Windows 继续锁定动态库文件。
清理旧缓存前应关闭实例，释放输入包和绑定函数。支持的操作详见 :doc:`/reference/simulation/compiled_zh`。

一拍的结果何时可见
--------------------

普通 ``cycle`` 调用要协调 C 模型的状态变更和 Python 输入源的推进。
假设上次提交的总数为 2，本次采样为 5。

.. list-table:: 普通单步的提交顺序
   :header-rows: 1
   :widths: 23 45 32

   * - 阶段
     - 操作
     - 可见结果
   * - 读取
     - 将事件路径解析为编号，采样输入，按声明顺序排列数值。
     - 上次总数为 2。
   * - 暂存
     - ``Session.begin`` 打开观测并调用 ``advance``。准备快照、历史和 ``CycleResult``。
     - 总数 7 尚未提交。
   * - 推进输入源
     - Python 推进输入源，成功后发布快照和历史。
     - 成功时公开总数变为 7。
   * - 收尾
     - 清理路径调用 ``finish(committed)``，恢复暂存但未提交的拍。
     - 输入源推进失败时仍为 2，并设置 ``input_source_error``。

模型能恢复自己的状态，但外部输入源可能已经移动了文件游标。输入源推进失败后，
把源恢复到已知位置再创建新实例。如果在 ``begin`` 中遇到模型算术错误，模型已经恢复到前一次提交状态。
批量执行时该错误保存在用例结果中，先前成功的拍仍已提交。

其他入口省去了哪些工作
------------------------

* ``bind_step`` 只解析一次名称。内置的可调用对象接收一个元组，在持有全局解释器锁（GIL）时返回一个
  Python 标量。两拍之间仍可让 Python 做决策。
* 输入包预先提供带类型的行和事件偏移量。只需末值时，驱动通过 ``api->replay`` 一次执行一段。
  逐拍列或迁移记录需要在本机循环内逐拍调用 ``advance``。``run_many`` 使用实例原有的状态，
  ``run_cases`` 每次调用创建一个工作区，每条用例开始时重新初始化。
* 批量循环分段释放全局解释器锁，并在重新取得锁时检查信号。一次调用内仍然按顺序执行用例。
  :doc:`计时指南 </how_to/simulation/performance_zh>` 演示如何测量用多个进程运行独立用例的总耗时。
