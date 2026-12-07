"""設定ファイル — ここだけ書き換えれば動作を調整できます。"""

# ── 見張る路線（監視枠） ──────────────────────
# 枠を増やしたいときは、この辞書を1つコピーして書き換えるだけ。
#   origins      : 出発空港（複数なら一番安い空港を採用）
#   destinations : 到着空港（同上）
#   seat         : economy / premium-economy / business / first
#   airlines     : 航空会社を絞る場合の2レターコード（None なら全社）
#   max_stops    : 0 で直行便のみ（None なら制限なし）
#   split_oneways: True なら行き・帰りを片道ずつ検索して合計（片道販売の航空会社向け）
#   threshold    : この金額（往復・USD）以下なら必ず通知
WATCHES = [
    {
        "name": "clt-y",
        "label": "✈️ CLT発 エコノミー",
        "origins": ["CLT"],
        "destinations": ["HND", "NRT"],
        "seat": "economy",
        "airlines": None,
        "max_stops": None,
        "threshold": 1300,
    },
    {
        "name": "clt-pe",
        "label": "💺 CLT発 プレミアムエコノミー",
        "origins": ["CLT"],
        "destinations": ["HND", "NRT"],
        "seat": "premium-economy",
        "airlines": None,
        "max_stops": None,
        "threshold": 2300,
    },
    {
        "name": "clt",
        "label": "💼 CLT発 ビジネス",
        "origins": ["CLT"],
        "destinations": ["HND", "NRT"],
        "seat": "business",
        "airlines": None,
        "max_stops": None,
        "threshold": 5000,
    },
    {
        # ZIPAIR（ZG）は米国では LAX / SFO / SJC / IAH → 成田 の直行便。
        # 表示額は座席だけの運賃（機内食・受託手荷物・Full-Flatの座席指定などは別料金）。
        # CLT→西海岸/ヒューストンの乗り継ぎ便は別に手配が必要。
        # ZIPAIRは片道単位で販売するため、行き・帰りを別々に検索して合計する（split_oneways）。
        # サンノゼ(SJC)はサンフランシスコと同じ地域なので、検索回数を抑えるため外している。
        "name": "zipair",
        "label": "🟢 ZIPAIR Full-Flat（西海岸発）",
        "origins": ["LAX", "SFO"],
        "destinations": ["NRT"],
        "seat": "business",
        "airlines": ["ZG"],
        "max_stops": 0,
        "split_oneways": True,
        "threshold": 2000,
    },
    {
        # シャーロットから一番近いZIPAIRの空港なので、独立した枠にして必ずまとめに載せる。
        # ヒューストン線は毎日運航ではなく、先の日程は販売前のこともある。
        "name": "zipair-iah",
        "label": "🟢 ZIPAIR Full-Flat（ヒューストン発）",
        "origins": ["IAH"],
        "destinations": ["NRT"],
        "seat": "business",
        "airlines": ["ZG"],
        "max_stops": 0,
        "split_oneways": True,
        "threshold": 2000,
        # ヒューストン線は水曜に飛ばないため、この枠だけ「月曜発・3週間後の月曜帰り」を2週間おきに検索する。
        # （冬ダイヤは月・木・土中心。2027年2月は運休、販売は3月下旬分まで）
        "anchor_date": "2026-11-23",
        "step_days": 14,
        "stay_days": [21],
    },
]
ADULTS = 1
CURRENCY = "USD"

# ── 検索する日程 ─────────────────────────────
# ANCHOR_DATE を起点に STEP_DAYS 日おきの出発日を、
# 今日から MIN_LEAD_DAYS 日後〜HORIZON_DAYS 日後の範囲で検索する。
# 日付をカレンダーに固定しているので、同じ日程の価格履歴がたまり「急落」を判定できる。
# Googleフライトで日付指定している出発日の「2週間後」を ANCHOR_DATE にすると、
# 両方合わせて約2週間おきのカバーになる。
ANCHOR_DATE = "2026-11-18"
STEP_DAYS = 28
MIN_LEAD_DAYS = 7
HORIZON_DAYS = 365
STAY_DAYS = [21]               # 滞在日数（例: [14, 21] にすると検索回数は2倍）

# ── 通知の条件 ───────────────────────────────
DROP_PCT = 15                  # その日程の過去の中央値より何%安ければ「急落」として通知
ERROR_PCT = 40                 # 相場より何%以上安ければ「🚨エラー運賃の可能性」として目立つ形で通知
MIN_HISTORY = 5                # 急落・最安値判定に必要な過去データ数（最初の数日の誤通知防止）
REALERT_PCT = 3                # 一度通知した日程は、さらに何%下がったら再通知するか
HISTORY_LEN = 120              # 日程ごとに保存する価格履歴の件数（1日3回で約40日分）

# ── 検索の間隔（Googleに負荷をかけないため） ─────
SLEEP_MIN_SEC = 3              # 1日3回検索するため、1回あたりの時間を短くしている
SLEEP_MAX_SEC = 7

# ── セール・エラー運賃情報サイトのRSS ──────────
RSS_FEEDS = [
    # Secret Flying はクラウドからのアクセスにRSSを返さない（通常のWebページが返る）ため外している。
    # エラー運賃は Secret Flying 公式のメールアラート／WhatsAppチャンネルで受け取る。
    "https://www.theflightdeal.com/feed/",
    # 以下は試験的に追加。クラウドから読めない場合はログに「!」が出るだけなので、
    # 数日ログを見て「○件」と出ないものは消してよい。
    "https://www.fly4free.com/feed/",
    "https://thriftytraveler.com/feed/",
]
# 両方のグループから最低1語ずつ含む記事だけ通知する（大文字小文字は区別しない）
RSS_DEST_KEYWORDS = ["Tokyo", "Japan", "Haneda", "Narita", "HND", "NRT", "Osaka", "ZIPAIR",
                     "East Asia"]  # 「Western USA to East Asia」のような地域まとめ記事も拾う
RSS_ORIGIN_KEYWORDS = ["Charlotte", "CLT", "Raleigh", "Atlanta", "US cities", "USA", "U.S.",
                       "ZIPAIR", "Los Angeles", "San Francisco", "San Jose", "Houston",
                       # 乗り継ぎで使えそうな米国の主要都市発のセールも拾う
                       "New York", "Newark", "Washington", "Chicago", "Dallas", "Seattle",
                       "Boston", "Miami", "Orlando", "Denver", "Detroit", "Philadelphia",
                       "Minneapolis", "Nashville"]

# ── 故障検知 ─────────────────────────────────
FAIL_ALERT_AFTER_RUNS = 3      # 価格が1件も取れない実行がこの回数続いたら警告
