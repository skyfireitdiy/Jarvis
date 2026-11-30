"""网络搜索工具。"""

from typing import Any
from typing import Callable
from typing import Dict
from typing import Optional
from jarvis.jarvis_utils.output import PrettyOutput

# -*- coding: utf-8 -*-

import html
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote_plus
from urllib.parse import urlparse

import requests

try:
    from bs4 import BeautifulSoup
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

# pylint: disable=import-error,missing-module-docstring

from jarvis.jarvis_agent import Agent
from jarvis.jarvis_utils.exception_utils import save_exception

# fmt: on

_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_CHINESE_PATTERN = re.compile(r"[\u4e00-\u9fff]")


def _contains_chinese(text: str) -> bool:
    """判断文本是否包含中文字符。"""
    return bool(_CHINESE_PATTERN.search(text))


_ANTI_SPIDER_MARKERS = (
    "访问异常页面",
    "请输入验证码",
    "安全验证",
    "antispider",
)


def _is_anti_spider_page(html_content: str) -> bool:
    """判断响应内容是否为搜索引擎的反爬验证页。"""
    return any(marker in html_content for marker in _ANTI_SPIDER_MARKERS)


def _normalize_url(url: str) -> str:
    """归一化 URL 用于去重：去查询串、去尾斜杠、域名小写。"""
    if not url:
        return ""
    parsed = urlparse(url)
    if not parsed.netloc:
        return url.rstrip("/").lower()
    path = parsed.path.rstrip("/")
    return f"{parsed.netloc.lower()}{path}".lower()


