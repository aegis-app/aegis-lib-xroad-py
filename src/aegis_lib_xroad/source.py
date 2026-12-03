"""交通量API の巡回 (取得 → 解釈 → 検知) (Python 版)。

Node 版 aegis-lib-xroad の source.ts の移植。取得は共有基盤
(aegis-lib-core) の fetch_json を使う。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from aegis_lib_core import fetch_json as _core_fetch_json
from aegis_lib_core import log_warn

from .baseline import TrafficBaselineStore
from .convert import build_xroad_measure_url, latest_time_code, parse_xroad_measure
from .types import TrafficAnomalyDraft, XroadObservation

FetchJson = Callable[[str], object]


def _fetch_json_default(url: str) -> object:
    return _core_fetch_json(url, label="交通量API")


@dataclass
class XroadFetchResult:
    observations: list[XroadObservation]
    skipped: int
    truncated: bool


class XroadSource:
    def __init__(
        self,
        *,
        fetch_json: FetchJson | None = None,
        road_type: str | None = None,
        lag_minutes: int = 30,
    ) -> None:
        self._fetch_json = fetch_json if fetch_json is not None else _fetch_json_default
        self._road_type = road_type
        self._lag_minutes = lag_minutes

    def measure_url(self, layer: str, **req: object) -> str:
        return build_xroad_measure_url(
            layer,
            time_code=req.get("time_code"),  # type: ignore[arg-type]
            from_time_code=req.get("from_time_code"),  # type: ignore[arg-type]
            to_time_code=req.get("to_time_code"),  # type: ignore[arg-type]
            road_type=self._road_type or "3",
            bbox=req.get("bbox"),  # type: ignore[arg-type]
            point_id=req.get("point_id"),  # type: ignore[arg-type]
        )

    def fetch_observations(
        self,
        *,
        time_code: int | None = None,
        from_time_code: int | None = None,
        to_time_code: int | None = None,
        bbox: tuple[float, float, float, float] | None = None,
        point_id: str | None = None,
        layers: tuple[str, ...] = ("counter", "cctv"),
    ) -> XroadFetchResult:
        observations: list[XroadObservation] = []
        skipped = 0
        truncated = False
        for layer in layers:
            url = self.measure_url(
                layer,
                time_code=time_code,
                from_time_code=from_time_code,
                to_time_code=to_time_code,
                bbox=bbox,
                point_id=point_id,
            )
            parsed = parse_xroad_measure(self._fetch_json(url), layer)
            if not parsed.ok:
                raise ValueError(
                    f"交通量APIの応答を解釈できませんでした: {parsed.reason}"
                )
            page = parsed.value
            assert page is not None
            observations.extend(page.observations)
            skipped += page.skipped
            if (
                page.number_matched is not None
                and page.number_returned is not None
                and page.number_returned < page.number_matched
            ):
                truncated = True
                log_warn(
                    f"交通量API: {layer} の応答が件数上限で切り捨てられた可能性があります "
                    f"(一致 {page.number_matched} 件 / 返却 {page.number_returned} 件)",
                    "xroad",
                )
        observations.sort(key=lambda o: (o.point_id, o.time_code))
        return XroadFetchResult(
            observations=observations, skipped=skipped, truncated=truncated
        )

    def fetch_latest_observations(
        self, now: datetime | None = None, **req: object
    ) -> XroadFetchResult:
        from datetime import timezone

        now = now if now is not None else datetime.now(timezone.utc)
        return self.fetch_observations(
            time_code=latest_time_code(now, self._lag_minutes),
            bbox=req.get("bbox"),  # type: ignore[arg-type]
            point_id=req.get("point_id"),  # type: ignore[arg-type]
            layers=req.get("layers", ("counter", "cctv")),  # type: ignore[arg-type]
        )

    def fetch_and_detect(
        self, store: TrafficBaselineStore, **req: object
    ) -> tuple[XroadFetchResult, list[TrafficAnomalyDraft]]:
        result = self.fetch_observations(
            time_code=req.get("time_code"),  # type: ignore[arg-type]
            from_time_code=req.get("from_time_code"),  # type: ignore[arg-type]
            to_time_code=req.get("to_time_code"),  # type: ignore[arg-type]
            bbox=req.get("bbox"),  # type: ignore[arg-type]
            point_id=req.get("point_id"),  # type: ignore[arg-type]
            layers=req.get("layers", ("counter", "cctv")),  # type: ignore[arg-type]
        )
        drafts: list[TrafficAnomalyDraft] = []
        for obs in result.observations:
            drafts.extend(store.observe(obs))
        return result, drafts
