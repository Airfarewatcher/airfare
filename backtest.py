"""RCI 9・26・52 の3本接近のバックテスト（1回だけ手動で実行する）。

データ: OANDA（デモ口座の v20 API）の15分足を約2年分。売り値と買い値の両方を取り、
        判定と損益は中間値、コストは実際のスプレッド（シグナルの足の終値時点）で計算する
足    : 15分・30分・45分・1時間・2時間（ボットと同じ区切り。45分足・2時間足は NY時間17時起点）
シグナル: main.py の rcitrio_events と同じ（3本の幅が TRIO_GAP 以下に縮まった足。幅が
          TRIO_REARM_GAP 以上に開くまで再通知しない）
向き  : 天井圏（3本の平均が +60 以上）→ 売り、底圏（-60 以下）→ 買い（逆張り）
        中ほど → その足で RCI9 が上がっていれば買い、下がっていれば売り
        （逆の向きで入った場合の勝率は、TP と SL が同じ幅なのでおおよそ「100% − 勝率」）
エントリー: シグナルの足の終値
決済  : TP/SL（10/10・20/20・30/30 pips）の先に届いた方。15分足の高値・安値で判定し、
        同じ15分足で両方に届いたらその足の始値で決済。5日で決着しなければ5日後の値段で決済
        データの最後の5日間に出たシグナルは、決着まで見届けられないので除く
"""

import os
import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests

import main

YEARS = 2.0
COMBOS = [(10, 10), (20, 20), (30, 30)]
MAX_HOLD = pd.Timedelta(days=5)
ZONE_LEVEL = 60.0
TFS = {"15m": "15min", "30m": "30min", "45m": "NY45M", "1h": "60min", "2h": "NY2H"}
MAIN_COMBO = "20/20"          # 詳しい表で使う組み合わせ


def pip_size(pair: str) -> float:
    return 0.01 if pair.endswith("JPY") else 0.0001


def fetch_history(pair: str) -> pd.DataFrame | None:
    """OANDA から15分足を YEARS 年分取る（5000本ずつ）。列: Open/High/Low/Close（中間値）と Spread（終値時点）"""
    token = main.OANDA_TOKEN
    if not token:
        print("[ERROR] OANDA_API_TOKEN がありません")
        return None
    url = f"{main.OANDA_URL}/v3/instruments/{pair[:3]}_{pair[3:]}/candles"
    headers = {"Authorization": f"Bearer {token}"}
    start = datetime.now(timezone.utc) - timedelta(days=365 * YEARS)
    rows, frm = [], start
    for _ in range(40):
        params = {"granularity": "M15", "price": "BA", "count": 5000,
                  "from": frm.strftime("%Y-%m-%dT%H:%M:%SZ")}
        data = None
        for attempt in range(3):
            try:
                r = requests.get(url, params=params, headers=headers, timeout=30)
                if r.status_code == 200:
                    data = r.json()
                    break
                print(f"[WARN] {pair}: OANDA {r.status_code} {r.text[:120]}")
            except Exception as exc:              # noqa: BLE001
                print(f"[WARN] {pair}: {type(exc).__name__}")
            time.sleep(2)
        if not data or not data.get("candles"):
            break
        for c in data["candles"]:
            if not c.get("complete", True):
                continue
            b, a = c["bid"], c["ask"]
            rows.append((c["time"],
                         (float(b["o"]) + float(a["o"])) / 2, (float(b["h"]) + float(a["h"])) / 2,
                         (float(b["l"]) + float(a["l"])) / 2, (float(b["c"]) + float(a["c"])) / 2,
                         float(a["c"]) - float(b["c"])))
        last = pd.Timestamp(data["candles"][-1]["time"])
        if len(data["candles"]) < 5000:
            break
        frm = (last + pd.Timedelta(seconds=1)).to_pydatetime()
        time.sleep(0.2)
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["time", "Open", "High", "Low", "Close", "Spread"])
    df.index = pd.to_datetime(df.pop("time"), utc=True)
    df.index.name = None
    return df[~df.index.duplicated()].sort_index()