class SearchWebTool:
    """处理网络搜索的类。"""

    name = "search_web"
    description = "搜索互联网并返回结果；需要外部/最新信息或查证时使用，可配合 read_webpage 打开结果详情。"
    parameters = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "搜索关键词或问题",
            },
            "site": {
                "type": "string",
                "description": "在特定网站内搜索，如 'wikipedia.org', 'github.com'",
            },
        },
        "required": ["query"],
    }

    def _search_stackoverflow(self, query: str, limit: int = 5) -> list[Dict[str, str]]:
        """通过 StackExchange API 搜索 StackOverflow 技术问答。

        参数:
            query: 搜索关键词
            limit: 返回结果条数上限

        返回:
            list[Dict[str, str]]: 每项含 title/url/abstract，失败时返回空列表
        """
        try:
            response = requests.get(
                "https://api.stackexchange.com/2.3/search/advanced",
                params={
                    "order": "desc",
                    "sort": "relevance",
                    "q": query,
                    "site": "stackoverflow",
                    "pagesize": limit,
                },
                headers={
                    "User-Agent": _BROWSER_USER_AGENT,
                    "Accept": "application/json",
                },
                timeout=15,
            )
            response.raise_for_status()
            items = response.json().get("items", [])
            results: list[Dict[str, str]] = []
            for item in items[:limit]:
                title = html.unescape(str(item.get("title", "")))
                url = str(item.get("link", ""))
                if not title or not url:
                    continue
                tags = ",".join(item.get("tags", []) or [])
                score = item.get("score", 0)
                results.append(
                    {
                        "title": title,
                        "url": url,
                        "abstract": f"score={score}, tags={tags}",
                    }
                )
            return results
        except Exception as e:
            save_exception(
                e,
                module="jarvis_tools.search_web",
                function="_search_stackoverflow",
            )
            return []

    def _search_github(self, query: str, limit: int = 5) -> list[Dict[str, str]]:
        """通过 GitHub Search API 搜索代码仓库。

        参数:
            query: 搜索关键词
            limit: 返回结果条数上限

        返回:
            list[Dict[str, str]]: 每项含 title/url/abstract，失败时返回空列表
        """
        try:
            response = requests.get(
                "https://api.github.com/search/repositories",
                params={"q": query, "per_page": limit},
                headers={
                    "User-Agent": _BROWSER_USER_AGENT,
                    "Accept": "application/vnd.github+json",
                },
                timeout=15,
            )
            response.raise_for_status()
            items = response.json().get("items", [])
            results: list[Dict[str, str]] = []
            for item in items[:limit]:
                title = str(item.get("full_name", ""))
                url = str(item.get("html_url", ""))
                if not title or not url:
                    continue
                description = str(item.get("description") or "")
                stars = item.get("stargazers_count", 0)
                abstract = f"⭐{stars} {description}".strip()
                results.append(
                    {
                        "title": title,
                        "url": url,
                        "abstract": abstract,
                    }
                )
            return results
        except Exception as e:
            save_exception(
                e,
                module="jarvis_tools.search_web",
                function="_search_github",
            )
            return []

    def _search_360(self, query: str, limit: int = 5) -> list[Dict[str, str]]:
        """通过 360 搜索抓取通用网页结果。

        参数:
            query: 搜索关键词
            limit: 返回结果条数上限

        返回:
            list[Dict[str, str]]: 每项含 title/url/abstract，失败时返回空列表
        """
        try:
            response = requests.get(
                "https://www.so.com/s",
                params={"q": query},
                headers={
                    "User-Agent": _BROWSER_USER_AGENT,
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                },
                timeout=20,
            )
            response.raise_for_status()
            if _is_anti_spider_page(response.text):
                PrettyOutput.auto_print("⚠️ 360 搜索触发反爬验证，跳过该源")
                return []
            soup = BeautifulSoup(response.text, "lxml")
            results: list[Dict[str, str]] = []
            for anchor in soup.select("h3 a"):
                title = anchor.get_text(strip=True)
                url = self._resolve_360_url(str(anchor.get("href", "")))
                if not title or not url:
                    continue
                abstract = self._extract_360_abstract(anchor)
                results.append({"title": title, "url": url, "abstract": abstract})
                if len(results) >= limit:
                    break
            return results
        except Exception as e:
            save_exception(
                e,
                module="jarvis_tools.search_web",
                function="_search_360",
            )
            return []

    @staticmethod
    def _resolve_360_url(url: str) -> str:
        """将 360 跳转链接还原为真实 URL，非跳转链接原样返回。"""
        if "so.com/link" not in url:
            return url
        try:
            response = requests.get(
                url,
                headers={"User-Agent": _BROWSER_USER_AGENT},
                timeout=10,
                allow_redirects=True,
            )
            final_url = str(response.url)
            return final_url if "so.com/link" not in final_url else url
        except Exception:
            return url

    @staticmethod
    def _extract_360_abstract(anchor: Any) -> str:
        """从 360 搜索结果条目的标题节点提取摘要文本。"""
        parent = anchor.find_parent(["li", "div"])
        if parent is None:
            return ""
        for node in parent.select("p, div.res-desc, span.res-desc"):
            text = str(node.get_text(strip=True))
            if text and text != anchor.get_text(strip=True):
                return text
        return ""

    def _fallback_search(
        self,
        query: str,
        agent: Agent,
        site: Optional[str] = None,
    ) -> Dict[str, Any]:
        """搜索主入口：先多源聚合，无结果时退回 Bing 搜索。

        参数:
            query: 搜索关键词
            agent: 当前 Agent（供 Bing/Playwright 兜底使用）
            site: 站点过滤（可选）

        返回:
            Dict[str, Any]: 与 execute 一致的输出结构
        """
        PrettyOutput.auto_print("🔍 开始多源聚合搜索...")
        try:
            aggregated = self._search_multi_source(query=query, site=site)
        except Exception as e:
            save_exception(
                e,
                module="jarvis_tools.search_web",
                function="_fallback_search",
            )
            aggregated = {"success": False}

        if aggregated.get("success"):
            return aggregated

        PrettyOutput.auto_print("⚠️ 多源聚合无结果，回退到 Bing 搜索...")
        return self._search_with_playwright(query=query, agent=agent, site=site)

    def _search_multi_source(
        self, query: str, site: Optional[str] = None
    ) -> Dict[str, Any]:
        """并行聚合多个搜索源，合并去重后返回结果。

        参数:
            query: 搜索关键词
            site: 站点过滤（可选）

        返回:
            Dict[str, Any]: 与 _format_search_results 一致的输出结构
        """
        source_funcs = self._build_source_functions(query, site)
        merged: list[Dict[str, str]] = []
        succeeded: list[str] = []

        with ThreadPoolExecutor(max_workers=len(source_funcs)) as executor:
            futures = {
                name: executor.submit(func) for name, func in source_funcs.items()
            }
            # 按源优先级顺序收集结果，保证输出顺序稳定（不随完成先后变化）
            for name, future in futures.items():
                try:
                    items = future.result()
                except Exception as e:
                    save_exception(
                        e,
                        module="jarvis_tools.search_web",
                        function="_search_multi_source",
                    )
                    continue
                if items:
                    succeeded.append(name)
                    for item in items:
                        merged.append({**item, "source": name})

        if not merged:
            return {
                "stdout": "未找到搜索结果。",
                "stderr": "未找到搜索结果。",
                "success": False,
            }

        deduped = self._dedupe_results(merged)
        backend = " + ".join(succeeded) if succeeded else "无"
        PrettyOutput.auto_print(f"🔍 多源聚合搜索（生效源: {backend}）")
        return self._format_search_results(deduped, query, site, backend=backend)

    def _build_source_functions(
        self, query: str, site: Optional[str]
    ) -> Dict[str, Callable[[], list[Dict[str, str]]]]:
        """按查询特征构建参与聚合的搜索源函数表。"""
        funcs: Dict[str, Callable[[], list[Dict[str, str]]]] = {}
        # 站点过滤仅适用于通用网页搜索，垂直 API 不支持
        if not site:
            funcs["StackOverflow"] = lambda: self._search_stackoverflow(query)
            funcs["GitHub"] = lambda: self._search_github(query)
            funcs["360"] = lambda: self._search_360(query)
        else:
            funcs["360"] = lambda: self._search_360(f"{query} site:{site}")
        return funcs

    @staticmethod
    def _dedupe_results(results: list[Dict[str, str]]) -> list[Dict[str, str]]:
        """按归一化 URL 去重，并保持原有优先级顺序。"""
        seen: set[str] = set()
        deduped: list[Dict[str, str]] = []
        for item in results:
            key = _normalize_url(item.get("url", ""))
            if not key or key in seen:
                continue
            seen.add(key)
            deduped.append(item)
        return deduped

    def _build_bing_url(self, query: str, site: Optional[str] = None) -> str:
        """构建 Bing 搜索 URL。

        Bing 对无登录态访问会按查询语言降级，故按语言选择对应市场：
        中文查询走默认 zh-CN 市场，其他查询强制 en-US 市场，避免只匹配首个实体词。
        """
        full_query = f"{query} site:{site}" if site else query
        encoded_query = quote_plus(full_query)
        if _contains_chinese(query):
            return f"https://cn.bing.com/search?q={encoded_query}"
        return f"https://cn.bing.com/search?q={encoded_query}&mkt=en-US&setlang=en"

    def _fetch_bing_html(self, url: str, query: str) -> str:
        """用 urllib 抓取 Bing 搜索页 HTML，避免启动无头浏览器。"""
        accept_language = (
            "zh-CN,zh;q=0.9,en;q=0.8" if _contains_chinese(query) else "en-US,en;q=0.9"
        )
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": _BROWSER_USER_AGENT,
                "Accept-Language": accept_language,
                "Accept": (
                    "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
                ),
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310 - 固定搜索引擎 URL，非用户可控
            return str(response.read().decode("utf-8", "ignore"))

    @staticmethod
    def _parse_bing_results(html_content: str) -> list[Dict[str, str]]:
        """从 Bing 搜索页 HTML 中解析搜索结果。"""
        soup = BeautifulSoup(html_content, "lxml")
        results: list[Dict[str, str]] = []
        for item in soup.select("li.b_algo")[:10]:
            title_elem = item.select_one("h2 a")
            if not title_elem:
                continue
            title = title_elem.get_text(strip=True)
            url = title_elem.get("href", "")
            if not title or not url:
                continue
            abstract_elem = item.select_one("p")
            abstract = abstract_elem.get_text(strip=True) if abstract_elem else ""
            results.append(
                {
                    "title": str(title),
                    "url": str(url),
                    "abstract": str(abstract),
                }
            )
        return results

    def _format_search_results(
        self,
        results: list[Dict[str, str]],
        query: str,
        site: Optional[str],
        backend: str = "Bing",
    ) -> Dict[str, Any]:
        """格式化搜索结果输出。"""
        PrettyOutput.auto_print(f"🔍 网络搜索结果（来源: {backend}）")
        PrettyOutput.auto_print(f"📝 查询关键词: {query}")
        if site:
            PrettyOutput.auto_print(f"🌐 站点过滤: {site}")
        PrettyOutput.auto_print(f"📊 搜索结果数: {len(results)}")
        PrettyOutput.auto_print("📄 搜索摘要:")

        results_text = ""
        for idx, r in enumerate(results, 1):
            title = r.get("title", "")
            url = r.get("url", "")
            abstract = r.get("abstract", "")

            PrettyOutput.auto_print(f"  {idx}. {title}")
            if url:
                PrettyOutput.auto_print(f"     URL: {url}")
            if abstract:
                PrettyOutput.auto_print(
                    f"     摘要: {abstract[:150]}..."
                    if len(abstract) > 150
                    else f"     摘要: {abstract}"
                )

            results_text += f"{idx}. {title}\n"
            if url:
                results_text += f"   URL: {url}\n"
            if abstract:
                results_text += f"   摘要: {abstract}\n"
            results_text += "\n"

        results_text += "💡 提示：如果想要获取详细信息，可以调用read_webpage工具\n"
        return {
            "stdout": results_text,
            "stderr": "",
            "success": True,
        }

    def _search_with_playwright(
        self,
        query: str,
        agent: Agent,
        site: Optional[str] = None,
    ) -> Dict[str, Any]:
        # pylint: disable=too-many-locals, broad-except
        """使用 Bing 搜索作为多源聚合无结果时的兜底方案。"""
        search_url = self._build_bing_url(query, site)
        PrettyOutput.auto_print("⚠️ 多源聚合无结果，回退使用 Bing 搜索...")
        PrettyOutput.auto_print(f"🌐 访问搜索页面: {search_url}")

        try:
            html_content = self._fetch_bing_html(search_url, query)
            results = self._parse_bing_results(html_content)
        except Exception as e:
            save_exception(
                e,
                module="jarvis_tools.search_web",
                function="_search_with_playwright",
            )
            PrettyOutput.auto_print(f"⚠️ 直接抓取失败，回退到 Playwright: {e}")
            results = self._search_bing_with_playwright(search_url)

        if not results:
            return {
                "stdout": "未找到搜索结果。",
                "stderr": "未找到搜索结果。",
                "success": False,
            }

        return self._format_search_results(results, query, site)

    def _search_bing_with_playwright(self, search_url: str) -> list[Dict[str, str]]:
        """用无头浏览器访问 Bing 并解析结果，作为直接抓取失败时的兜底。"""
        if not PLAYWRIGHT_AVAILABLE:
            return []
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.set_default_timeout(30000)
                page.goto(search_url, wait_until="networkidle")
                page.wait_for_selector("li.b_algo", timeout=10000)
                html_content = page.content()
                browser.close()
            return self._parse_bing_results(html_content)
        except Exception as e:
            save_exception(
                e,
                module="jarvis_tools.search_web",
                function="_search_bing_with_playwright",
            )
            PrettyOutput.auto_print(f"❌ Playwright 搜索失败: {e}")
            return []

    def execute(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes the web search.

        先并行聚合 StackOverflow / GitHub / 360 多源结果，无结果时回退 Bing。
        Supports site-specific search.
        """
        query = args.get("query")
        agent = args.get("agent")

        if not query:
            return {"stdout": "", "stderr": "缺少查询参数。", "success": False}

        if not isinstance(agent, Agent) or not agent.model:
            return {
                "stdout": "",
                "stderr": "Agent或Agent模型未找到。",
                "success": False,
            }

        # 提取可选参数
        site = args.get("site")

        return self._fallback_search(query=query, agent=agent, site=site)

    @staticmethod
    def check() -> bool:
        """Check if the tool is available."""
        return True
