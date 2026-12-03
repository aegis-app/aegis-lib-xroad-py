"""巡回テスト (Node 版 source.test.ts の鏡像)。

取得関数は差し替え口に実フィクスチャを返すスタブをつなぎ、
ネットワークには出ない。
"""

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import _bootstrap  # noqa: F401
from aegis_lib_xroad import (
    TrafficBaselineStore,
    XroadSource,
    parse_xroad_measure,
)

FIXTURES = Path(__file__).parent / "fixtures" / "xroad"


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class SourceTest(unittest.TestCase):
    def _stub(self, urls: list):
        def fetch(url: str):
            urls.append(url)
            if "measure_5m_img" in url:
                return load("measure-5m-img-tokyo-202612031330.json")
            return load("measure-5m-tokyo-202612031330.json")

        return fetch

    def test_2レイヤ統合(self):
        urls: list = []
        source = XroadSource(fetch_json=self._stub(urls))
        result = source.fetch_observations(time_code=202612031330)
        self.assertEqual(len(urls), 2)
        self.assertEqual(len(result.observations), 21)
        self.assertEqual(result.skipped, 0)
        self.assertFalse(result.truncated)
        self.assertEqual(result.observations[0].point_id, "3110270")
        self.assertEqual(result.observations[20].point_id, "3811440")

    def test_最新スロット(self):
        urls: list = []
        source = XroadSource(fetch_json=self._stub(urls))
        source.fetch_latest_observations(
            datetime(2026, 12, 3, 5, 5, tzinfo=timezone.utc), layers=("counter",)
        )
        self.assertEqual(len(urls), 1)
        cql = parse_qs(urlsplit(urls[0]).query)["cql_filter"][0]
        self.assertIn("時間コード=202612031335", cql)

    def test_切り捨て検出(self):
        page = load("measure-5m-tokyo-202612031330.json")
        page["numberMatched"] = 100

        def fetch(url: str):
            if "measure_5m_img" in url:
                return load("measure-5m-img-tokyo-202612031330.json")
            return page

        source = XroadSource(fetch_json=fetch)
        result = source.fetch_observations(time_code=202612031330)
        self.assertTrue(result.truncated)

    def test_巡回と検知(self):
        store = TrafficBaselineStore()
        for name in (
            "measure-5m-point3310920-20261119-1300-1355.json",
            "measure-5m-point3310920-20261126-1300-1355.json",
        ):
            parsed = parse_xroad_measure(load(name), "counter")
            self.assertTrue(parsed.ok)
            for o in parsed.value.observations:
                store.observe(o)
        today = load("measure-5m-point3310920-20261203-1300-1330.json")
        source = XroadSource(fetch_json=lambda url: today)
        result, drafts = source.fetch_and_detect(
            store, time_code=202612031330, point_id="3310920", layers=("counter",)
        )
        self.assertEqual(len(result.observations), 7)
        self.assertEqual(len(drafts), 0)
        self.assertEqual(result.observations[6].time_code, 202612031330)


if __name__ == "__main__":
    unittest.main()
