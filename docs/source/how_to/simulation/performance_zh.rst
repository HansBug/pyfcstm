分段计时与多进程回放
======================

先用一个工作进程（worker）测用户实际等待的时间，再区分准备、打包和执行开销，判断先优化哪一步。
下面两个实验分别使用一条连续输入流和一批相互独立的用例。前者用计数器，后者用水箱。

测量一段已知输入
------------------

按 :doc:`compiled_zh` 准备环境，下载 :download:`time_replay.py </_examples/compiled/time_replay.py>`。
在新目录连续两次执行 ``python time_replay.py --cache trial``。保持 Python 断言开启。
下面从仓库根目录运行，变化的耗时、工具选择和缓存（cache）结果用 ``...`` 省略。

.. code-block:: console

   $ python docs/source/_examples/compiled/time_replay.py --cache trial
   cache ... compiler ...
   prepare ... configure ... build ...
   make ... pack ... run ... check ...
   python ... ticks 10000 total 15000

脚本循环输入 0、1、2、3，每四拍增加 6。两个新实例都要提交相同的拍数，并得到与求和一致的末值。
加上 ``--ticks 100000`` 就能复现下表的工作量。以下片段来自下载脚本，展示各段计时边界。

.. literalinclude:: /_examples/compiled/time_replay.py
   :language: python
   :start-at: options =
   :end-before: print("make

在 Linux x86-64、CPython 3.11.15、GCC 13.3 的机器上，新缓存首次准备花了 1.316 秒，
其中 **已包含** 配置的 301 毫秒和构建的 800 毫秒。接下来五次分别启动新进程，均命中磁盘缓存。
下表给出这五次各段时间的中位数。模块导入、模型解析和实例创建都在这些计时区间之外。

.. list-table:: 计数器共提交 100,000 拍，末值 150,000
   :header-rows: 1
   :widths: 23 20 57

   * - 区间
     - 毫秒
     - 计时内容
   * - ``prepare``
     - 219.607
     - 进入工厂、渲染、检查和加载。配置和构建耗时均为零。
   * - ``make``
     - 2.783
     - 创建四个输入行和引用这些行的列表。
   * - ``pack``
     - 11.250
     - 验证并打包全部输入行一次。
   * - ``run``
     - 2.842
     - 在一个实例上连续执行并返回带末值的结果。
   * - ``check``
     - 3.289
     - 读取结果并在 Python 中独立求和验算。
   * - ``python``
     - 8,588.386
     - 关闭历史，用 Python 仿真器的 ``cycle`` 逐拍执行相同输入。

Python 循环逐拍产生完整结果，打包调用只返回一份摘要。比较本机执行吞吐时，请看
`专门的直接 C 循环及标量绑定对照 <https://gist.github.com/HansBug/f2b29d9a2f75bc2b793ee4f559925c8c>`_。
交互反馈场景应把实际决策逻辑放进循环，一起测 ``bind_step``。已知输入可以预打包一次，
每次对比使用新实例。重复使用同一实例会接着上次的末态运行。
新缓存目录会触发模型构建，操作系统的文件缓存仍可能命中。``trial`` 目录会保留构建文件和动态库。
若第二个进程未命中，按 :doc:`缓存规则 </reference/simulation/compiled_zh>` 核对编译器、选项和目录。
若准备失败，先按 :doc:`构建指南 <compiled_zh>` 确认出错阶段。

按全局编号分配独立用例
------------------------

下载 :doc:`水箱示例 <random_cases_zh>` 中的 :download:`check_tank.py </_examples/compiled/check_tank.py>`。
先从仓库根目录试一个不能整除的数量，同时检查子进程启动和最后一个不足整批的区间。

.. code-block:: console

   $ python docs/source/_examples/compiled/check_tank.py --cases 1001 --workers 2
   checked 1001 cases 4004 ticks

.. literalinclude:: /_examples/compiled/check_tank.py
   :language: python
   :start-at: def search(
   :end-before: def replay(

每段左闭右开。分配 1,001 条时，第一个进程负责编号 0 至 499，第二个负责 500 至 1,000。
进程间只传区间和选项。每个任务自己打开工厂、生成输入包。把 ``scan`` 放在模块顶层，
从 ``if __name__ == "__main__":`` 下启动，便于新解释器安全导入脚本。
即使在笔记本中发起任务，也建议运行脚本文件。

``pool.map`` 按区间顺序交付结果，每个任务在首个失败处返回，因此父进程保存全局编号最小的反例。
退出进程池时仍可能等待其他已提交的任务。需要更快报告时可以缩短区间，同时考虑每个任务准备工厂的开销。
连续输入流不能随意切分，后半段需要前半段的末态。

在下载目录执行以下长任务。再试 ``--workers 1`` 和 ``--batch 256`` 的不同组合。
每种组合的预期输出都是 ``checked 1000000 cases 4000000 ticks``。

.. code-block:: bash

   python check_tank.py --cases 1000000 --batch 4096 --workers 4

.. list-table:: 百万条水箱用例的实际经过时间中位数，单位为秒
   :header-rows: 1
   :widths: 25 25 25 25

   * - 每批用例数
     - 单进程
     - 四进程
     - 加速比
   * - 256
     - 33.76
     - 10.36
     - 3.26 倍
   * - 4,096
     - 35.52
     - 9.88
     - 3.60 倍

在同一台共享机器上预热模型缓存后，改变执行顺序，每组重复三次。
实际经过时间（wall time）包含进程启动、随机生成、打包、执行、逐例验算和进程退出。
大批次在四进程下略快，在单进程下反而更慢，波动见
`原始数据及图表 <https://gist.github.com/HansBug/4be4aa7434490dcf90690e9782e38a29>`_。
内存紧张时先试每批 256 条。每个进程都要在内存中保留自己的 Python 环境和当前批次。
增加进程数后要看总耗时是否下降，内存是否仍有余量。
