"""設定ファイル — ここだけ書き換えれば動作を調整できます。

価格データは SerpApi（無料プラン：月250回）の「Googleフライト カレンダー」を使います。
1回の検索で、約2か月分の出発日すべての最安値がわかります。
"""

# ── 見張る路線（監視枠） ──────────────────────
#   origin / dest : 空港コード。カンマ区切りで複数指定すると、その中で一番安い便
#   trip          : "round"（往復）または "oneway"（片道）
#   stay_days     : 往復のときの滞在日数
#   travel_class  : 1=エコノミー 2=プレミアムエコノミー 3=ビジネス 4=ファースト
#   airlines      : 航空会社を絞る場合の2レターコード（None なら全社）
#   nonstop       : True なら直行便のみ
#   threshold     : この金額（USD）以下の日程を通知
#   horizon_days  : 何日先の出発日まで調べるか
#   daily_days    : この日数より先の出発日は、毎日ではなく weekdays の曜日だけ調べる（回数の節約）
#   weekdays      : 0=月 1=火 2=水 3=木 4=金 5=土 6=日
WATCHES = [
    {
        "name": "y-cal",
        "label": "✈️ CLT発 エコノミー",
        "origin": "CLT",
        "dest": "HND,NRT",
        "trip": "round",
        "stay_days": 21,
        "travel_class": 1,
        "airlines": None,
        "nonstop": False,
        "threshold": 1300,
        "horizon_days": 365,
        "daily_days": 240,     # 約8か月先までは毎日、それより先は月曜・木曜だけ
        "weekdays": [0, 3],
    },
    {
        "name": "zg-iah-out",
        "label": "🟢 ZIPAIR Full-Flat 往路（ヒューストン→成田）",
        "origin": "IAH",
        "dest": "NRT",
        "trip": "oneway",
        "travel_class": 3,
        "airlines": ["ZG"],
        "nonstop": True,
        "threshold": 1500,
        "horizon_days": 250,
        "daily_days": 0,       # ZIPAIRは月曜だけ
        "weekdays": [0],
    },
    {
        "name": "zg-iah-back",
        "label": "🟢 ZIPAIR Full-Flat 復路（成田→ヒューストン）",
        "origin": "NRT",
        "dest": "IAH",
        "trip": "oneway",
        "travel_class": 3,
        "airlines": ["ZG"],
        "nonstop": True,
        "threshold": 1500,
        "horizon_days": 250,
        "daily_days": 0,
        "weekdays": [0],
    },
    {
        "name": "zg-west-out",
        "label": "🟢 ZIPAIR Full-Flat 往路（LA・SF→成田）",
        "origin": "LAX,SFO",
        "dest": "NRT",
        "trip": "oneway",
        "travel_class": 3,
        "airlines": ["ZG"],
        "nonstop": True,
        "threshold": 1500,
        "horizon_days": 250,
        "daily_days": 0,
        "weekdays": [0],
    },
    {
        "name": "zg-west-back",
        "label": "🟢 ZIPAIR Full-Flat 復路（成田→LA・SF）",
        "origin": "NRT",
        "dest": "LAX,SFO",
        "trip": "oneway",
        "travel_class": 3,
        "airlines": ["ZG"],
        "nonstop": True,
        "threshold": 1500,
        "horizon_days": 250,
        "daily_days": 0,
        "weekdays": [0],
    },
]
# プレミアムエコノミーとビジネス（CLT発）は無料枠に入りきらないので、Googleフライトの価格トラッキングに任せる。

CURRENCY = "USD"
MIN_LEAD_DAYS = 7              # 何日後の出発から調べるか
WINDOW_DAYS = 60               # 1回の検索で調べる出発日の幅（約2か月）

# ── 無料枠の管理 ─────────────────────────────
# 1か月の目安：エコノミー 約145回 ＋ ZIPAIR 約70回 ＝ 約215回（無料枠250回）
RESERVE_SEARCHES = 10          # 残りがこの回数を切ったら、その月は検索を止める（テスト用に残しておく）
LOW_LEFT_WARN = 30             # 残りがこの回数を切ったら Telegram で知らせる（1日1回）

# ── 通知の条件 ───────────────────────────────
MAX_LINES = 6                  # 1通の通知に載せる日程の数（安い順）
DROP_PCT = 15                  # その出発日の過去の中央値より何%安ければ「急落」
ERROR_PCT = 40                 # その枠の全日程の中央値より何%以上安ければ「🚨エラー運賃の可能性」
MIN_HISTORY = 5                # 急落の判定に必要な過去データ数
HISTORY_LEN = 40               # 出発日ごとに保存する価格履歴の件数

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
