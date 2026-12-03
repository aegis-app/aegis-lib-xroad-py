"""交通量異常 (xROAD 常時観測交通量) の型 (Python 版)。

Node 版 aegis-lib-xroad の types.ts の移植。属性は snake_case
で保持し、to_dict() で Node 版と同一の camelCase 辞書を返す
(SPLIT-PLAN §7)。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class XroadDirectionObservation:
    """方向別の観測交通量 (台/5分)。"""

    volume: int
    small: int | None
    large: int | None
    unknown: int | None

    def to_dict(self) -> dict:
        return {
            "volume": self.volume,
            "small": self.small,
            "large": self.large,
            "unknown": self.unknown,
        }


@dataclass
class XroadObservation:
    """観測点の1観測 (5分値1スロット)。方向が欠測・機器異常の
    場合はその方向が None になる (0 とは区別する)。"""

    point_id: str
    layer: str  # "counter" | "cctv"
    road_type: str
    bureau_code: int | None
    lat: float
    lon: float
    time_code: int
    observed_at: str
    up: XroadDirectionObservation | None
    down: XroadDirectionObservation | None

    def to_dict(self) -> dict:
        return {
            "pointId": self.point_id,
            "layer": self.layer,
            "roadType": self.road_type,
            "bureauCode": self.bureau_code,
            "lat": self.lat,
            "lon": self.lon,
            "timeCode": self.time_code,
            "observedAt": self.observed_at,
            "up": self.up.to_dict() if self.up is not None else None,
            "down": self.down.to_dict() if self.down is not None else None,
        }


@dataclass
class XroadPointInfo:
    """観測点の付加情報 (路線名・所在市町村)。交通量API 自体は
    返さないため、呼び出し側マスタがある場合にだけ差し込む。"""

    point_id: str
    road_name: str | None
    municipality: str | None

    def to_dict(self) -> dict:
        return {
            "pointId": self.point_id,
            "roadName": self.road_name,
            "municipality": self.municipality,
        }


@dataclass
class TrafficAnomalyDraft:
    """交通量異常の下書き (Node 版 TrafficAnomalyDraft と同形)。"""

    kind: str
    key: str
    point_id: str
    direction: str  # "up" | "down"
    road_name: str | None
    municipality: str | None
    lat: float
    lon: float
    layer: str
    road_type: str
    observed_volume: int
    typical_volume: float
    ratio: float
    baseline_samples: int
    baseline_days: int
    streak_start_at: str
    streak_slots: int
    observed_at: str
    time: str
    source_url: str

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "key": self.key,
            "pointId": self.point_id,
            "direction": self.direction,
            "roadName": self.road_name,
            "municipality": self.municipality,
            "lat": self.lat,
            "lon": self.lon,
            "layer": self.layer,
            "roadType": self.road_type,
            "observedVolume": self.observed_volume,
            "typicalVolume": self.typical_volume,
            "ratio": self.ratio,
            "baselineSamples": self.baseline_samples,
            "baselineDays": self.baseline_days,
            "streakStartAt": self.streak_start_at,
            "streakSlots": self.streak_slots,
            "observedAt": self.observed_at,
            "time": self.time,
            "sourceUrl": self.source_url,
        }
