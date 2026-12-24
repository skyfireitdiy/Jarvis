# -*- coding: utf-8 -*-
"""MCP 客户端代理绕过工具。

背景：当环境中设置了 http_proxy/https_proxy（如 127.0.0.1:7890）时，
requests 会把发往 127.0.0.1 / localhost 的请求也交给代理转发。
而 no_proxy 中的通配符（如 127.*）在 requests/urllib3 中并不被支持
（只做后缀匹配），因此本地 MCP 服务会被代理劫持，返回 400 Bad Request。

本模块提供 helper：对 loopback 地址强制绕过代理，避免依赖环境变量写法。
"""

from typing import Any
from urllib.parse import urlparse

import requests

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def _is_loopback(url: str) -> bool:
    """判断 URL 是否指向本机 loopback 地址。"""
    try:
        host = (urlparse(url).hostname or "").strip().lower()
    except Exception:
        return False
    if not host:
        return False
    if host in _LOOPBACK_HOSTS:
        return True
    # 127.0.0.0/8 整个网段
    if host.startswith("127."):
        return True
    return False


def configure_session_proxy_bypass(session: requests.Session, url: str) -> None:
    """对 loopback URL 强制绕过代理。

    requests 的 Session.trust_env 默认为 True，会从环境变量读取代理。
    当目标是本机地址时，将 trust_env 置为 False，使 session 忽略
    HTTP_PROXY/HTTPS_PROXY 等环境变量，直连本地服务。

    对非 loopback URL 不做任何修改，保持原有代理行为。
    """
    if _is_loopback(url):
        session.trust_env = False


def build_loopback_proxy_bypass_kwargs(url: str) -> dict:
    """返回可传给 requests 请求方法的代理绕过参数。

    对 loopback URL 返回 {"proxies": {"http": None, "https": None}}，
    否则返回空字典。
    """
    if _is_loopback(url):
        return {"proxies": {"http": None, "https": None}}
    return {}


def is_loopback_url(url: str) -> bool:
    """对外暴露的 loopback 判定。"""
    return _is_loopback(url)


def get_proxy_diagnostic_info(url: str) -> dict:
    """返回代理相关诊断信息，便于排查。"""
    import os

    return {
        "url": url,
        "is_loopback": _is_loopback(url),
        "http_proxy": os.environ.get("http_proxy") or os.environ.get("HTTP_PROXY"),
        "https_proxy": os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY"),
        "no_proxy": os.environ.get("no_proxy") or os.environ.get("NO_PROXY"),
    }