def signals(pair: str, m15: pd.DataFrame) -> list[dict]:
    main.KEEP_BARS = 10 ** 9
    out = []
    ps = pip_size(pair)
    spread_at = m15["Spread"]
    for tf, rule in TFS.items():
        df = main.resample_tf(m15[["Open", "High", "Low", "Close"]], rule, main.TF_MINUTES[tf])
        if df is None:
            continue
        c = df["Close"]
        r9, r26, r52 = main.rci(c, 9), main.rci(c, 26), main.rci(c, 52)
        for i in sorted(main.rcitrio_events(r9, r26, r52)):
            center = (r9.iloc[i] + r26.iloc[i] + r52.iloc[i]) / 3
            if center >= ZONE_LEVEL:
                zone, side = "天井圏", -1
            elif center <= -ZONE_LEVEL:
                zone, side = "底圏", 1
            else:
                move = r9.iloc[i] - r9.iloc[i - 1]
                if move == 0:
                    continue
                zone, side = "中ほど", 1 if move > 0 else -1
            close_time = df.index[i] + pd.Timedelta(minutes=main.TF_MINUTES[tf])
            k = spread_at.index.searchsorted(close_time) - 1      # シグナルの足の最後の15分足
            out.append({"pair": pair, "tf": tf, "zone": zone, "side": side, "time": close_time,
                        "entry": float(c.iloc[i]), "center": round(center, 1),
                        "spread": float(spread_at.iloc[max(k, 0)]) / ps})
    return out


def simulate(s: dict, m15: pd.DataFrame, opens, highs, lows, closes, tp: float, sl: float) -> float:
    """1回の取引の損益（価格差）。同じ15分足で TP と SL の両方に届いたら、その足の始値で決済。"""
    a = m15.index.searchsorted(s["time"])
    b = m15.index.searchsorted(s["time"] + MAX_HOLD)
    if a >= b:
        return np.nan
    e, side = s["entry"], s["side"]
    hi, lo = highs[a:b], lows[a:b]
    if side > 0:
        tp_hit, sl_hit = hi >= e + tp, lo <= e - sl
    else:
        tp_hit, sl_hit = lo <= e - tp, hi >= e + sl
    hit = np.flatnonzero(tp_hit | sl_hit)
    if hit.size == 0:
        return float((closes[b - 1] - e) * side)
    k = hit[0]
    if tp_hit[k] and sl_hit[k]:
        return float((opens[a + k] - e) * side)
    return tp if tp_hit[k] else -sl


