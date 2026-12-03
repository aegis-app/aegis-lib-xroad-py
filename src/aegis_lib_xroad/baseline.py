"""交通量ベースラインと異常検知 (Python 版)。

Node 版 aegis-lib-xroad の baseline.ts の移植。判定の作法は
Node 版と同一 (評価→標本追加の順、ベースライン不足は判定
不能、下限未満の平常値は異常にしない、欠測方向は標本に
入れず継続も切る)。

📌 JS 互換の要点:
- 比率の丸めは JS の Math.round (正数で .5 は切り上げ) を
  floor(x*1000 + 0.5) で再現する
- 中央値は偶数件で中央2値の平均 (80.5 のような .5 を返す)
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from .convert import (
    build_xroad_measure_url,
    day_key_of_time_code,
    prev_time_code,
    time_code_parts,
    time_code_to_iso,
    weekday_of_time_code,
)
from .types import TrafficAnomalyDraft, XroadObservation, XroadPointInfo

_DIRECTIONS = ("up", "down")


def round_ratio(r: float) -> float:
    return math.floor(r * 1000 + 0.5) / 1000


def median_of(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


class TrafficBaselineStore:
    """呼び出し側が保持するベースライン + 継続判定の状態。"""

    def __init__(
        self,
        *,
        window_days: int = 28,
        min_samples: int = 8,
        min_days: int = 2,
        typical_floor: float = 10,
        ratio_threshold: float = 0.4,
        sustain_slots: int = 2,
        max_samples_per_bucket: int = 96,
    ) -> None:
        self._window_days = window_days
        self._min_samples = min_samples
        self._min_days = min_days
        self._typical_floor = typical_floor
        self._ratio_threshold = ratio_threshold
        self._sustain_slots = sustain_slots
        self._max_samples_per_bucket = max_samples_per_bucket
        self._buckets: dict[str, list[dict]] = {}
        self._streaks: dict[str, dict] = {}
        self._last_fed: dict[str, int] = {}
        self._point_infos: dict[str, XroadPointInfo] = {}

    def set_point_info(self, info: XroadPointInfo) -> None:
        self._point_infos[info.point_id] = info

    @staticmethod
    def _bucket_key(point_id: str, direction: str, weekday: int, hour: int) -> str:
        return f"{point_id}|{direction}|{weekday}|{hour}"

    def typical_for(
        self, point_id: str, direction: str, weekday: int, hour: int
    ) -> dict | None:
        """平常時交通量。標本・日数が下限に届かなければ None。"""
        samples = self._buckets.get(
            self._bucket_key(point_id, direction, weekday, hour)
        )
        if not samples or len(samples) < self._min_samples:
            return None
        days = len({s["day"] for s in samples})
        if days < self._min_days:
            return None
        return {
            "typical": median_of([s["volume"] for s in samples]),
            "samples": len(samples),
            "days": days,
        }

    def observe(self, obs: XroadObservation) -> list[TrafficAnomalyDraft]:
        drafts: list[TrafficAnomalyDraft] = []
        weekday = weekday_of_time_code(obs.time_code)
        hour = time_code_parts(obs.time_code)[3]
        for direction in _DIRECTIONS:
            state_key = f"{obs.point_id}|{direction}"
            dir_obs = obs.up if direction == "up" else obs.down
            if dir_obs is None:
                self._streaks.pop(state_key, None)
                continue
            last = self._last_fed.get(state_key)
            if last is not None and obs.time_code <= last:
                continue
            stats = self.typical_for(obs.point_id, direction, weekday, hour)
            draft: TrafficAnomalyDraft | None = None
            if stats is not None and stats["typical"] >= self._typical_floor:
                ratio = dir_obs.volume / stats["typical"]
                if ratio <= self._ratio_threshold:
                    prev = self._streaks.get(state_key)
                    if prev and prev["lastTimeCode"] == prev_time_code(obs.time_code):
                        streak = {
                            "lastTimeCode": obs.time_code,
                            "count": prev["count"] + 1,
                            "startTimeCode": prev["startTimeCode"],
                        }
                    else:
                        streak = {
                            "lastTimeCode": obs.time_code,
                            "count": 1,
                            "startTimeCode": obs.time_code,
                        }
                    self._streaks[state_key] = streak
                    if streak["count"] >= self._sustain_slots:
                        info = self._point_infos.get(obs.point_id)
                        draft = TrafficAnomalyDraft(
                            kind="traffic-anomaly",
                            key=(
                                f"traffic-anomaly:{obs.point_id}:{direction}:"
                                f"{streak['startTimeCode']}"
                            ),
                            point_id=obs.point_id,
                            direction=direction,
                            road_name=info.road_name if info else None,
                            municipality=info.municipality if info else None,
                            lat=obs.lat,
                            lon=obs.lon,
                            layer=obs.layer,
                            road_type=obs.road_type,
                            observed_volume=dir_obs.volume,
                            typical_volume=stats["typical"],
                            ratio=round_ratio(ratio),
                            baseline_samples=stats["samples"],
                            baseline_days=stats["days"],
                            streak_start_at=time_code_to_iso(streak["startTimeCode"]),
                            streak_slots=streak["count"],
                            observed_at=obs.observed_at,
                            time=obs.observed_at,
                            source_url=build_xroad_measure_url(
                                obs.layer,
                                time_code=obs.time_code,
                                point_id=obs.point_id,
                            ),
                        )
                else:
                    self._streaks.pop(state_key, None)
            else:
                self._streaks.pop(state_key, None)
            self._add_sample(obs, direction, dir_obs.volume)
            self._last_fed[state_key] = obs.time_code
            if draft is not None:
                drafts.append(draft)
        return drafts

    def _add_sample(self, obs: XroadObservation, direction: str, volume: float) -> None:
        weekday = weekday_of_time_code(obs.time_code)
        hour = time_code_parts(obs.time_code)[3]
        key = self._bucket_key(obs.point_id, direction, weekday, hour)
        day = day_key_of_time_code(obs.time_code)
        cutoff = (date.fromisoformat(day) - timedelta(days=self._window_days)).isoformat()
        samples = [s for s in self._buckets.get(key, []) if s["day"] >= cutoff]
        samples.append({"day": day, "volume": volume})
        while len(samples) > self._max_samples_per_bucket:
            samples.pop(0)
        self._buckets[key] = samples

    def to_json(self) -> dict:
        return {
            "version": 1,
            "options": {
                "windowDays": self._window_days,
                "minSamples": self._min_samples,
                "minDays": self._min_days,
                "typicalFloor": self._typical_floor,
                "ratioThreshold": self._ratio_threshold,
                "sustainSlots": self._sustain_slots,
                "maxSamplesPerBucket": self._max_samples_per_bucket,
            },
            "buckets": [[k, v] for k, v in self._buckets.items()],
            "streaks": [[k, v] for k, v in self._streaks.items()],
            "lastFed": [[k, v] for k, v in self._last_fed.items()],
            "pointInfos": [i.to_dict() for i in self._point_infos.values()],
        }

    @classmethod
    def from_json(cls, data: object) -> "TrafficBaselineStore":
        if not isinstance(data, dict):
            raise ValueError("TrafficBaselineStore の状態形式が不正です")
        opts = data.get("options") or {}
        store = cls(
            window_days=opts.get("windowDays", 28),
            min_samples=opts.get("minSamples", 8),
            min_days=opts.get("minDays", 2),
            typical_floor=opts.get("typicalFloor", 10),
            ratio_threshold=opts.get("ratioThreshold", 0.4),
            sustain_slots=opts.get("sustainSlots", 2),
            max_samples_per_bucket=opts.get("maxSamplesPerBucket", 96),
        )
        for k, v in data.get("buckets") or []:
            store._buckets[k] = v
        for k, v in data.get("streaks") or []:
            store._streaks[k] = v
        for k, v in data.get("lastFed") or []:
            store._last_fed[k] = v
        for info in data.get("pointInfos") or []:
            store._point_infos[info["pointId"]] = XroadPointInfo(
                point_id=info["pointId"],
                road_name=info.get("roadName"),
                municipality=info.get("municipality"),
            )
        return store
