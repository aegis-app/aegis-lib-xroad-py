"""ベースラインと異常検知のテスト (Node 版 baseline.test.ts の鏡像)。

ベースラインと「現在値」は全て実測フィクスチャから組み立てる。
発火シナリオだけは、同観測点の実測値同士を組み合わせた
「実測値の組み立て」シナリオ (値は全て実測、時刻だけを
シナリオ用に置く。CAPTURE.md 参照)。
"""

import json
import unittest
from dataclasses import replace
from pathlib import Path

import _bootstrap  # noqa: F401
from aegis_lib_xroad import (
    TrafficBaselineStore,
    XroadPointInfo,
    median_of,
    parse_xroad_measure,
    round_ratio,
    time_code_to_iso,
)

FIXTURES = Path(__file__).parent / "fixtures" / "xroad"


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def observations(name: str, layer: str):
    parsed = parse_xroad_measure(load(name), layer)
    assert parsed.ok
    return parsed.value.observations


def feed_all(store: TrafficBaselineStore, obs) -> int:
    return sum(len(store.observe(o)) for o in obs)


def store_with_history() -> TrafficBaselineStore:
    store = TrafficBaselineStore()
    feed_all(store, observations("measure-5m-point3310920-20261119-1300-1355.json", "counter"))
    feed_all(store, observations("measure-5m-point3310920-20261126-1300-1355.json", "counter"))
    return store


class MathTest(unittest.TestCase):
    def test_中央値と比率丸め(self):
        self.assertEqual(median_of([3, 1, 2]), 2)
        self.assertEqual(median_of([4, 1, 2, 3]), 2.5)
        self.assertEqual(round_ratio(0.37267), 0.373)
        self.assertEqual(round_ratio(0.375), 0.375)


class BaselineTest(unittest.TestCase):
    def test_実測2日分で平常値が日別中央値の中央値と一致(self):
        store = store_with_history()
        up = store.typical_for("3310920", "up", 4, 13)
        self.assertIsNotNone(up)
        self.assertEqual(up["samples"], 24)
        self.assertEqual(up["days"], 2)
        # 日別中央値 (手計算): 11-19 は (83+87)/2 = 85、11-26 は
        # (75+80)/2 = 77.5。平常値 = その中央値 (85+77.5)/2
        # = 81.25 (v0.1.1 の日別集約。DESIGN.md §4)
        self.assertEqual(up["typical"], 81.25)
        down = store.typical_for("3310920", "down", 4, 13)
        # 下りの日別中央値 (手計算): 11-19 は 83、11-26 は 86.5
        # → 平常値 (83+86.5)/2 = 84.75
        self.assertEqual(down["typical"], 84.75)
        self.assertIsNone(store.typical_for("3310920", "up", 3, 13))
        self.assertIsNone(store.typical_for("3310920", "up", 4, 14))

    def test_コールドスタートでは発火しない(self):
        store = TrafficBaselineStore()
        feed_all(store, observations("measure-5m-point3310920-20261119-1300-1355.json", "counter"))
        self.assertIsNone(store.typical_for("3310920", "up", 4, 13))
        night = observations("measure-5m-point3310920-20261203-0300-0330.json", "counter")
        low = next(o for o in night if o.time_code == 202612030325)
        drafts = store.observe(
            replace(low, time_code=202612031325, observed_at=time_code_to_iso(202612031325))
        )
        self.assertEqual(len(drafts), 0)

    def test_通常日は発火しない(self):
        store = store_with_history()
        today = observations("measure-5m-point3310920-20261203-1300-1330.json", "counter")
        self.assertEqual(feed_all(store, today), 0)

    def test_片方向常時0のcctv点は発火しない(self):
        store = TrafficBaselineStore()
        feed_all(store, observations("measure-5m-img-point3810080-20261119-1300-1355.json", "cctv"))
        feed_all(store, observations("measure-5m-img-point3810080-20261126-1300-1355.json", "cctv"))
        up = store.typical_for("3810080", "up", 4, 13)
        self.assertEqual(up["typical"], 0)
        down = store.typical_for("3810080", "down", 4, 13)
        # 下りの日別中央値は両日とも 110 (手計算) → 平常値も 110
        self.assertEqual(down["typical"], 110)
        today = observations("measure-5m-img-point3810080-20261203-1300-1330.json", "cctv")
        self.assertEqual(feed_all(store, today), 0)


