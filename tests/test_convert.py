"""変換テスト (Node 版 convert.test.ts の鏡像)。

フィクスチャは 2026-12-03 に国土交通省「交通量API」から
実際に取得したレスポンスそのもの (CAPTURE.md 参照)。
"""

import json
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import _bootstrap  # noqa: F401
from aegis_lib_xroad import (
    build_xroad_measure_url,
    latest_time_code,
    next_time_code,
    parse_xroad_measure,
    prev_time_code,
    time_code_to_iso,
    weekday_of_time_code,
)

FIXTURES = Path(__file__).parent / "fixtures" / "xroad"


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class UrlBuildTest(unittest.TestCase):
    def test_様式1の必須パラメータとcql(self):
        url = build_xroad_measure_url(
            "counter", time_code=202612031330, point_id="3310920"
        )
        parts = urlsplit(url)
        self.assertEqual(
            f"{parts.scheme}://{parts.netloc}{parts.path}",
            "https://api.jartic-open-traffic.org/geoserver",
        )
        qs = parse_qs(parts.query)
        self.assertEqual(qs["service"], ["WFS"])
        self.assertEqual(qs["version"], ["2.0.0"])
        self.assertEqual(qs["request"], ["GetFeature"])
        self.assertEqual(qs["typeNames"], ["t_travospublic_measure_5m"])
        self.assertEqual(qs["srsName"], ["EPSG:4326"])
        self.assertEqual(qs["outputFormat"], ["application/json"])
        self.assertEqual(
            qs["cql_filter"],
            ["道路種別='3' AND 時間コード=202612031330 AND 常時観測点コード=3310920"],
        )

    def test_様式3と範囲指定とbbox(self):
        url = build_xroad_measure_url(
            "cctv",
            from_time_code=202612031300,
            to_time_code=202612031330,
            bbox=(139.6, 35.6, 139.8, 35.8),
        )
        qs = parse_qs(urlsplit(url).query)
        self.assertEqual(qs["typeNames"], ["t_travospublic_measure_5m_img"])
        self.assertEqual(
            qs["cql_filter"],
            [
                "道路種別='3' AND 時間コード>=202612031300 AND "
                "時間コード<=202612031330 AND "
                "BBOX(ジオメトリ,139.6,35.6,139.8,35.8,'EPSG:4326')"
            ],
        )


class TimeCodeTest(unittest.TestCase):
    def test_時間コードの基礎(self):
        self.assertEqual(time_code_to_iso(202612031330), "2026-12-03T13:30:00+09:00")
        self.assertEqual(weekday_of_time_code(202612031330), 4)
        self.assertEqual(weekday_of_time_code(202611191300), 4)
        self.assertEqual(next_time_code(202612031355), 202612031400)
        self.assertEqual(next_time_code(202612032355), 202612040000)
        self.assertEqual(prev_time_code(202612030000), 202612022355)

    def test_最新スロット(self):
        from datetime import datetime, timezone

        now = datetime(2026, 12, 3, 5, 5, tzinfo=timezone.utc)
        self.assertEqual(latest_time_code(now, 30), 202612031335)
        self.assertEqual(latest_time_code(now), 202612031335)


class ParseTest(unittest.TestCase):
    def test_常設トラカン実データ(self):
        parsed = parse_xroad_measure(
            load("measure-5m-tokyo-202612031330.json"), "counter"
        )
        self.assertTrue(parsed.ok)
        page = parsed.value
        self.assertEqual(len(page.observations), 7)
        self.assertEqual(page.skipped, 0)
        self.assertEqual(page.number_matched, 7)
        self.assertEqual(
            [o.point_id for o in page.observations],
            ["3110270", "3310820", "3310840", "3310890", "3310900", "3310920", "3310930"],
        )
        p = next(o for o in page.observations if o.point_id == "3310920")
        self.assertEqual(p.lat, 35.74888073)
        self.assertEqual(p.lon, 139.6969986)
        self.assertEqual(p.bureau_code, 83)
        self.assertEqual(p.road_type, "3")
        self.assertEqual(p.observed_at, "2026-12-03T13:30:00+09:00")
        self.assertEqual(p.up.volume, 84)
        self.assertEqual(p.up.small, 70)
        self.assertEqual(p.down.volume, 83)

    def test_cctv実データ(self):
        parsed = parse_xroad_measure(
            load("measure-5m-img-tokyo-202612031330.json"), "cctv"
        )
        self.assertTrue(parsed.ok)
        by_id = {o.point_id: o for o in parsed.value.observations}
        self.assertEqual(len(by_id), 14)
        self.assertIsNone(by_id["3810050"].up)
        self.assertIsNone(by_id["3810050"].down)
        self.assertIsNone(by_id["3810390"].up)
        self.assertEqual(by_id["3810060"].up.volume, 78)
        self.assertEqual(by_id["3810060"].down.volume, 91)
        self.assertEqual(by_id["3810080"].up.volume, 0)
        self.assertEqual(by_id["3810080"].down.volume, 106)
        self.assertEqual(by_id["3810210"].up.volume, 117)
        self.assertEqual(by_id["3810210"].down.volume, 0)
        self.assertIsNone(by_id["3811411"].up)
        self.assertEqual(by_id["3811411"].down.volume, 95)

    def test_空と壊れた入力(self):
        empty = parse_xroad_measure(
            load("measure-5m-empty-202612031330.json"), "counter"
        )
        self.assertTrue(empty.ok)
        self.assertEqual(len(empty.value.observations), 0)
        self.assertFalse(parse_xroad_measure({"foo": 1}, "counter").ok)
        self.assertFalse(parse_xroad_measure("x", "cctv").ok)

    def test_系列は時刻順に整列される(self):
        parsed = parse_xroad_measure(
            load("measure-5m-point3310920-20261203-1300-1330.json"), "counter"
        )
        self.assertTrue(parsed.ok)
        self.assertEqual(
            [o.time_code for o in parsed.value.observations],
            [
                202612031300,
                202612031305,
                202612031310,
                202612031315,
                202612031320,
                202612031325,
                202612031330,
            ],
        )


if __name__ == "__main__":
    unittest.main()
