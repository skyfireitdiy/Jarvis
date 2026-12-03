"""``python -m jarvis.jarvis_plugins.orchestrator`` 入口。

与 ``orchestrator`` 命令（console_scripts）等价，便于在没有安装脚本的
环境下直接用模块方式运行（后台化时 ``cli._detach_and_exit`` 也用它重新拉起自身）。
"""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
