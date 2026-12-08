# -*- coding: utf-8 -*-
"""``python -m jarvis.jarvis_plugins.rainyun`` 入口，等价于 ``rainyun`` 命令。"""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
