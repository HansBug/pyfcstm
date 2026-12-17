在断网 Docker 镜像中运行编译仿真
==================================

本例使用 Linux x86-64 的 ``python:3.11-slim`` 镜像（image）。容器里没有系统编译器，
安装时带上 Zig，运行时由普通用户编译模型。只使用可信模型。在一个新的构建目录下载
:download:`Dockerfile </_examples/compiled/Dockerfile>` 和
:download:`check_tank.py </_examples/compiled/check_tank.py>`。以下命令需要 Docker 和兼容的构建机，
在文档示例测试之外单独运行。

联网准备依赖
------------

联网机的操作系统、C 库、处理器架构和 Python 二进制接口（ABI）要与镜像匹配。
每个目标和版本都用干净的 ``wheels`` 目录。将 ``X.Y.Z`` 换成同时提供主包和驱动的发行版本。
``pip wheel`` 还会把只发布源码的依赖构建成预构建包（wheel），因此联网机可能需要构建工具。
将基础镜像归档、``wheels/``、Dockerfile 和脚本传到离线机。

.. code-block:: bash

   docker pull python:3.11-slim
   docker save -o ../python-slim.tar python:3.11-slim
   python -m pip wheel -w wheels "pyfcstm[compiled]==X.Y.Z"

若使用未发布版本，用下面的命令替换最后一条。``dist/`` 中只放本次构建的配套主包和目标平台驱动包，
替换命令中的版本号。可选依赖组写在 **主包** 文件名后面。

.. code-block:: bash

   python -m pip wheel -w wheels 'dist/pyfcstm-X.Y.Z-py3-none-any.whl[compiled]' \
       dist/pyfcstm_native-*.whl

构建镜像并以部署用户身份测试
------------------------------

.. literalinclude:: /_examples/compiled/Dockerfile
   :language: docker

两个阶段使用相同的基础镜像和虚拟环境路径。最终镜像复制已安装的环境和脚本。
把归档和 ``dist`` 移到构建上下文之外，目录中只需 ``wheels/``、``Dockerfile`` 和 ``check_tank.py``。
先加载保存的镜像。使用能读取本地镜像的 Docker 构建器。``--network=none``
分别关闭构建指令和测试容器的网络。

.. code-block:: bash

   docker load -i ../python-slim.tar
   docker build --network=none -t tank:offline .
   docker run --rm --network=none tank:offline --workers 2

预期 ``pip check`` 通过，最后一条命令输出 ``checked 1000 cases 4000 ticks``。
在同一镜像中单独运行以下探针，确认实际选用的编译器。

.. code-block:: bash

   docker run --rm -i --network=none --entrypoint /opt/sim/bin/python tank:offline -I - <<'PY'
   import os, shutil
   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import CompiledSimulationFactory

   model = load_state_machine_from_text("state A { [*] -> B; state B; }")
   with CompiledSimulationFactory(model) as factory:
       print(os.getuid(), shutil.which("cc"), factory.build_info.library.origin)
   PY

`断网实测 <https://gist.github.com/HansBug/4be4aa7434490dcf90690e9782e38a29>`_
使用配套开发包和 CPython 3.11.17。本例基础镜像的预期探针输出为 ``10001 None pip-zig-fallback``。
其他镜像若带有可用的系统编译器，自动选择时可能优先使用它。

保留反例并排查失败
--------------------

容器退出后会丢弃可写层。在交互式终端里试试 :doc:`故意失败的规则 <random_cases_zh>`。
新建一个卷（volume），只在设置所有者时使用管理员权限。搜索和重放都使用普通用户 ``sim``。
搜索保存文件后 **预期以状态 1 退出**，请继续执行最后一条命令。

.. code-block:: bash

   results=$(docker volume create)
   docker run --rm --network=none -v "${results}:/results" \
       --user 0 --entrypoint chown tank:offline sim:sim /results
   docker run --rm --network=none -v "${results}:/results" \
       tank:offline --reserve --save /results/failure.json
   docker run --rm --network=none -v "${results}:/results:ro" \
       tank:offline --replay /results/failure.json

第二次仿真以只读方式挂载卷，输出 ``levels [5, 8, 8, 8]``。运行 ``echo "$results"``
记下卷名，留待下次重放。确认不再需要文件后，用 ``docker volume rm "$results"`` 只删除本例新建的卷。

* 遇到权限错误时，检查用户编号 10001 在搜索期间能否写入 ``/results``。
  模型缓存单独存放，禁止从其他用户可写的缓存加载代码。
* 离线安装时找不到依赖，先在匹配的联网机重新准备预构建包，再检查两个包的版本。
  Alpine 的全部依赖都要有兼容的 musl 构建，包括 Z3。见 :doc:`平台矩阵 </reference/simulation/compiled_zh>`。
* 若 Python 无法读取脚本，检查文件所有者和权限。根文件系统只读时，为主目录和临时目录提供可写空间，
  并允许从私有缓存加载本机动态库。安装成功后仍需实际编译一个模型。
