检查百万条随机用例并重放反例
==============================

水箱只进水，水量会不会少算？先用一个不依赖仿真过程的公式算出预期末值。
调用方负责生成合法输入、检查性质（property）并保存反例（counterexample）。
``run_cases`` 按顺序执行给定的用例（case），随机选择完全由调用方控制。

先按 :doc:`compiled_zh` 准备环境。下载 :download:`check_tank.py </_examples/compiled/check_tank.py>`
到可写的空目录，在该目录执行 ``python check_tank.py``。使用仓库源码时，
在仓库根目录执行下面的等价命令。先用小规模输入验证流程。

.. code-block:: console

   $ python docs/source/_examples/compiled/check_tank.py
   checked 1000 cases 4000 ticks

约束初始条件和输入
--------------------

.. literalinclude:: /_examples/compiled/check_tank.py
   :language: python
   :start-at: SOURCE =
   :end-before: def check(

``generate`` 每次生成一条具体用例。从 ``Tank.Open`` 热启动（hot start）时，
参数和持久变量都要给全。先选容量，再从零到容量之间选初始水量，确保起点合法。
每拍进水量为 0 到 3，四个不可变输入行对象可以在各条用例间复用。

全局编号为 ``i`` 的用例使用 ``seed + i`` 作为随机种子。在相同脚本和 Python 版本下，
改变批大小或进程数不影响该用例的抽样。把种子加一会错位复用大部分随机序列。
增加样本时要选互不重叠的编号区间，长期重放则应保存具体输入。不同用例仍可能抽到相同的值。

.. graphviz:: cases_zh.dot
   :align: center
   :alt: 按有限区间生成并打包用例，逐条验算末值，只对首条失败用例开启详细记录。

批量检查时只把首条反例交给详细重放。即使反例出现在某个输入包中间，保存的编号仍对应原始全局位置。

检验业务性质
------------

.. literalinclude:: /_examples/compiled/check_tank.py
   :language: python
   :start-at: def check(
   :end-before: def scan(

每拍进水量都非负，水满后始终保持满水。因此先求总和再按容量截断一次，与逐拍截断得到的末值相同。
如果允许排水，这个简化就不再成立。只看末值也发现不了中间某拍超限、下一拍恢复的情形。
若要求 **每一拍** 都不超限，搜索时就要传入 ``record="steps"``，逐项检查
``result.columns["level"]``，并相应调小批次以控制内存。

.. literalinclude:: /_examples/compiled/check_tank.py
   :language: python
   :start-at: def scan(
   :end-before: def search(

``pack_cases`` 会先消费整个可迭代对象，所以每次只给它一个有限区间。默认每条用例只记录所选列的末值，
最后一批可以小于设定数量。先核对状态和提交拍数，再读末值。水箱不应提前结束。
如果模型允许提前结束，应按停止条件验算实际提交的那段输入。

.. list-table:: 在哪一步排查失败
   :header-rows: 1
   :widths: 30 70

   * - 信号
     - 处理方法
   * - ``BatchInputError``
     - 按用例、阶段和行号修正生成器。整个输入包尚未执行。见 :doc:`修复示例 </reference/simulation/compiled_zh>`。
   * - ``status == "error"``
     - 保存具体用例。按 :doc:`流量计教程 </tutorials/compiled_simulation/index_zh>` 核对 ``error.kind``、阶段和拍号。
   * - ``completed`` 但末值不符
     - 检查公式和输入约束。``batch.first_error`` 无法发现业务断言失败。

故意找出一条能重放的反例
--------------------------

用 ``--reserve`` 加一条更强的规则，要求水箱始终留有余量。即使水量完全正确，满水也会触发失败。
使用新文件名，脚本会拒绝覆盖已有文件。在下载目录运行时，将下文中的脚本路径替换为 ``check_tank.py``。

.. code-block:: console

   $ python docs/source/_examples/compiled/check_tank.py --reserve
   saved failure.json 1 no_reserve
   $ echo $?
   1
   $ python docs/source/_examples/compiled/check_tank.py --replay failure.json
   case 1 no_reserve completed 4
   levels [5, 8, 8, 8]

编号 1 的用例初始水量为 4，容量为 8，依次注入 1、3、2、0，第二拍就已满水。
模型成功提交了四拍，额外的业务规则失败，搜索的退出状态（exit status）为 1。
重放命令成功复现已记录的失败就正常退出。JSON 中有源码、包版本、种子、编号、具体用例、规则和结果。
重放会重新编译文件中的源码，请只读取可信文件，并使用相同版本的脚本。

.. literalinclude:: /_examples/compiled/check_tank.py
   :language: python
   :start-at: def replay(
   :end-before: def main(

恢复原规则并扩大规模
----------------------

在下载目录运行下面的长任务。每批 4,096 条时，单进程处理 244 个整批，最后一批 576 条。
生成输入和 Python 验算也要花时间。预期输出为 ``checked 1000000 cases 4000000 ticks``。

.. code-block:: bash

   python check_tank.py --cases 1000000 --batch 4096 --seed 42

通过只说明抽到的样本末值符合该性质。可以改写 ``generate`` 以尝试边界值或已有语料，
再改写 ``check`` 检验自己的性质。每个确认的缺陷都应保留为回归用例。
进程数选择和计时方法见 :doc:`performance_zh`。
