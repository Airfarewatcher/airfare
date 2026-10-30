"""本物の値動き（OANDA）で、4時間足の RSI クロスと RSI 接近アラートが鳴る場所を描いて Telegram に送る。

使い方: GitHub Actions の「rsi-chart」から、ペアと日数を選んで実行する
  PAIR: 例 EURJPY（既定）
  DAYS: 描く日数（既定 14）
ボットと同じ計算（main.py の rsinear_step）を、30分ごとの実行をまねて過去にさかのぼって当てはめる。
時刻は NY時間。チャートは TradingView の OANDA:ペア（4時間足、RSI 14 / 黄色い線 14）とほぼ同じになる。
"""

import os
import sys

import matplotlib
import numpy as np
import pandas as pd
import requests

matplotlib.use("Agg")
import matplotlib.pyplot as plt                     # noqa: E402
from matplotlib import font_manager as fm           # noqa: E402

import main                                         # noqa: E402

PAIR = os.environ.get("PAIR", "EURJPY").strip().upper().replace("/", "").replace("_", "")
DAYS = int(os.environ.get("DAYS", "14") or 14)
OUT = "rsi_chart.png"


def set_font() -> None:
    for path in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                 "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"):
        if os.path.exists(path):
            fm.fontManager.addfont(path)
            plt.rcParams["font.family"] = fm.FontProperties(fname=path).get_name()
            return


def fetch() -> pd.DataFrame:
    url = f"{main.OANDA_URL}/v3/instruments/{PAIR[:3]}_{PAIR[3:]}/candles"
    r = requests.get(url, headers={"Authorization": f"Bearer {main.OANDA_TOKEN}"},
                     params={"granularity": "M15", "count": 5000, "price": "M"}, timeout=30)
    r.raise_for_status()
    rows = [(c["time"], float(c["mid"]["o"]), float(c["mid"]["h"]), float(c["mid"]["l"]), float(c["mid"]["c"]))
            for c in r.json()["candles"]]
    df = pd.DataFrame(rows, columns=["time", "Open", "High", "Low", "Close"])
    df.index = pd.to_datetime(df.pop("time"), utc=True)
    df.index.name = None
    return df


def run() -> int:
    if not main.OANDA_TOKEN:
        print("[ERROR] OANDA_API_TOKEN がありません")
        return 1
    set_font()
    m15 = fetch()
    main.KEEP_BARS = 10 ** 9
    h4 = main.resample_tf(m15, "NY4H", 240)
    rsi = main.rsi_tv(h4["Close"], main.RSICROSS_RSI_PERIOD)
    ma = rsi.rolling(main.RSICROSS_MA_PERIOD).mean()
    crosses = [(i, main.cross_at(rsi, ma, i)) for i in range(1, len(h4)) if main.cross_at(rsi, ma, i)]
    cross_bars = {i for i, _ in crosses}

    # 30分ごとの実行をまねて、RSI 接近アラートを当てはめる
    main.KEEP_BARS = 400
    start = h4.index[-1] + pd.Timedelta(hours=4) - pd.Timedelta(days=DAYS)
    real_now = pd.Timestamp.now
    now = [None]
    main.pd.Timestamp.now = staticmethod(lambda tz=None: now[0])
    state, alerts = {}, []
    for t in pd.date_range(start.floor("30min"), m15.index[-1], freq="30min"):
        d = m15[m15.index <= t]
        if len(d) == 0 or d.index[-1] < t - pd.Timedelta(minutes=15):
            continue                                 # 市場が閉まっている時間
        now[0] = t + pd.Timedelta(minutes=2)
        msg = main.rsinear_step(PAIR, d, state)
        if msg:
            alerts.append((now[0], "下抜け" in msg))
    main.pd.Timestamp.now = real_now

    a = int(h4.index.searchsorted(start))
    hh = h4.iloc[a:]
    x = np.arange(len(hh))
    pos = lambda t: int(h4.index.searchsorted(t, side="right") - 1)   # noqa: E731

    fig, (ax, ar) = plt.subplots(2, 1, figsize=(10, 8), sharex=True, gridspec_kw={"height_ratios": [1.2, 1]})
    ax.vlines(x, hh["Low"], hh["High"], color="#777", lw=0.8)
    body = (hh["Close"] - hh["Open"]).abs()
    ax.bar(x, body.where(body > 0, (hh["High"] - hh["Low"]) * 0.02), bottom=np.minimum(hh["Open"], hh["Close"]),
           width=0.7, color=np.where(hh["Close"] >= hh["Open"], "#26a69a", "#ef5350"))
    ax.set_ylabel("値段（4時間足・OANDA 中間値）")
    ax.grid(alpha=.25)
    ar.plot(x, rsi.iloc[a:], color="#2962ff", lw=1.8, label=f"RSI({main.RSICROSS_RSI_PERIOD})")
    ar.plot(x, ma.iloc[a:], color="#f2c200", lw=1.8, label=f"黄色い線（{main.RSICROSS_MA_PERIOD}）")
    ar.set_ylabel("RSI")
    ar.grid(alpha=.25)
    first = True
    for i, d in crosses:
        if i >= a:
            ar.scatter([i - a], [rsi.iloc[i]], s=80, marker="^" if d == "up" else "v", color="#d62728", zorder=6,
                       label="クロスの通知（足が閉じてから）" if first else None)
            first = False
    n_hit = 0
    for t, _ in alerts:
        k = pos(t)
        if k < a:
            continue
        hit = k in cross_bars
        n_hit += hit
        xp = (k - a) - 0.5 + (t - h4.index[k]).total_seconds() / 14400
        col = "#7b2cbf" if hit else "#999"
        for axx in (ax, ar):
            axx.axvline(xp, color=col, lw=1.4, ls="--")
    ar.plot([], [], color="#7b2cbf", ls="--", label="接近の通知（その足で抜けた）")
    ar.plot([], [], color="#999", ls="--", label="接近の通知（抜けなかった）")
    ar.legend(loc="lower left", fontsize=8, ncol=2, framealpha=.95)
    step = max(len(hh) // 8, 1)
    ar.set_xticks(x[::step])
    ar.set_xticklabels([h4.index[a + i].tz_convert("America/New_York").strftime("%m/%d %H時") for i in x[::step]],
                       fontsize=8)
    fig.suptitle(f"{PAIR} 4時間足：RSI クロスと接近アラート（OANDA、直近{DAYS}日、NY時間）", fontsize=13)
    fig.tight_layout()
    fig.savefig(OUT, dpi=130)

    n_alert = sum(1 for t, _ in alerts if pos(t) >= a)
    n_cross = sum(1 for i, _ in crosses if i >= a)
    caption = (f"{PAIR} 4h 直近{DAYS}日（OANDA・NY時間）\n"
               f"接近の通知 {n_alert} 回（その足で抜けた {n_hit} 回）／クロス {n_cross} 回\n"
               "紫の点線: 接近→抜けた / 灰色: 抜けなかった / 赤▲▼: 閉じてからのクロス")
    print(caption)
    if main.TELEGRAM_TOKEN and main.TELEGRAM_CHAT_ID:
        with open(OUT, "rb") as fh:
            r = requests.post(f"https://api.telegram.org/bot{main.TELEGRAM_TOKEN}/sendPhoto",
                              data={"chat_id": main.TELEGRAM_CHAT_ID, "caption": caption},
                              files={"photo": fh}, timeout=60)
        print(f"Telegram: {r.status_code}")
    return 0


if __name__ == "__main__":
    sys.exit(run())
