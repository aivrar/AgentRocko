"""Public search-engine profiles for provider-neutral web search.

Engine differences live here as data. Transports and parsing stay in
``web_search_providers``. A similar public engine is another row, not a
new scraper or tool. Profiles use current public browser search templates;
official or self-hosted APIs remain a separate transport.
"""
from __future__ import annotations

from dataclasses import dataclass

TRANSPORT_HTTP = "http"
TRANSPORT_BROWSER = "browser"
TRANSPORT_API = "api"

DEFAULT_SEARCH_PROVIDER = "duckduckgo"

# Unofficial or retired JSON/API aliases. These names are not engines.
UNSUPPORTED_API_ALIASES = frozenset({
    "google_cse",
    "bing_web",
})

_CHALLENGE_MARKERS = (
    "captcha",
    "recaptcha",
    "unusual traffic",
    "verify you are human",
    "are you a robot",
    "before you continue",
    "/httpservice/retry/enablejs",
    "/sorry/",
    "cf-chl-",
)


@dataclass(frozen=True)
class SearchEngineProfile:
    """Declarative first-page profile for one public search engine."""

    id: str
    transports: frozenset[str]
    results_url: str
    query_param: str = "q"
    unwrap_keys: tuple[str, ...] = ()
    unwrap_host_suffixes: tuple[str, ...] = ()
    chrome_host_suffixes: tuple[str, ...] = ()
    freshness_param: str = ""
    freshness_values: tuple[tuple[str, str], ...] = ()
    challenge_markers: tuple[str, ...] = _CHALLENGE_MARKERS
    static_query: tuple[tuple[str, str], ...] = ()


def _browser(*suffixes: str) -> frozenset[str]:
    return frozenset((TRANSPORT_BROWSER, *suffixes))


