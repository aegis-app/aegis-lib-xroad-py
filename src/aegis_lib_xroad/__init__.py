"""aegis-lib-xroad (Python 版): 交通量異常 (xROAD 常時観測交通量)。

Node 版 aegis-lib-xroad の移植。挙動の正は Node 版で、共有
フィクスチャ + Node 版の出力を期待値とする契約テストで一致
を固定する (SPLIT-PLAN §7)。
"""

from .baseline import TrafficBaselineStore, median_of, round_ratio
from .convert import (
    XROAD_DEFAULT_ROAD_TYPE,
    XROAD_LAYER_TYPE_NAMES,
    XROAD_WFS_URL,
    XroadMeasurePage,
    XroadParse,
    build_xroad_measure_url,
    day_key_of_time_code,
    latest_time_code,
    next_time_code,
    parse_xroad_measure,
    prev_time_code,
    time_code_parts,
    time_code_to_iso,
    weekday_of_day_num,
    weekday_of_time_code,
)
from .source import XroadFetchResult, XroadSource
from .types import (
    TrafficAnomalyDraft,
    XroadDirectionObservation,
    XroadObservation,
    XroadPointInfo,
)

__all__ = [
    "XROAD_DEFAULT_ROAD_TYPE",
    "XROAD_LAYER_TYPE_NAMES",
    "XROAD_WFS_URL",
    "TrafficAnomalyDraft",
    "TrafficBaselineStore",
    "XroadDirectionObservation",
    "XroadFetchResult",
    "XroadMeasurePage",
    "XroadObservation",
    "XroadParse",
    "XroadPointInfo",
    "XroadSource",
    "build_xroad_measure_url",
    "day_key_of_time_code",
    "latest_time_code",
    "median_of",
    "next_time_code",
    "parse_xroad_measure",
    "prev_time_code",
    "round_ratio",
    "time_code_parts",
    "time_code_to_iso",
    "weekday_of_day_num",
    "weekday_of_time_code",
]

__version__ = "0.1.1"
