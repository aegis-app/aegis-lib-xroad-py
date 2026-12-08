"""交通量ベースラインと異常検知 (Python 版)。

Node 版 aegis-lib-xroad の baseline.ts の移植。状態は呼び出し
側が保持し、本ストアへ観測を流し込む。ストアは観測点・方向
ごとに「同一曜日・同一時間帯」の平常値を保ち、新しい観測が
平常値の一定割合以下に落ちた状態が連続スロットで持続したら
traffic-anomaly の下書きを返す。

平常値の集約方式 (v0.1.1 で Node 版と同時に変更、DESIGN.md
§4): v0.1.0 は標本 (5分値) をそのまま保持して中央値を取った
が、全国約1,950点 (2026-12-08 実測: 常設957点 + CCTV 994点)
をハブで常時保持すると標本は約3,150万件に達し、JSON で
約900MB・ヒープで数GB になって常駐プロセスに載らない。
そのため標本は「日別中央値」へ集約する: バケット (観測点・
方向・曜日・時) ごとに、その時間帯の5分値の日別中央値を
直近 window_days 日分だけ保持し、平常値 = 日別中央値の
中央値とする。保持量はバケットあたり最大でも同一曜日の
日数分 (28日窓で5件) に bounded になる。判定の外形 (平常値
の定義域・比率・連続スロット・コールドスタートの各ガード)
は v0.1.0 から変えていない。

判定の作法:
- 観測は「評価 → 標本追加」の順。自分自身で自分の平常値を
  汚さない (当日の標本は、その日のうちは「当日分の日別
  中央値 (途中経過)」として1日分だけ評価に加わる。確定は
  日付が進んだ時点で行う)
- ベースライン不足 (標本数・日数が下限未満) は異常でなく
  「まだ判定できない」。コールドスタートで誤報しない
- 平常値そのものが下限 (typical_floor) 未満の観測点・方向
  (夜間しか流れがない点、一方向しか観測できない点など) は
  異常にしない。実測でも、片方向が常時0の CCTV 点が確認
  できている (テストフィクスチャの観測点 3810080)
- 欠測・機器異常の方向 (None) は標本に入れず、継続判定も
  切る。機器の故障を交通量の消滅と誤読しない

JS 互換の要点:
- 比率の丸めは JS の Math.round (正数で .5 は切り上げ) を
  floor(x*1000 + 0.5) で再現する
- 中央値は偶数件で中央2値の平均 (80.5 のような .5 を返す)
- 状態 JSON の形は Node 版と同一 (形式 version 2、日別集約)
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from .convert import (
    build_xroad_measure_url,
    prev_time_code,
    time_code_parts,
    time_code_to_iso,
    weekday_of_day_num,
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


def _day_num_to_date(day: int) -> date:
    return date(day // 10000, (day // 100) % 100, day % 100)


def _cutoff_day_num(ref_day: int, window_days: int) -> int:
    """基準日から window_days 日前の暦日 (YYYYMMDD)。これより
    前の日別エントリは窓の外として落とす。"""
    d = _day_num_to_date(ref_day) - timedelta(days=window_days)
    return d.year * 10000 + d.month * 100 + d.day


def _day_num_of_time_code(time_code: int) -> int:
    return time_code // 10000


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
    ) -> None:
        self._window_days = window_days
        self._min_samples = min_samples
        self._min_days = min_days
        self._typical_floor = typical_floor
        self._ratio_threshold = ratio_threshold
        self._sustain_slots = sustain_slots
        # バケット: "<pointId>|<direction>|<weekday>|<hour>" →
        # 日別集約 [{"day": int, "median": float, "count": int}]
        self._buckets: dict[str, list[dict]] = {}
        # 確定前の当日分: "<pointId>|<direction>" →
        # {"day": int, "hours": {hour: [5分値]}}
        self._pending: dict[str, dict] = {}
        # 継続中の落ち込み: "<pointId>|<direction>" → 継続状態
        self._streaks: dict[str, dict] = {}
        # 方向ごとに最後に取り込んだ時間コード (再投入の冪等化)
        self._last_fed: dict[str, int] = {}
        # 呼び出し側マスタ (路線名・市町村)。任意
        self._point_infos: dict[str, XroadPointInfo] = {}

    def set_point_info(self, info: XroadPointInfo) -> None:
        self._point_infos[info.point_id] = info

    @staticmethod
    def _bucket_key(point_id: str, direction: str, weekday: int, hour: int) -> str:
        return f"{point_id}|{direction}|{weekday}|{hour}"

    @staticmethod
    def _state_key(point_id: str, direction: str) -> str:
        return f"{point_id}|{direction}"

    def _finalize_pending(self, state_key: str) -> None:
        """当日分を日別集約へ確定する (観測点・方向ごと)。
        確定した日より window_days 日以上前のエントリは窓の
        外として落とす。"""
        pending = self._pending.pop(state_key, None)
        if pending is None:
            return
        point_id, direction = state_key.split("|")
        weekday = weekday_of_day_num(pending["day"])
        cutoff = _cutoff_day_num(pending["day"], self._window_days)
        for hour, values in pending["hours"].items():
            if len(values) == 0:
                continue
            key = self._bucket_key(point_id, direction, weekday, hour)
            entries = [e for e in self._buckets.get(key, []) if e["day"] >= cutoff]
            entry = {
                "day": pending["day"],
                "median": median_of(values),
                "count": len(values),
            }
            for i, e in enumerate(entries):
                if e["day"] == pending["day"]:
                    entries[i] = entry
                    break
            else:
                entries.append(entry)
            entries.sort(key=lambda e: e["day"])
            self._buckets[key] = entries

    def _gather_entries(
        self, point_id: str, direction: str, weekday: int, hour: int, as_of_day: int
    ) -> list[dict]:
        """平常値の材料となる日別エントリを集める。確定済み
        エントリ (窓の中のもの) に、当日分の途中経過 (評価
        対象の観測より前に取り込んだ当日分) を最大1日分だけ
        加える。"""
        key = self._bucket_key(point_id, direction, weekday, hour)
        cutoff = _cutoff_day_num(as_of_day, self._window_days)
        entries = [e for e in self._buckets.get(key, []) if e["day"] >= cutoff]
        pending = self._pending.get(self._state_key(point_id, direction))
        if (
            pending is not None
            and cutoff <= pending["day"] <= as_of_day
            and weekday_of_day_num(pending["day"]) == weekday
        ):
            values = pending["hours"].get(hour)
            if values and not any(e["day"] == pending["day"] for e in entries):
                entries.append(
                    {
                        "day": pending["day"],
                        "median": median_of(values),
                        "count": len(values),
                    }
                )
                entries.sort(key=lambda e: e["day"])
        return entries

    def _stats_from_entries(self, entries: list[dict]) -> dict | None:
        if len(entries) < self._min_days:
            return None
        samples = sum(e["count"] for e in entries)
        if samples < self._min_samples:
            return None
        return {
            "typical": median_of([e["median"] for e in entries]),
            "samples": samples,
            "days": len(entries),
        }

    def typical_for(
        self, point_id: str, direction: str, weekday: int, hour: int
    ) -> dict | None:
        """平常時交通量。標本・日数が下限に届かなければ None
        (判定不能であって異常ではない)。"""
        # 基準日は、その曜日・時間帯について知っている最新の日
        # (確定済みと当日分のうち新しい方)
        key = self._bucket_key(point_id, direction, weekday, hour)
        stored = self._buckets.get(key, [])
        as_of_day = stored[-1]["day"] if stored else 0
        pending = self._pending.get(self._state_key(point_id, direction))
        if (
            pending is not None
            and weekday_of_day_num(pending["day"]) == weekday
            and len(pending["hours"].get(hour, [])) > 0
        ):
            as_of_day = max(as_of_day, pending["day"])
        if as_of_day == 0:
            return None
        return self._stats_from_entries(
            self._gather_entries(point_id, direction, weekday, hour, as_of_day)
        )

    def observe(self, obs: XroadObservation) -> list[TrafficAnomalyDraft]:
        """観測を1件取り込み、異常の下書き (あれば) を返す。
        観測は時刻順に流すこと (再投入・逆行は方向ごとに無視
        される)。"""
        drafts: list[TrafficAnomalyDraft] = []
        weekday = weekday_of_time_code(obs.time_code)
        hour = time_code_parts(obs.time_code)[3]
        obs_day = _day_num_of_time_code(obs.time_code)
        for direction in _DIRECTIONS:
            state_key = self._state_key(obs.point_id, direction)
            dir_obs = obs.up if direction == "up" else obs.down
            last = self._last_fed.get(state_key)
            if last is not None and obs.time_code <= last:
                continue
            # 日付が進んでいたら前日分を確定する (欠測方向でも
            # 確定だけは進める)
            pending_before = self._pending.get(state_key)
            if pending_before is not None and obs_day > pending_before["day"]:
                self._finalize_pending(state_key)
            if dir_obs is None:
                # 観測できなかった方向は継続を切り、標本にも入れない
                self._streaks.pop(state_key, None)
                self._last_fed[state_key] = obs.time_code
                continue
            # 1) 既存ベースラインで評価する (当日分の途中経過は
            # 1日分として含む。自観測はまだ加わっていない)
            stats = self._stats_from_entries(
                self._gather_entries(obs.point_id, direction, weekday, hour, obs_day)
            )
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
            # 2) 当日分の標本へ追加する (確定は日付が進んだ時点)
            pending = self._pending.get(state_key)
            if pending is None or pending["day"] != obs_day:
                pending = {"day": obs_day, "hours": {}}
                self._pending[state_key] = pending
            values = pending["hours"].setdefault(hour, [])
            values.append(dir_obs.volume)
            self._last_fed[state_key] = obs.time_code
            if draft is not None:
                drafts.append(draft)
        return drafts

    def to_json(self) -> dict:
        """状態の保存 (呼び出し側が永続化するための JSON 化)。
        形式 version 2 (日別集約)。version 1 (標本そのまま) は
        ハブ未配備のため互換を持たない。"""
        return {
            "version": 2,
            "options": {
                "windowDays": self._window_days,
                "minSamples": self._min_samples,
                "minDays": self._min_days,
                "typicalFloor": self._typical_floor,
                "ratioThreshold": self._ratio_threshold,
                "sustainSlots": self._sustain_slots,
            },
            "buckets": [
                [k, [[e["day"], e["median"], e["count"]] for e in entries]]
                for k, entries in self._buckets.items()
            ],
            "pending": [
                [
                    k,
                    {
                        "day": p["day"],
                        "hours": [[h, values] for h, values in p["hours"].items()],
                    },
                ]
                for k, p in self._pending.items()
            ],
            "streaks": [[k, v] for k, v in self._streaks.items()],
            "lastFed": [[k, v] for k, v in self._last_fed.items()],
            "pointInfos": [i.to_dict() for i in self._point_infos.values()],
        }

    @classmethod
    def from_json(cls, data: object) -> "TrafficBaselineStore":
        """保存した状態の復元。"""
        if not isinstance(data, dict):
            raise ValueError("TrafficBaselineStore の状態形式が不正です")
        version = data.get("version")
        if version != 2:
            raise ValueError(
                f"TrafficBaselineStore の状態 version が想定と違います: {version}"
            )
        opts = data.get("options") or {}

        def opt(key: str, default):
            v = opts.get(key)
            return default if v is None else v

        store = cls(
            window_days=opt("windowDays", 28),
            min_samples=opt("minSamples", 8),
            min_days=opt("minDays", 2),
            typical_floor=opt("typicalFloor", 10),
            ratio_threshold=opt("ratioThreshold", 0.4),
            sustain_slots=opt("sustainSlots", 2),
        )
        for k, entries in data.get("buckets") or []:
            store._buckets[k] = [
                {"day": day, "median": median, "count": count}
                for day, median, count in entries
            ]
        for k, p in data.get("pending") or []:
            store._pending[k] = {
                "day": p["day"],
                "hours": {int(h): list(values) for h, values in p["hours"]},
            }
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
