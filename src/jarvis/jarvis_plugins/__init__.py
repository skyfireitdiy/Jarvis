# -*- coding: utf-8 -*-
"""Jarvis 内置插件的 Python 实现包。

内置插件（源码 ``builtin/plugins/<name>/``）的配置、规则、前端资源随插件目录
分发；若插件需要提供**可执行入口（console_scripts）**，其 Python 实现放在本包
下（``jarvis.jarvis_plugins.<name>``），并在 ``pyproject.toml`` 的
``[project.scripts]`` 中登记入口点，安装 Jarvis 时一并生成命令。

这样内置插件不依赖 ``uv tool install`` 之类的额外安装步骤即可使用 CLI。
"""
