"""交通量API (WFS) のリクエスト構築と GeoJSON 解釈 (Python 版)。

Node 版 aegis-lib-xroad の convert.ts の移植。URL のクエリ
符号化は Node の URLSearchParams (application/x-www-form-
urlencoded) とバイト単位で一致させる (sourceUrl を含む
出力の言語間契約のため)。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Generic, TypeVar

from aegis_lib_core import num_or_null

from .types import XroadDirectionObservation, XroadObservation

XROAD_WFS_URL = "https://api.jartic-open-traffic.org/geoserver"

XROAD_LAYER_TYPE_NAMES = {
    "counter": "t_travospublic_measure_5m",
    "cctv": "t_travospublic_measure_5m_img",
}

XROAD_DEFAULT_ROAD_TYPE = "3"

T = TypeVar("T")


@dataclass
class XroadParse(Generic[T]):
    ok: bool
    value: T | None = None
    reason: str | None = None


@dataclass
class XroadMeasurePage:
    observations: list[XroadObservation]
    skipped: int
    total_features: int | None
    number_matched: int | None
    number_returned: int | None

    def to_dict(self) -> dict:
        return {
            "observations": [o.to_dict() for o in self.observations],
            "skipped": self.skipped,
            "totalFeatures": self.total_features,
            "numberMatched": self.number_matched,
            "numberReturned": self.number_returned,
        }


def _form_encode(value: str) -> str:
    """URLSearchParams と同じ application/x-www-form-urlencoded
    符号化 (空白は '+'、安全文字は [A-Za-z0-9*-._])。"""
    out: list[str] = []
    for b in value.encode("utf-8"):
        c = chr(b)
        if c.isascii() and (c.isalnum() or c in "*-._"):
            out.append(c)
        elif b == 0x20:
            out.append("+")
        else:
            out.append(f"%{b:02X}")
    return "".join(out)


def build_xroad_measure_url(
    layer: str,
    *,
    time_code: int | None = None,
    from_time_code: int | None = None,
    to_time_code: int | None = None,
    road_type: str = XROAD_DEFAULT_ROAD_TYPE,
    bbox: tuple[float, float, float, float] | None = None,
    point_id: str | None = None,
) -> str:
    filters = [f"道路種別='{road_type}'"]
    if time_code is not None:
        filters.append(f"時間コード={time_code}")
    elif from_time_code is not None and to_time_code is not None:
        filters.append(f"時間コード>={from_time_code}")
        filters.append(f"時間コード<={to_time_code}")
    else:
        raise ValueError("時間コード (単一または範囲) の指定が必要です")
    if point_id is not None:
        filters.append(f"常時観測点コード={point_id}")
    if bbox is not None:
        min_lon, min_lat, max_lon, max_lat = bbox
        filters.append(
            f"BBOX(ジオメトリ,{min_lon},{min_lat},{max_lon},{max_lat},'EPSG:4326')"
        )
    params = [
        ("service", "WFS"),
        ("version", "2.0.0"),
        ("request", "GetFeature"),
        ("typeNames", XROAD_LAYER_TYPE_NAMES[layer]),
        ("srsName", "EPSG:4326"),
        ("outputFormat", "application/json"),
        ("exceptions", "application/json"),
        ("cql_filter", " AND ".join(filters)),
    ]
    query = "&".join(f"{_form_encode(k)}={_form_encode(v)}" for k, v in params)
    return f"{XROAD_WFS_URL}?{query}"


def time_code_parts(time_code: int) -> tuple[int, int, int, int, int]:
    s = f"{int(time_code):012d}"
    return (
        int(s[0:4]),
        int(s[4:6]),
        int(s[6:8]),
        int(s[8:10]),
        int(s[10:12]),
    )


def time_code_to_iso(time_code: int) -> str:
    y, mo, d, h, mi = time_code_parts(time_code)
    return f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:00+09:00"


def weekday_of_time_code(time_code: int) -> int:
    """曜日 (0=日曜〜6=土曜。JS の getUTCDay と同じ並び)。"""
    y, mo, d, _, _ = time_code_parts(time_code)
    return (date(y, mo, d).weekday() + 1) % 7


def weekday_of_day_num(day: int) -> int:
    """暦日 (YYYYMMDD の数値) の曜日 (0=日曜〜6=土曜)。"""
    return (date(day // 10000, (day // 100) % 100, day % 100).weekday() + 1) % 7


def day_key_of_time_code(time_code: int) -> str:
    y, mo, d, _, _ = time_code_parts(time_code)
    return f"{y:04d}-{mo:02d}-{d:02d}"


def _shift_time_code(time_code: int, minutes: int) -> int:
    y, mo, d, h, mi = time_code_parts(time_code)
    t = datetime(y, mo, d, h, mi) + timedelta(minutes=minutes)
    return int(f"{t.year:04d}{t.month:02d}{t.day:02d}{t.hour:02d}{t.minute:02d}")


def next_time_code(time_code: int) -> int:
    return _shift_time_code(time_code, 5)


def prev_time_code(time_code: int) -> int:
    return _shift_time_code(time_code, -5)


def latest_time_code(now: datetime, lag_minutes: int = 30) -> int:
    """現在時刻から「公表済みのはずの最新スロット」の時間コード。"""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    shifted = now.astimezone(timezone.utc) + timedelta(hours=9, minutes=-lag_minutes)
    floored = (shifted.minute // 5) * 5
    return int(
        f"{shifted.year:04d}{shifted.month:02d}{shifted.day:02d}"
        f"{shifted.hour:02d}{floored:02d}"
    )


def _flag_is_fault(v: object) -> bool:
    return v == "1" or v == 1


def _counter_direction(
    props: dict, side: str
) -> XroadDirectionObservation | None:
    if (
        _flag_is_fault(props.get(f"{side}・欠測"))
        or _flag_is_fault(props.get(f"{side}・停電"))
        or _flag_is_fault(props.get(f"{side}・ループ異常"))
        or _flag_is_fault(props.get(f"{side}・超音波異常"))
    ):
        return None
    small = num_or_null(props.get(f"{side}・小型交通量"))
    large = num_or_null(props.get(f"{side}・大型交通量"))
    unknown = num_or_null(props.get(f"{side}・車種判別不能交通量"))
    if small is None or large is None or unknown is None:
        return None
    return XroadDirectionObservation(
        volume=small + large + unknown,
        small=small,
        large=large,
        unknown=unknown,
    )


def _cctv_direction(props: dict, side: str) -> XroadDirectionObservation | None:
    total = num_or_null(props.get(f"{side}・自動車交通量（集計値）"))
    small = num_or_null(props.get(f"{side}・小型交通量（集計値）"))
    large = num_or_null(props.get(f"{side}・大型交通量（集計値）"))
    unknown = num_or_null(props.get(f"{side}・小型大型判別不能交通量（集計値）"))
    if total is not None:
        return XroadDirectionObservation(
            volume=total,
            small=small,
            large=large,
            unknown=unknown,
        )
    if small is None or large is None or unknown is None:
        return None
    return XroadDirectionObservation(
        volume=small + large + unknown,
        small=small,
        large=large,
        unknown=unknown,
    )


def parse_xroad_measure(data: object, layer: str) -> XroadParse[XroadMeasurePage]:
    if not isinstance(data, dict):
        return XroadParse(ok=False, reason="レスポンスが JSON オブジェクトではありません")
    features = data.get("features")
    if not isinstance(features, list):
        return XroadParse(ok=False, reason="features 配列がありません")
    observations: list[XroadObservation] = []
    seen: set[str] = set()
    skipped = 0
    for raw in features:
        f = raw if isinstance(raw, dict) else None
        props = f.get("properties") if f else None
        geom = f.get("geometry") if f else None
        if not isinstance(props, dict) or not isinstance(geom, dict):
            skipped += 1
            continue
        code = num_or_null(props.get("常時観測点コード"))
        time_code = num_or_null(props.get("時間コード"))
        coords = geom.get("coordinates")
        first = coords[0] if isinstance(coords, list) and coords else None
        lon = num_or_null(first[0]) if isinstance(first, list) and len(first) > 0 else None
        lat = num_or_null(first[1]) if isinstance(first, list) and len(first) > 1 else None
        if code is None or time_code is None or lon is None or lat is None:
            skipped += 1
            continue
        point_id = str(int(code))
        tc = int(time_code)
        dedupe_key = f"{point_id}:{tc}"
        if dedupe_key in seen:
            skipped += 1
            continue
        seen.add(dedupe_key)
        if layer == "counter":
            up = _counter_direction(props, "上り")
            down = _counter_direction(props, "下り")
        elif _flag_is_fault(props.get("カメラプリセット位置")):
            up = None
            down = None
        else:
            up = _cctv_direction(props, "上り")
            down = _cctv_direction(props, "下り")
        road_type = props.get("道路種別")
        observations.append(
            XroadObservation(
                point_id=point_id,
                layer=layer,
                road_type=road_type if isinstance(road_type, str) else "",
                bureau_code=num_or_null(props.get("地方整備局等番号")),
                lat=lat,
                lon=lon,
                time_code=tc,
                observed_at=time_code_to_iso(tc),
                up=up,
                down=down,
            )
        )
    observations.sort(key=lambda o: (o.point_id, o.time_code))
    total = num_or_null(data.get("totalFeatures"))
    matched = num_or_null(data.get("numberMatched"))
    returned = num_or_null(data.get("numberReturned"))
    return XroadParse(
        ok=True,
        value=XroadMeasurePage(
            observations=observations,
            skipped=skipped,
            total_features=int(total) if total is not None else None,
            number_matched=int(matched) if matched is not None else None,
            number_returned=int(returned) if returned is not None else None,
        ),
    )
