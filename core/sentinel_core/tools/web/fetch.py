"""安全なページ取得(ADR 0119 の SSRF 対策)。web.fetch_page と検索の本文読みが使う。

守ること:
- http / https だけ。行き先の IP が内側(127.0.0.1・LAN・リンクローカルなど)なら取りに行かない。
  コアの API(127.0.0.1:8765)や家の機器を、ページや検索結果の URL 経由で叩かせないため
- 転送(リダイレクト)は自分でたどり、転送先も毎回同じ確認をする(最大3回)
- Cookie は送らない。大きさ(既定 1MB)と時間(既定 5 秒)で打ち切る
- HTML とテキストだけを読む(PDF・画像・実行ファイルなどは読まない)

残る穴: 名前解決の確認と実際の接続の間に DNS の答えを変える攻撃(DNS rebinding)は防げない。
個人の PC で、マスターや検索結果が示した URL だけを読む使い方なので、今は受け入れる
(FUTURE_IDEAS: 接続先 IP を固定する transport)。
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from sentinel_core.tools.web.sanitize import clean_text, html_to_text

# 名前解決の関数(ホスト名 → IP の並び)。テストでは差し替える
Resolver = Callable[[str], Awaitable[list[str]]]

# 読む中身の種類(Content-Type の前半)
_TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
_MAX_REDIRECTS = 3
# サイトに名乗る名前。個人の情報は入れない
USER_AGENT = "Mozilla/5.0 (compatible; SENTINEL/0.1; +personal desktop assistant)"
_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([A-Za-z0-9_\-]+)""", re.IGNORECASE)


class FetchError(Exception):
    """取りに行けなかった・読めなかった。文はそのまま記録と画面の知らせに使う。"""


@dataclass(frozen=True)
class FetchedPage:
    url: str  # 頼まれた URL
    final_url: str  # 転送をたどった先(出典として見せるのはこちら)
    title: str
    text: str  # 掃除済みの本文(切り詰めは呼ぶ側)


async def system_resolver(host: str) -> list[str]:
    """OS の名前解決で、ホスト名の IP をすべて返す。"""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _is_public_ip(raw: str) -> bool:
    """インターネット上の普通のアドレスか(内側・予約・マルチキャストは False)。"""
    try:
        ip = ipaddress.ip_address(raw.split("%")[0])  # IPv6 のゾーン(%eth0 など)は外す
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped  # ::ffff:127.0.0.1 のような書き方で内側を指すのを防ぐ
    return ip.is_global and not ip.is_multicast


async def check_url(url: str, resolver: Resolver) -> None:
    """取りに行ってよい URL か確かめる。だめなら FetchError。"""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise FetchError(f"http / https 以外の URL は読みません: {parts.scheme or '(なし)'}")
    host = parts.hostname
    if not host:
        raise FetchError("URL にホスト名がありません")
    if parts.username or parts.password:
        raise FetchError("ID やパスワードを含む URL は読みません")
    try:
        addrs = await resolver(host)
    except (OSError, UnicodeError) as e:
        raise FetchError(f"ホスト名を引けませんでした: {host}") from e
    if not addrs:
        raise FetchError(f"ホスト名を引けませんでした: {host}")
    # 1つでも内側のアドレスが混ざっていたら読まない(どれに接続するかは選べないため)
    if not all(_is_public_ip(a) for a in addrs):
        raise FetchError(f"内側のアドレスには取りに行きません: {host}")


def _decode(body: bytes, content_type: str) -> str:
    """文字コードを決めて文字列にする: ヘッダの charset → HTML の meta → UTF-8。"""
    m = re.search(r"charset\s*=\s*[\"']?([A-Za-z0-9_\-]+)", content_type, re.IGNORECASE)
    charset = m.group(1) if m else None
    if charset is None:
        mm = _META_CHARSET.search(body[:4096])
        charset = mm.group(1).decode("ascii", "ignore") if mm else None
    try:
        return body.decode(charset or "utf-8", errors="replace")
    except LookupError:  # 知らない文字コード名
        return body.decode("utf-8", errors="replace")


class SafeFetcher:
    def __init__(
        self,
        *,
        timeout_sec: float = 5,
        max_bytes: int = 1_000_000,
        resolver: Resolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._timeout = timeout_sec
        self._max_bytes = max_bytes
        self._resolver = resolver or system_resolver
        # 転送は自分でたどる(follow_redirects=False)。Cookie は持たない(リクエストごとに捨てる)
        self._client = httpx.AsyncClient(
            timeout=timeout_sec,
            follow_redirects=False,
            transport=transport,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "ja,en;q=0.7"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch(self, url: str) -> FetchedPage:
        """ページを取ってきて、掃除済みの本文にする。全体で timeout_sec を超えたら打ち切る。"""
        try:
            return await asyncio.wait_for(self._fetch(url), timeout=self._timeout)
        except TimeoutError as e:
            raise FetchError(f"{self._timeout:g} 秒で読み終わりませんでした") from e

    async def _fetch(self, url: str) -> FetchedPage:
        current = url
        for _ in range(_MAX_REDIRECTS + 1):
            await check_url(current, self._resolver)
            try:
                async with self._client.stream("GET", current) as resp:
                    # 前の応答の Cookie を次の要求に持ち越さない
                    self._client.cookies.clear()
                    if resp.is_redirect:
                        location = resp.headers.get("location")
                        if not location:
                            raise FetchError("転送先が書かれていません")
                        current = urljoin(current, location)
                        continue
                    if resp.status_code >= 400:
                        raise FetchError(f"HTTP {resp.status_code}")
                    content_type = resp.headers.get("content-type", "")
                    if not content_type.lower().startswith(_TEXT_TYPES):
                        raise FetchError(f"文書ではないので読みません: {content_type or '不明'}")
                    body = await self._read_limited(resp)
            except httpx.HTTPError as e:
                raise FetchError(f"読めませんでした: {type(e).__name__}") from e
            text = _decode(body, content_type)
            if content_type.lower().startswith("text/plain"):
                return FetchedPage(url, current, "", clean_text(text))
            title, body_text = html_to_text(text)
            return FetchedPage(url, current, title, body_text)
        raise FetchError(f"転送が {_MAX_REDIRECTS} 回を超えました")

    async def _read_limited(self, resp: httpx.Response) -> bytes:
        """max_bytes までだけ読む(大きなページで記憶を使い切らない)。超えた分は捨てる。"""
        chunks: list[bytes] = []
        size = 0
        async for chunk in resp.aiter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size >= self._max_bytes:
                break
        return b"".join(chunks)[: self._max_bytes]
