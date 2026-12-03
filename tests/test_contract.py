"""契約テスト: Node 版 aegis-lib-xroad との出力一致 (言語間契約)。

tests/fixtures/expected/ は Node 版 (dist ビルド) を実
フィクスチャへ通して得た出力そのもの (再生成は Node 版
リポジトリで `npm run build` の後に `node gen-expected.mjs`)。
Python 版の出力 (to_dict() の辞書) がこれと完全一致する
ことを固定する。

📌 表現差の扱い:
- フィールド名は Node 版と同じ camelCase (to_dict が変換する)
- 中央値の .5 や比率の小数第3位までの丸めは JS の
  Math.round 再現を含め両言語で一致させる
- sourceUrl のクエリ符号化は URLSearchParams とバイト単位
  で一致させる (convert._form_encode)
"""

import json
import unittest
from dataclasses import replace
from pathlib import Path

import _bootstrap  # noqa: F401
from aegis_lib_xroad import (
    TrafficBaselineStore,
    parse_xroad_measure,
    time_code_to_iso,
)

FIXTURES = Path(__file__).parent / "fixtures"
XROAD = FIXTURES / "xroad"
EXPECTED = FIXTURES / "expected"

PARSE_CASES = [
    ("measure-5m-tokyo-202612031330.json", "counter"),
    ("measure-5m-img-tokyo-202612031330.json", "cctv"),
    ("measure-5m-point3310920-20261203-1300-1330.json", "counter"),
    ("measure-5m-point3310920-20261119-1300-1355.json", "counter"),
    ("measure-5m-point3310920-20261126-1300-1355.json", "counter"),
    ("measure-5m-point3310920-20261203-0300-0330.json", "counter"),
    ("measure-5m-img-point3810080-20261203-1300-1330.json", "cctv"),
    ("measure-5m-img-point3810080-20261119-1300-1355.json", "cctv"),
    ("measure-5m-img-point3810080-20261126-1300-1355.json", "cctv"),
    ("measure-5m-empty-202612031330.json", "counter"),
]


def load(base: Path, name: str):
    return json.loads((base / name).read_text(encoding="utf-8"))


class ParseContractTest(unittest.TestCase):
    def test_全フィクスチャの解釈が_node版と完全一致する(self):
        for name, layer in PARSE_CASES:
            with self.subTest(fixture=name):
                parsed = parse_xroad_measure(load(XROAD, name), layer)
                self.assertTrue(parsed.ok)
                self.assertEqual(
                    parsed.value.to_dict(), load(EXPECTED, f"parse-{name}")
                )


class ScenarioContractTest(unittest.TestCase):
    def test_発火シナリオの全下書きが_node版と完全一致する(self):
        def observations(name: str, layer: str):
            parsed = parse_xroad_measure(load(XROAD, name), layer)
            self.assertTrue(parsed.ok)
            return parsed.value.observations

        store = TrafficBaselineStore()
        for o in observations("measure-5m-point3310920-20261119-1300-1355.json", "counter"):
            store.observe(o)
        for o in observations("measure-5m-point3310920-20261126-1300-1355.json", "counter"):
            store.observe(o)
        night = observations("measure-5m-point3310920-20261203-0300-0330.json", "counter")

        def at(src: int, dst: int):
            o = next(n for n in night if n.time_code == src)
            return replace(o, time_code=dst, observed_at=time_code_to_iso(dst))

        steps = [
            [d.to_dict() for d in store.observe(at(202612030325, 202612031325))],
            [d.to_dict() for d in store.observe(at(202612030330, 202612031330))],
            [d.to_dict() for d in store.observe(at(202612030315, 202612031335))],
        ]
        actual = {
            "typicalUp": store.typical_for("3310920", "up", 4, 13),
            "steps": steps,
        }
        self.assertEqual(actual, load(EXPECTED, "scenario-drafts.json"))


if __name__ == "__main__":
    unittest.main()
