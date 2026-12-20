"""PC の様子(CPU・RAM・GPU・VRAM、モデルの GPU 載り、返事の速さ)。HUD テーマ PR3(ADR 0128)。

チャット窓の上の帯に小さなリングを4つ出し、GET /v1/system/vitals を2秒ごとに見に来る。
ここでは、その1回分の「今の様子」を作る。

なぜ見せるか: この PC の GPU(RTX 4060 Ti 8GB)は LLM とアバターとブラウザで取り合いになる。
返事が遅いときに「VRAM が埋まってモデルが CPU にはみ出した」のか「CPU が忙しい」のかが、
数字を見ればすぐ分かるようにするため(返事の速さの計測 = MAINTENANCE.md「返事の速さ」の続き)。

軽さの約束:
- 画面が何個見に来ても、作り直すのは min_interval_sec に1回だけ(それまでは前の答えを返す)
- CPU は psutil.cpu_percent(interval=None)。前回呼んでからの平均なので、待たずに返る
- GPU は NVIDIA の公式ライブラリ(nvidia-ml-py = pynvml)。無い・NVIDIA でない PC では
  GPU と VRAM を null にして、理由を gpu_note に入れる(画面はそのリングを「—」にする)
- Ollama には /api/ps を 0.5 秒だけ聞く(返事の計測で使っている model_status と同じ)
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import statistics
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger("sentinel.vitals")

GB = 1024**3

# モデルの様子を聞く関数(OpenAICompatClient.model_status)。分からなければ None を返す
ModelStatus = Callable[[str], Awaitable[dict[str, Any] | None]]
# 今のモデル名(ChatService.active_model)
ActiveModel = Callable[[], str]
# 段階ごとの時間がある観測ログ(Store.recent_timings)
RecentTimings = Callable[[int], list[dict[str, Any]]]


@dataclass(frozen=True)
class VitalsConfig:
    """config の vitals 節。意味は MAINTENANCE.md「HUD テーマ」→「PC の様子」。"""

    poll_sec: float = 2.0  # 画面が見に来る間隔(画面へそのまま伝える)
    warn_percent: float = 80.0  # これ以上でリングを琥珀色にする
    speed_turns: int = 5  # 返事の速さを平均する、直近の返事の数
    gpu: bool = True  # NVIDIA の GPU を読む(オフなら GPU・VRAM は出さない)
    min_interval_sec: float = 1.0  # この間に何度聞かれても、作り直さず前の答えを返す

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> VitalsConfig:
        return cls(
            poll_sec=max(0.5, float(d.get("poll_sec", 2))),
            warn_percent=float(d.get("warn_percent", 80)),
            speed_turns=max(1, int(d.get("speed_turns", 5))),
            gpu=bool(d.get("gpu", True)),
            min_interval_sec=max(0.0, float(d.get("min_interval_sec", 1.0))),
        )


class GpuReader:
    """NVIDIA の GPU 使用率と VRAM を読む。読めなければ note に理由を残して None を返す。

    pynvml の初期化は1回だけ(毎回やると数十ミリ秒かかる)。失敗したら二度と試さない。
    """

    def __init__(self, enabled: bool = True) -> None:
        self.note: str | None = None
        self._nvml: Any = None
        self._handle: Any = None
        self._name: str | None = None
        self._tried = False
        if not enabled:
            self.note = "off"
            self._tried = True

    def _init(self) -> None:
        self._tried = True
        try:
            import pynvml
        except ImportError:
            self.note = "nvml_missing"  # pip install nvidia-ml-py が要る
            return
        try:
            pynvml.nvmlInit()
            if pynvml.nvmlDeviceGetCount() < 1:
                self.note = "no_gpu"
                return
            self._handle = pynvml.nvmlDeviceGetHandleByIndex(0)  # GPU は1枚の前提(この PC)
            name = pynvml.nvmlDeviceGetName(self._handle)
            self._name = name.decode() if isinstance(name, bytes) else str(name)
            self._nvml = pynvml
        except Exception as e:  # ドライバが無い・NVIDIA でない など
            log.info("GPU の様子は読めません(%s)。GPU と VRAM のリングは出しません", e)
            self.note = "no_gpu"

    def read(self) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """(gpu, vram) の2つ。読めなければ None。"""
        if not self._tried:
            self._init()
        if self._nvml is None:
            return None
        nv = self._nvml
        try:
            util = nv.nvmlDeviceGetUtilizationRates(self._handle)
            mem = nv.nvmlDeviceGetMemoryInfo(self._handle)
            temp: int | None = None
            with contextlib.suppress(Exception):  # 温度は読めない GPU もある。無くても困らない
                temp = int(nv.nvmlDeviceGetTemperature(self._handle, nv.NVML_TEMPERATURE_GPU))
        except Exception as e:
            log.debug("GPU の様子を読めませんでした: %s", e)
            return None
        total = int(mem.total) or 1
        gpu = {"percent": float(util.gpu), "name": self._name, "temp_c": temp}
        vram = {
            "percent": round(int(mem.used) * 100 / total, 1),
            "used_gb": round(int(mem.used) / GB, 2),
            "total_gb": round(total / GB, 2),
        }
        return gpu, vram

    def close(self) -> None:
        if self._nvml is not None:
            with contextlib.suppress(Exception):
                self._nvml.nvmlShutdown()
            self._nvml = None


def reply_speed(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """直近の返事から「最初の字までの秒数」と「1秒に作れた字の数(トークン/秒)」の平均。

    - 最初の字 = marks.first_token(画面に最初の字が出た時刻。記憶・検索の待ちも含む)
    - トークン/秒 = completion_tokens ÷ (llm_done − llm_first)。LLM が字を出し続けた速さ。
      ここが急に落ちたら、モデルが CPU にはみ出している(GPU 載りの割合と合わせて見る)
    エラーの返事・数字が欠けた返事は数えない。1つも無ければ None。
    """
    firsts: list[float] = []
    speeds: list[float] = []
    for r in rows:
        if r.get("error"):
            continue
        marks: dict[str, Any] = (r.get("timings") or {}).get("marks") or {}
        first = marks.get("first_token")
        if isinstance(first, int | float) and first > 0:
            firsts.append(first / 1000)
        tokens = r.get("completion_tokens")
        start, done = marks.get("llm_first"), marks.get("llm_done")
        if (
            isinstance(tokens, int)
            and tokens > 0
            and isinstance(start, int | float)
            and isinstance(done, int | float)
            and done > start
        ):
            speeds.append(tokens / ((done - start) / 1000))
    if not firsts and not speeds:
        return None
    return {
        # 平均ではなく中央値: 読み込み直しの1回(10秒超え)に引っぱられないように
        "first_char_sec": round(statistics.median(firsts), 2) if firsts else None,
        "tokens_per_sec": round(statistics.median(speeds), 1) if speeds else None,
        "turns": max(len(firsts), len(speeds)),
    }


class VitalsService:
    """GET /v1/system/vitals の答えを作る係。何度呼ばれても min_interval_sec に1回だけ作り直す。"""

    def __init__(
        self,
        cfg: VitalsConfig,
        *,
        model_status: ModelStatus | None = None,
        active_model: ActiveModel | None = None,
        recent_timings: RecentTimings | None = None,
        gpu: GpuReader | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cfg = cfg
        self._model_status = model_status
        self._active_model = active_model
        self._recent_timings = recent_timings
        self._gpu = gpu or GpuReader(cfg.gpu)
        self._clock = clock
        self._last: dict[str, Any] | None = None
        self._last_at = 0.0
        self._lock = asyncio.Lock()
        # psutil.cpu_percent(interval=None) は「前回呼んでからの平均」。最初の1回は意味の無い 0 を
        # 返すので、ここで1回呼んで基準を作っておく
        with contextlib.suppress(Exception):
            import psutil  # type: ignore[import-untyped]

            psutil.cpu_percent(interval=None)

    async def snapshot(self) -> dict[str, Any]:
        async with self._lock:  # 同時に来ても作るのは1回
            now = self._clock()
            if self._last is not None and now - self._last_at < self.cfg.min_interval_sec:
                return self._last
            # psutil・pynvml・SQLite は止まる呼び出しなので、別スレッドで読む(会話を待たせない)
            local = await asyncio.to_thread(self._read_local)
            local["model"] = await self._read_model()
            local["at"] = datetime.now(UTC).isoformat(timespec="seconds")
            self._last, self._last_at = local, now
            return local

    def _read_local(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "poll_sec": self.cfg.poll_sec,
            "warn_percent": self.cfg.warn_percent,
            "cpu": None,
            "ram": None,
            "gpu": None,
            "vram": None,
            "gpu_note": None,
            "speed": None,
        }
        try:
            import psutil

            out["cpu"] = {"percent": float(psutil.cpu_percent(interval=None))}
            mem = psutil.virtual_memory()
            out["ram"] = {
                "percent": float(mem.percent),
                "used_gb": round((mem.total - mem.available) / GB, 2),
                "total_gb": round(mem.total / GB, 2),
            }
        except Exception as e:  # psutil が読めない環境でも、残りは返す
            log.debug("CPU・RAM を読めませんでした: %s", e)
        got = self._gpu.read()
        if got is not None:
            out["gpu"], out["vram"] = got
        else:
            out["gpu_note"] = self._gpu.note or "no_gpu"
        if self._recent_timings is not None:
            try:
                out["speed"] = reply_speed(self._recent_timings(self.cfg.speed_turns))
            except Exception as e:  # 観測ログが読めなくても様子は出す
                log.debug("返事の速さを読めませんでした: %s", e)
        return out

    async def _read_model(self) -> dict[str, Any] | None:
        """今のモデルが読み込まれているか・GPU に何割載っているか。Ollama 以外では None。"""
        if self._model_status is None or self._active_model is None:
            return None
        name = self._active_model()
        st = await self._model_status(name)
        if st is None:
            return None
        return {
            "name": name,
            "loaded": bool(st.get("loaded")),
            # 100 未満なら一部が CPU で動いている(はみ出し)。画面はモデルのリングを赤くする
            "gpu_percent": st.get("gpu_percent"),
        }

    def close(self) -> None:
        self._gpu.close()
