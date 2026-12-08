# aegis-lib-xroad (Python 版)

交通量異常 (国土交通省「交通量API」/ xROAD 常時観測交通量) の
取り込みライブラリ (Python 版)。Aegis ハブの種別ライブラリ群
のひとつで、種別 `traffic-anomaly`、情報源 `xroad` を担当する。

直轄国道の常時観測点 (約2,600か所) の5分値交通量を取得し、
観測点ごとの「その曜日・その時刻の平常値」からの激減を
検知する。**渋滞長そのものではなく、上流の通行止め・重大
事故・深刻な渋滞を示唆する代理指標**である (限界は DESIGN.md
§9、設計の詳細は DESIGN.md)。

Node 版 `aegis-lib-xroad` の Python 移植で、標準ライブラリ
のみで実装している。公開 API は Node 版と揃え、同一
フィクスチャに対する出力の一致を契約テストで固定している
(二言語方針は `https://github.com/aegis-app/aegis-lib-core/blob/main/SPLIT-PLAN.md` §7)。

## 使い方

```python
from aegis_lib_xroad import TrafficBaselineStore, XroadSource

store = TrafficBaselineStore()  # 状態は呼び出し側が保持
source = XroadSource()

# 1. 過去分を投入してベースラインを育てる (コールドスタート回避)
# 2. 以後は最新スロットを巡回して検知する
result, drafts = source.fetch_and_detect(store, time_code=202612031330)
for draft in drafts:
    assert draft.kind == "traffic-anomaly"
```

- 取得: `XroadSource.fetch_observations` (単一スロット / 時間
  範囲、BBOX・観測点コードで絞り込み可)、
  `fetch_latest_observations` (公表遅延を見込んだ最新スロット)。
- ベースライン: `TrafficBaselineStore.observe()` に観測を
  投入すると、異常の下書きが返る。状態は `to_json()` /
  `TrafficBaselineStore.from_json()` で保存・復元できる
  (形式は Node 版と同一)。
- 路線名・所在市町村は API に含まれないため、必要な場合は
  `store.set_point_info()` で観測点マスタを差し込む。

## 異常規則 (既定値)

- 平常値 = 直近28日の同一 (曜日 × 時) バケットについて、
  各日の5分値の日別中央値を集めたものの中央値 (v0.1.1 の
  日別集約、DESIGN.md §4)。標本8件・2日分に届かなければ
  判定不能 (異常にならない)。
- 平常値が 10台/5分 未満の点・方向は異常にしない
  (深夜ノイズと常時0台方向の除外)。
- 観測値が平常値の 40% 以下になった状態が 2 スロット
  (10分) 続いたら発火。欠測は標本に入らず、継続も切る。

## テスト

```sh
python -m unittest discover -s tests   # 25件
```

フィクスチャは 2026-12-03 に交通量APIから実際に取得した
レスポンスのみを使い、捏造した交通量は使っていない
(発火シナリオは実測値同士の組み立てで、その旨を
tests/fixtures/CAPTURE.md に明記している)。

## 利用条件・出典

交通量APIの利用に API キー・申請は不要 (利用規約への同意
のみ、無償)。データは参考値。サービスとして提供する場合は
国土交通省の定める出典明示が必要 (DESIGN.md §1.2)。

## ライセンス

MIT
