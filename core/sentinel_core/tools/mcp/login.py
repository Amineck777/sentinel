"""つなぐ先へのログイン(OAuth)と、トークンの保管(ADR 0133)。

流れ: 既定のブラウザで相手のログイン画面を開く → マスターが許可する →
ブラウザがこの PC の中だけの受け口(127.0.0.1)に合言葉を届ける → それをトークンに替える。
この手順そのものは自作せず、MCP の公式 SDK に任せる(守るべき決まりが多く、間違えやすいため)。

置き場所:
- 登録の ID と秘密の値、トークンの暗号の鍵 … OS の資格情報マネージャー
- トークン … データフォルダの connections/ に、上の鍵で暗号にして置く
  (資格情報マネージャーには1件 2,560 バイトの上限があり、トークンが入りきらないことがあるため)
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from sentinel_core.secret_store import get_secret, set_secret

if TYPE_CHECKING:
    from mcp.client.oauth import OAuthApp, ServerSettings, UserAuth

# トークンを暗号にする鍵の名前(資格情報マネージャーの中)
_STORE_KEY = "connections_store_key"
# この PC を使うのは1人なので、利用者の区別は決まった名前でよい
_USER = "local"


class LoginError(Exception):
    """ログインできなかった。文はそのまま画面に見せる。"""


@dataclass(frozen=True)
class Service:
    """つなぐ先の決まりごと(コードに書く。画面からは変えられない)。"""

    id: str
    url: str  # MCP サーバーの場所
    issuer: str  # ログインを受け持つサーバー
    scopes: tuple[str, ...]  # 頼む権限。使う道具に要る分だけにする
    params: dict[str, str]  # ログイン画面の URL に足すもの


class Login(Protocol):
    """ログインの係。テストでは偽物に差し替える。"""

    def client_id(self) -> str | None: ...

    def set_client(self, client_id: str | None, client_secret: str | None) -> None: ...

    async def state(self) -> str: ...

    async def login(self, timeout_sec: float) -> None: ...

    async def logout(self) -> None: ...

    def auth(self) -> Any: ...


class OAuthLogin:
    """公式 SDK を使うログインの係。"""

    def __init__(
        self,
        service: Service,
        folder: Path,
        *,
        get_key: Callable[[str], str | None] = get_secret,
        set_key: Callable[[str, str | None], None] = set_secret,
        open_url: Callable[[str], Awaitable[object]] | None = None,
    ) -> None:
        self._service = service
        self._folder = folder
        self._get_key = get_key
        self._set_key = set_key
        self._open_url = open_url  # None なら既定のブラウザ。テストで差し替える
        self._app: OAuthApp | None = None

    # --- 登録(クライアント ID と秘密の値) ---

    @property
    def _client_key(self) -> str:
        return f"connection_{self._service.id}_client"

    def _client(self) -> tuple[str, str] | None:
        raw = self._get_key(self._client_key)
        if not raw:
            return None
        try:
            got = json.loads(raw)
            return str(got["id"]), str(got["secret"])
        except (ValueError, KeyError, TypeError):
            return None  # 壊れていたら、入れていないのと同じに扱う

    def client_id(self) -> str | None:
        """保存してある登録の ID(秘密の値は返さない)。無ければ None。"""
        client = self._client()
        return client[0] if client else None

    def set_client(self, client_id: str | None, client_secret: str | None) -> None:
        """登録を保存する(None なら消す)。保存先が使えなければ SecretStoreError。"""
        value = (
            json.dumps({"id": client_id, "secret": client_secret})
            if client_id and client_secret
            else None
        )
        self._set_key(self._client_key, value)

    # --- ログイン ---

    def auth(self) -> UserAuth:
        """通信に付けるトークンの係。期限が近ければ、SDK がその場で取り直す。

        ここにはログイン画面を開く仕組みを渡さない。会話の途中で勝手にブラウザが開かないように、
        ログインするのは歯車の「つなぐ」を押したとき(login)だけにする。
        """
        return self._oauth_app().auth(self._service.url, user_id=_USER)

    async def state(self) -> str:
        """保存してあるトークンの様子(外へは問い合わせない)。

        disconnected(無い)/ connected(使える)/ expired(ログインし直しが要る)
        """
        from mcp.client.oauth import OAuthError

        if self._client() is None or self._get_key(_STORE_KEY) is None:
            return "disconnected"  # 一度もつないでいなければ、ファイルも作らない
        try:
            got = await self.auth().status()
        except OAuthError as e:
            raise LoginError("ログインの記録を読めませんでした。") from e
        return {"authorized": "connected", "expired": "expired"}.get(got.state, "disconnected")

    async def login(self, timeout_sec: float) -> None:
        """ブラウザでログインしてもらい、終わるまで待つ。だめなら LoginError。"""
        from mcp.client.oauth import OAuthError, authorize_in_browser

        if self._client() is None:
            raise LoginError("先に、クライアント ID とシークレットを保存してください。")
        if self._get_key(_STORE_KEY) is None:
            # 鍵は初めてつなぐときに作る。失くすとトークンは読めなくなるが、つなぎ直せばよい
            self._set_key(_STORE_KEY, secrets.token_hex(32))
            self._app = None
        auth = self.auth()
        try:
            await authorize_in_browser(auth, open_url=self._open_url, timeout=timeout_sec)
            granted = set((await auth.status()).scopes)
        except OAuthError as e:
            raise LoginError(_reason_text(e.reason, e.error_code)) from e
        # 許可の画面では、項目ごとにチェックを外せる。足りないまま「つながった」と見せない
        if granted and not granted.issuperset(self._service.scopes):
            await self.logout()
            raise LoginError(
                "許可が足りませんでした。許可の画面では、チェックをすべて付けたまま進めてください。"
            )

    async def logout(self) -> None:
        """トークンを消し、相手の側の許可も取り消す(つながらなければ、手元だけ消す)。"""
        from mcp.client.oauth import OAuthError

        if self._get_key(_STORE_KEY) is None:
            return
        try:
            await self.auth().delete_tokens()
        except OAuthError as e:
            raise LoginError("ログインの記録を消せませんでした。もう一度お試しください。") from e

    def _oauth_app(self) -> OAuthApp:
        from mcp.client.oauth import FileOAuthStore, OAuthApp

        if self._app is None:
            key = self._get_key(_STORE_KEY)
            if key is None:
                raise LoginError("まだつないでいません。")
            self._app = OAuthApp(
                "SENTINEL",
                store=FileOAuthStore(self._folder, encryption_key=key),
                # ポート 0 = 空いている番号を使う。受け口はログインの間だけ開く
                redirect_uri="http://127.0.0.1:0/{issuer_hash}/callback",
                server_settings=self._settings,
            )
        return self._app

    async def _settings(self, _context: Any) -> ServerSettings:
        """SDK に渡す設定。登録を入れ直したらすぐ効くように、毎回読み直す。"""
        from mcp.client.oauth import RegisteredClient, ServerSettings

        client = self._client()
        return ServerSettings(
            client=RegisteredClient(
                issuer=self._service.issuer, client_id=client[0], client_secret=client[1]
            )
            if client
            else None,
            scopes=list(self._service.scopes),
            authorization_params=dict(self._service.params),
        )


def _reason_text(reason: str, error_code: str | None) -> str:
    """ログインの失敗を、次に何をすればよいか分かる文にする。

    相手が送ってきた説明文は外部の文なので、画面には出さない(短い目印だけ添える)。
    """
    if reason == "access_denied":
        return "許可されませんでした。もう一度「つなぐ」を押し、ブラウザで許可してください。"
    if reason == "expired":
        return "時間内にログインが終わりませんでした。もう一度「つなぐ」を押してください。"
    if error_code in ("invalid_client", "unauthorized_client"):
        return "クライアント ID かシークレットが違うようです。入れ直してください。"
    if reason in ("network_error", "server_unavailable", "timeout"):
        return "ログインのサーバーにつながりませんでした。ネットの状態を確かめてください。"
    return f"ログインできませんでした({error_code or reason})。"
