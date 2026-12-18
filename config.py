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
    # ── ZIPAIR Full-Flat（片道ずつ見張る）──
    # ZIPAIRは片道単位で販売し、行きと帰りで値段が違うので、往路・復路を別の枠にして片道料金で判定する。
    # 表示額は座席だけの運賃（機内食・受託手荷物・Full-Flatの座席指定などは別料金）。
    # threshold は「片道」の金額。
    {
        "name": "zipair-west-out",
        "label": "🟢 ZIPAIR Full-Flat 往路（LA・SF→成田）",
        "origins": ["LAX", "SFO"],
        "destinations": ["NRT"],
        "seat": "business", "airlines": ["ZG"], "max_stops": 0,
        "one_way": True,
        "threshold": 1500,
    },
    {
        "name": "zipair-west-back",
        "label": "🟢 ZIPAIR Full-Flat 復路（成田→LA・SF）",
        "origins": ["NRT"],
        "destinations": ["LAX", "SFO"],
        "seat": "business", "airlines": ["ZG"], "max_stops": 0,
        "one_way": True,
        "threshold": 1500,
    },
    {
        # ヒューストン線は毎日運航ではないため、月曜を2週間おきに検索する（2027年2月は運休）。
        "name": "zipair-iah-out",
        "label": "🟢 ZIPAIR Full-Flat 往路（ヒューストン→成田）",
        "origins": ["IAH"],
        "destinations": ["NRT"],
        "seat": "business", "airlines": ["ZG"], "max_stops": 0,
        "one_way": True,
        "threshold": 1500,
        "anchor_date": "2026-11-23", "step_days": 14,
    },
    {
        "name": "zipair-iah-back",
        "label": "🟢 ZIPAIR Full-Flat 復路（成田→ヒューストン）",
        "origins": ["NRT"],
        "destinations": ["IAH"],
        "seat": "business", "airlines": ["ZG"], "max_stops": 0,
        "one_way": True,
        "threshold": 1500,
        "anchor_date": "2026-11-23", "step_days": 14,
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
SLEEP_MIN_SEC = 6              # 検索の間隔。短くしすぎるとGoogleに断られやすくなる（3〜7秒では約半分が失敗した）
SLEEP_MAX_SEC = 15
RETRY_COUNT = 1                # Googleに断られたとき、やり直す回数
RETRY_WAIT_MIN_SEC = 25        # やり直す前に待つ時間
RETRY_WAIT_MAX_SEC = 45
BLOCK_STREAK = 8               # 価格が取れない検索がこの回数続いたら一休みする
BLOCK_PAUSE_MIN_SEC = 240      # 一休みの長さ（4〜6分）。休んでもだめなら、その回は打ち切り
BLOCK_PAUSE_MAX_SEC = 360
LOW_SUCCESS_PCT = 30           # 価格が取れた割合がこれ未満なら Telegram で知らせる（1日1回）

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