class ScenarioTest(unittest.TestCase):
    def _at(self, night, src: int, dst: int):
        o = next(n for n in night if n.time_code == src)
        return replace(o, time_code=dst, observed_at=time_code_to_iso(dst))

    def test_発火シナリオ(self):
        store = store_with_history()
        night = observations("measure-5m-point3310920-20261203-0300-0330.json", "counter")
        self.assertEqual(len(store.observe(self._at(night, 202612030325, 202612031325))), 0)
        fired = store.observe(self._at(night, 202612030330, 202612031330))
        self.assertEqual(len(fired), 2)
        up = next(d for d in fired if d.direction == "up")
        self.assertEqual(up.kind, "traffic-anomaly")
        self.assertEqual(up.key, "traffic-anomaly:3310920:up:202612031325")
        self.assertEqual(up.observed_volume, 30)
        # 日別中央値 [85, 77.5] に当日途中経過 (22) が加わった
        # 3日分の中央値 = 77.5 (v0.1.1 の日別集約。DESIGN.md §4)
        self.assertEqual(up.typical_volume, 77.5)
        self.assertEqual(up.ratio, 0.387)
        self.assertEqual(up.baseline_samples, 25)
        self.assertEqual(up.baseline_days, 3)
        self.assertEqual(up.streak_slots, 2)
        self.assertEqual(up.streak_start_at, "2026-12-03T13:25:00+09:00")
        self.assertIsNone(up.road_name)
        self.assertIsNone(up.municipality)
        down = next(d for d in fired if d.direction == "down")
        self.assertEqual(down.observed_volume, 27)
        # 下りも同様に [83, 86.5, 23] の中央値 = 83
        self.assertEqual(down.typical_volume, 83)
        self.assertEqual(down.ratio, 0.325)
        third = store.observe(self._at(night, 202612030315, 202612031335))
        self.assertEqual(len(third), 1)
        self.assertEqual(third[0].direction, "up")
        self.assertEqual(third[0].key, "traffic-anomaly:3310920:up:202612031325")
        self.assertEqual(third[0].streak_slots, 3)
        self.assertEqual(third[0].observed_volume, 16)
        # 当日途中経過が [22, 30] の中央値 26 に育っても、日別
        # 中央値 [85, 77.5, 26] の中央値は 77.5 のまま
        self.assertEqual(third[0].typical_volume, 77.5)
        self.assertEqual(third[0].ratio, 0.206)

    def test_回復で継続が切れる(self):
        store = store_with_history()
        night = observations("measure-5m-point3310920-20261203-0300-0330.json", "counter")
        today = observations("measure-5m-point3310920-20261203-1300-1330.json", "counter")
        low = next(o for o in night if o.time_code == 202612030325)
        low2 = next(o for o in night if o.time_code == 202612030315)
        normal = next(o for o in today if o.time_code == 202612031330)
        self.assertEqual(
            len(store.observe(replace(low, time_code=202612031325, observed_at=time_code_to_iso(202612031325)))),
            0,
        )
        self.assertEqual(len(store.observe(normal)), 0)
        self.assertEqual(
            len(store.observe(replace(low2, time_code=202612031335, observed_at=time_code_to_iso(202612031335)))),
            0,
        )

    def test_再投入は冪等(self):
        store = store_with_history()
        today = observations("measure-5m-point3310920-20261203-1300-1330.json", "counter")
        first = today[0]
        store.observe(first)
        before = store.typical_for("3310920", "up", 4, 13)
        self.assertEqual(len(store.observe(first)), 0)
        self.assertEqual(store.typical_for("3310920", "up", 4, 13), before)

    def test_状態の保存と復元(self):
        store = store_with_history()
        restored = TrafficBaselineStore.from_json(
            json.loads(json.dumps(store.to_json()))
        )
        self.assertEqual(
            restored.typical_for("3310920", "up", 4, 13),
            store.typical_for("3310920", "up", 4, 13),
        )
        night = observations("measure-5m-point3310920-20261203-0300-0330.json", "counter")
        restored.observe(self._at(night, 202612030325, 202612031325))
        fired = restored.observe(self._at(night, 202612030330, 202612031330))
        self.assertEqual(len(fired), 2)

    def test_状態形式はversion2でv1は受け付けない(self):
        store = store_with_history()
        state = store.to_json()
        # 形式 version 2 (日別集約)。version 1 (標本そのまま)
        # はハブ未配備のため互換を持たない (Node 版と同一)
        self.assertEqual(state["version"], 2)
        self.assertIn("pending", state)
        self.assertNotIn("maxSamplesPerBucket", state["options"])
        with self.assertRaises(ValueError):
            TrafficBaselineStore.from_json({"version": 1})

    def test_観測点マスタが下書きへ載る(self):
        store = store_with_history()
        store.set_point_info(
            XroadPointInfo(point_id="3310920", road_name="テスト用路線名", municipality="テスト市")
        )
        night = observations("measure-5m-point3310920-20261203-0300-0330.json", "counter")
        store.observe(self._at(night, 202612030325, 202612031325))
        fired = store.observe(self._at(night, 202612030330, 202612031330))
        self.assertEqual(fired[0].road_name, "テスト用路線名")
        self.assertEqual(fired[0].municipality, "テスト市")


if __name__ == "__main__":
    unittest.main()