def run() -> int:
    started = time.time()
    rows = []
    for pair in main.PAIRS:
        m15 = fetch_history(pair)
        if m15 is None or len(m15) < 1000:
            print(f"[WARN] {pair}: データ不足")
            continue
        ps = pip_size(pair)
        o, h, l, c = (m15[k].to_numpy() for k in ("Open", "High", "Low", "Close"))
        end = m15.index[-1]
        sig = signals(pair, m15)
        for s in sig:
            if s["time"] > end - MAX_HOLD:
                continue
            r = dict(s)
            for tp, sl in COMBOS:
                r[f"{tp}/{sl}"] = simulate(s, m15, o, h, l, c, tp * ps, sl * ps) / ps
            rows.append(r)
        print(f"[INFO] {pair}: {m15.index[0]:%Y-%m-%d}〜{end:%Y-%m-%d} 15分足 {len(m15)} 本 / シグナル {len(sig)} 件")
    if not rows:
        print("[ERROR] シグナルなし")
        return 1
    df = pd.DataFrame(rows).sort_values("time")
    df.to_csv("trades.csv", index=False)
    text, tg = summarize(df, time.time() - started)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    with open("backtest_result.md", "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    main.send_telegram(tg)
    return 0


def group_stats(g: pd.DataFrame, name: str, mid) -> dict:
    p = g[name].dropna()
    gg = g.loc[p.index]
    buy = p[gg["side"] > 0].mean() if (gg["side"] > 0).any() else np.nan
    sell = p[gg["side"] < 0].mean() if (gg["side"] < 0).any() else np.nan
    avg = np.nanmean([buy, sell]) if not (np.isnan(buy) and np.isnan(sell)) else np.nan
    return {"n": len(p), "wr": (p > 0).mean() * 100, "avg": avg,
            "err": 2 * p.std() / np.sqrt(len(p)) if len(p) > 1 else np.nan,
            "net": avg - gg["spread"].mean(), "spread": gg["spread"].mean(),
            "f1": p[gg["time"] < mid].mean(), "f2": p[gg["time"] >= mid].mean(), "buy": buy, "sell": sell}


def summarize(df: pd.DataFrame, elapsed: float) -> tuple[str, str]:
    mid = df["time"].min() + (df["time"].max() - df["time"].min()) / 2
    period = f"{df['time'].min():%Y-%m-%d}〜{df['time'].max():%Y-%m-%d}"
    names = [f"{tp}/{sl}" for tp, sl in COMBOS]
    groups = [("天井・底（逆張り）", df["zone"].isin(["天井圏", "底圏"])), ("中ほど（RCI9の向き）", df["zone"] == "中ほど")]
    md = [
        "## RCI 9・26・52 の3本接近 バックテスト", "",
        f"- 期間: {period}（OANDA 15分足、{df['pair'].nunique()}ペア）。前半・後半の境目は {mid:%Y-%m-%d}",
        f"- シグナル: {len(df)} 件",
        "- 向き: 天井圏 → 売り、底圏 → 買い（逆張り）／中ほど → RCI9 の向き",
        "- 勝率: TP と SL が同じ幅なので、損益分岐は50%。逆の向き（順張り）で入った場合はおおよそ 100% − 勝率",
        f"- 「1回あたり」「誤差±」「スプレッド後」は {MAIN_COMBO} pips の値。1回あたりは買いと売りの平均",
        "- 誤差±: 優位がなくても偶然これくらいはぶれる幅。1回あたりがこれより大きければ本物の可能性が高い",
        "- スプレッド後: シグナルの足の終値時点の実際のスプレッド（OANDA）を引いた値", "",
        "### 勝率（TP/SL pips）", "",
        "| 足 | 区分 | 件数 | " + " | ".join(names) + " |",
        "|---|---|---|" + "---|" * len(names),
    ]
    detail = ["", f"### 損益（{MAIN_COMBO} pips、1回あたり）", "",
              "| 足 | 区分 | 1回あたり | 誤差± | ｽﾌﾟﾚｯﾄﾞ | スプレッド後 | 前半 | 後半 | 買い | 売り |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    tg = ["<b>3本接近 バックテスト</b>", f"{period}・{len(df)}件（OANDA）", "",
          "<pre>足  区分 件数  勝率20/20 1回  ｽﾌﾟﾚｯﾄﾞ後"]
    for tf in TFS:
        for gname, mask in groups:
            g = df[(df["tf"] == tf) & mask]
            if g.empty:
                continue
            st = {nm: group_stats(g, nm, mid) for nm in names}
            md.append(f"| {tf} | {gname} | {st[names[0]]['n']} | " +
                      " | ".join(f"{st[nm]['wr']:.1f}%" for nm in names) + " |")
            m = st[MAIN_COMBO]
            detail.append(f"| {tf} | {gname} | **{m['avg']:+.2f}** | {m['err']:.2f} | {m['spread']:.1f} | "
                          f"**{m['net']:+.2f}** | {m['f1']:+.2f} | {m['f2']:+.2f} | {m['buy']:+.2f} | {m['sell']:+.2f} |")
            short = "天底" if gname.startswith("天井") else "中"
            tg.append(f"{tf:<3} {short:<2} {m['n']:>5} {m['wr']:5.1f}% {m['avg']:+5.2f} {m['net']:+6.2f}")
    md += detail
    md += ["", "### 区分ごとの内訳（20/20 勝率）", "", "| 足 | 天井圏（売り） | 底圏（買い） | 中ほど |", "|---|---|---|---|"]
    for tf in TFS:
        cells = []
        for z in ("天井圏", "底圏", "中ほど"):
            g = df[(df["tf"] == tf) & (df["zone"] == z)][MAIN_COMBO].dropna()
            cells.append(f"{(g > 0).mean() * 100:.1f}%（{len(g)}件）" if len(g) else "-")
        md.append(f"| {tf} | " + " | ".join(cells) + " |")
    md += ["", f"処理時間 {elapsed:.0f} 秒"]
    tg += ["</pre>", "1回: 20/20 の1回あたり pips（買い売り平均）。勝率50%が損益分岐", "詳しくは GitHub の Summary"]
    return "\n".join(md), "\n".join(tg)


if __name__ == "__main__":
    sys.exit(run())