ENGINE_PROFILES: dict[str, SearchEngineProfile] = {
    profile.id: profile
    for profile in (
        SearchEngineProfile(
            id="duckduckgo",
            transports=frozenset({TRANSPORT_HTTP, TRANSPORT_BROWSER}),
            results_url="https://html.duckduckgo.com/html/",
            unwrap_keys=("uddg",),
            unwrap_host_suffixes=("duckduckgo.com",),
            chrome_host_suffixes=("duckduckgo.com", "duck.com"),
            freshness_param="df",
            freshness_values=(
                ("day", "d"),
                ("week", "w"),
                ("month", "m"),
                ("year", "y"),
            ),
        ),
        SearchEngineProfile(
            id="google",
            transports=_browser(),
            results_url="https://www.google.com/search",
            unwrap_keys=("q", "url"),
            unwrap_host_suffixes=("google.com",),
            chrome_host_suffixes=(
                "google.com",
                "googleusercontent.com",
                "gstatic.com",
            ),
            freshness_param="tbs",
            freshness_values=(
                ("day", "qdr:d"),
                ("week", "qdr:w"),
                ("month", "qdr:m"),
                ("year", "qdr:y"),
            ),
        ),
        SearchEngineProfile(
            id="bing",
            transports=_browser(),
            results_url="https://www.bing.com/search",
            unwrap_keys=("u", "url", "r"),
            unwrap_host_suffixes=("bing.com",),
            chrome_host_suffixes=(
                "bing.com",
                "live.com",
                "microsoftonline.com",
            ),
        ),
        SearchEngineProfile(
            id="brave",
            transports=_browser(),
            results_url="https://search.brave.com/search",
            unwrap_keys=("url",),
            unwrap_host_suffixes=("search.brave.com",),
            chrome_host_suffixes=("search.brave.com",),
        ),
        SearchEngineProfile(
            id="startpage",
            transports=_browser(),
            results_url="https://www.startpage.com/sp/search",
            query_param="query",
            unwrap_keys=("url",),
            unwrap_host_suffixes=("startpage.com",),
            chrome_host_suffixes=("startpage.com",),
        ),
        SearchEngineProfile(
            id="mojeek",
            transports=_browser(),
            results_url="https://www.mojeek.com/search",
            unwrap_keys=("url",),
            unwrap_host_suffixes=("mojeek.com",),
            chrome_host_suffixes=("mojeek.com",),
        ),
        SearchEngineProfile(
            id="kagi",
            transports=_browser(),
            results_url="https://kagi.com/search",
            unwrap_keys=("u", "url"),
            unwrap_host_suffixes=("kagi.com",),
            chrome_host_suffixes=("kagi.com",),
        ),
        SearchEngineProfile(
            id="aol",
            transports=_browser(),
            results_url="https://search.aol.com/aol/search",
            unwrap_keys=("url", "u", "r"),
            unwrap_host_suffixes=("aol.com",),
            chrome_host_suffixes=("aol.com",),
        ),
        SearchEngineProfile(
            id="ask",
            transports=_browser(),
            results_url="https://www.ask.com/web",
            unwrap_keys=("url", "u", "r"),
            unwrap_host_suffixes=("ask.com",),
            chrome_host_suffixes=("ask.com",),
        ),
        SearchEngineProfile(
            id="baidu",
            transports=_browser(),
            results_url="https://www.baidu.com/s",
            query_param="wd",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("baidu.com",),
            chrome_host_suffixes=("baidu.com", "bdstatic.com"),
            static_query=(("ie", "utf-8"),),
        ),
        SearchEngineProfile(
            id="daum",
            transports=_browser(),
            results_url="https://search.daum.net/search",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("daum.net",),
            chrome_host_suffixes=("daum.net", "kakaocdn.net"),
            static_query=(("w", "tot"),),
        ),
        SearchEngineProfile(
            id="ecosia",
            transports=_browser(),
            results_url="https://www.ecosia.org/search",
            unwrap_keys=("url", "u", "r"),
            unwrap_host_suffixes=("ecosia.org",),
            chrome_host_suffixes=("ecosia.org",),
        ),
        SearchEngineProfile(
            id="freespoke",
            transports=_browser(),
            results_url="https://freespoke.com/search/web",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("freespoke.com",),
            chrome_host_suffixes=("freespoke.com",),
        ),
        SearchEngineProfile(
            id="info",
            transports=_browser(),
            results_url="https://www.info.com/serp",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("info.com",),
            chrome_host_suffixes=("info.com",),
        ),
        SearchEngineProfile(
            id="karma",
            transports=_browser(),
            results_url="https://karmasearch.org/search",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("karmasearch.org",),
            chrome_host_suffixes=("karmasearch.org",),
        ),
        SearchEngineProfile(
            id="lilo",
            transports=_browser(),
            results_url="https://search.lilo.org/",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("lilo.org",),
            chrome_host_suffixes=("lilo.org",),
        ),
        SearchEngineProfile(
            id="mailru",
            transports=_browser(),
            results_url="https://go.mail.ru/search",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("mail.ru",),
            chrome_host_suffixes=("mail.ru", "imgsmail.ru"),
        ),
        SearchEngineProfile(
            id="naver",
            transports=_browser(),
            results_url="https://search.naver.com/search.naver",
            query_param="query",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("naver.com",),
            chrome_host_suffixes=("naver.com", "pstatic.net"),
            static_query=(("ie", "utf8"),),
        ),
        SearchEngineProfile(
            id="nona",
            transports=_browser(),
            results_url="https://www.nona.de/",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("nona.de",),
            chrome_host_suffixes=("nona.de",),
        ),
        SearchEngineProfile(
            id="oceanhero",
            transports=_browser(),
            results_url="https://oceanhero.today/web",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("oceanhero.today",),
            chrome_host_suffixes=("oceanhero.today",),
        ),
        SearchEngineProfile(
            id="panda",
            transports=_browser(),
            results_url="https://panda-search.org/search/",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("panda-search.org",),
            chrome_host_suffixes=("panda-search.org",),
        ),
        SearchEngineProfile(
            id="privacywall",
            transports=_browser(),
            results_url="https://www.privacywall.org/search/secure/",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("privacywall.org",),
            chrome_host_suffixes=("privacywall.org",),
        ),
        SearchEngineProfile(
            id="quendu",
            transports=_browser(),
            results_url="https://www.quendu.com/search",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("quendu.com",),
            chrome_host_suffixes=("quendu.com",),
        ),
        SearchEngineProfile(
            id="qwant",
            transports=_browser(),
            results_url="https://www.qwant.com/",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("qwant.com",),
            chrome_host_suffixes=("qwant.com",),
            static_query=(("t", "web"),),
        ),
        SearchEngineProfile(
            id="seznam",
            transports=_browser(),
            results_url="https://search.seznam.cz/",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("seznam.cz",),
            chrome_host_suffixes=("seznam.cz", "seznamcdn.cz"),
        ),
        SearchEngineProfile(
            id="so360",
            transports=_browser(),
            results_url="https://www.so.com/s",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("so.com",),
            chrome_host_suffixes=("so.com", "360.cn"),
            static_query=(("ie", "utf-8"),),
        ),
        SearchEngineProfile(
            id="sogou",
            transports=_browser(),
            results_url="https://www.sogou.com/web",
            query_param="query",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("sogou.com",),
            chrome_host_suffixes=("sogou.com", "sogoucdn.com"),
            static_query=(("ie", "utf8"),),
        ),
        SearchEngineProfile(
            id="swisscows",
            transports=_browser(),
            results_url="https://swisscows.com/web",
            query_param="query",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("swisscows.com",),
            chrome_host_suffixes=("swisscows.com",),
        ),
        SearchEngineProfile(
            id="yahoo",
            transports=_browser(),
            results_url="https://search.yahoo.com/search",
            query_param="p",
            unwrap_keys=("url", "u", "r"),
            unwrap_host_suffixes=("yahoo.com",),
            chrome_host_suffixes=("yahoo.com", "yimg.com"),
            static_query=(("ei", "UTF-8"),),
        ),
        SearchEngineProfile(
            id="yandex",
            transports=_browser(),
            results_url="https://yandex.com/search/",
            query_param="text",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("yandex.com",),
            chrome_host_suffixes=("yandex.com", "yastatic.net"),
        ),
        SearchEngineProfile(
            id="yep",
            transports=_browser(),
            results_url="https://yep.com/web",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("yep.com",),
            chrome_host_suffixes=("yep.com",),
        ),
        SearchEngineProfile(
            id="you",
            transports=_browser(),
            results_url="https://you.com/search",
            unwrap_keys=("url", "u", "target"),
            unwrap_host_suffixes=("you.com",),
            chrome_host_suffixes=("you.com",),
            static_query=(("tbm", "web"),),
        ),
    )
}


def implemented_provider_ids() -> list[str]:
    return sorted(ENGINE_PROFILES)
