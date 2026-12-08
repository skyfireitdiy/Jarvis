# -*- coding: utf-8 -*-
"""雨云（RainYun）——内置插件 ``rainyun`` 的 Python 实现。

提供雨云 API 客户端与 CLI，管理云服务器（RCS）：列表 / 详情 / 启停 / 重启 /
监控 / 密码。API key 从环境变量 ``RAINYUN_API_KEY`` 读取。

``pyproject.toml`` 中登记 ``rainyun = jarvis.jarvis_plugins.rainyun.cli:main``，
安装 Jarvis 即得到 ``rainyun`` 命令；也可用 ``python -m jarvis.jarvis_plugins.rainyun``。

对外主要入口::

    from jarvis.jarvis_plugins.rainyun import client
    client.list_servers()
"""
from . import client
from .cli import main

__all__ = ["client", "main"]
