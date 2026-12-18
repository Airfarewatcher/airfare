"""東京行き 運賃アラートボット（完全無料版）
CLT発の エコノミー／プレミアムエコノミー／ビジネス（全社）＋ ZIPAIR Full-Flat（西海岸・ヒューストン発）を見張る。監視枠は config.WATCHES で増減できる。

価格データ : fast-flights（Googleフライトの検索結果を取得）
セール情報 : Secret Flying / The Flight Deal のRSS
通知       : Telegram
実行環境   : GitHub Actions（1日1回）

使い方:
  python bot.py            通常実行（検索→判定→通知→state.json保存）
  python bot.py --dry-run  通知せず結果を表示するだけ
  python bot.py --test     Telegramにテスト通知を送り、1日程だけ検索してみる
  python bot.py --rss-only セール情報のRSSだけをチェック（運賃検索はしない。2時間おき用）
"""

from __future__ import annotations

import html
import json
import re
import os
import random
import statistics
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("America/New_York")  # 「1日」の区切りはシャーロットの日付で数える
from pathlib import Path

import config as C

STATE_PATH = Path(__file__).with_name("state.json")
DRY_RUN = "--dry-run" in sys.argv
TEST = "--test" in sys.argv
RSS_ONLY = "--rss-only" in sys.argv

# 今回の実行で、価格が取れた／該当なし／Googleに断られた回数
STATS = {"ok": 0, "none": 0, "err": 0, "streak": 0, "paused": False, "stopped": False}


class GoogleBlocked(Exception):
    """Googleに続けて断られたので、今回の検索を打ち切る"""


# ───────────────────────── 共通 ─────────────────────────
def log(*a):
    print(*a, flush=True)


def load_state() -> dict:
    state = json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else {}
    state.setdefault("watches", {})
    # 旧形式（監視枠が1つだけだった頃）の履歴を "clt" 枠に引き継ぐ
    if "fares" in state:
        state["watches"].setdefault("clt", {"fares": state.pop("fares"),
                                            "route_low": state.pop("route_low", None)})
    for k, v in {"rss_seen": [], "fail_runs": 0, "fail_alerted": False,
                 "last_summary": None}.items():
        state.setdefault(k, v)
    return state


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True))


def telegram(text: str) -> None:
    if DRY_RUN:
        log("── [通知（dry-run）] ──\n" + text + "\n")
        return
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    data = urllib.parse.urlencode({
        "chat_id": chat_id, "text": text, "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    with urllib.request.urlopen(url, data=data, timeout=30) as r:
        r.read()


def money(v: float) -> str:
    return f"${v:,.0f}"


# ───────────────────────── 日程 ─────────────────────────
def search_dates(today: date, w: dict | None = None) -> list[tuple[date, date]]:
    """検索する (出発日, 帰国日) の一覧。監視枠に anchor_date / step_days / stay_days があればそれを使う。"""
    w = w or {}
    anchor = date.fromisoformat(w.get("anchor_date", C.ANCHOR_DATE))
    step = w.get("step_days", C.STEP_DAYS)
    stays = w.get("stay_days", C.STAY_DAYS)
    lo = today + timedelta(days=C.MIN_LEAD_DAYS)
    hi = today + timedelta(days=C.HORIZON_DAYS)
    # anchor より前に戻って範囲の先頭を探す
    k = (lo - anchor).days // step
    d = anchor + timedelta(days=k * step)
    out = []
    while d <= hi:
        if d >= lo:
            for stay in stays:
                out.append((d, d + timedelta(days=stay)))
        d += timedelta(days=step)
    return out


# ───────────────────────── 運賃検索 ─────────────────────────
def cheapest_from_html(html_text: str):
    """Googleフライトの応答から (最安値, 航空会社) を取り出す。0件なら None。

    fast-flights 標準の解析は、価格と無関係な付加情報（航空連合・機材など）の
    形が想定と違うだけで全体が失敗するため、価格と航空会社だけを自前で読む。
    """
    from selectolax.lexbor import LexborHTMLParser

    doc = LexborHTMLParser(html_text)
    script = doc.css_first(r"script.ds\:1")
    if script is None:
        t = doc.css_first("title")
        title = re.sub(r"\s+", " ", t.text()).strip()[:60] if t else "なし"
        low = html_text.lower()
        if "unusual traffic" in low or "/sorry/" in low or "captcha" in low:
            kind = "ブロック（unusual traffic）"
        elif "consent" in low and "before you" in low:
            kind = "同意画面"
        else:
            kind = "不明"
        raise RuntimeError(f"Googleの応答に結果データがありません［種類:{kind} / 題名:{title} / {len(html_text)}文字］")
    js = script.text()
    if "data:" not in js:
        raise RuntimeError("結果データの形式が想定と違います")
    data = js.split("data:", 1)[1].rsplit(",", 1)[0]
    if data.endswith("errorHasStatus: true"):
        log("    （Googleが errorHasStatus を返した）")
        return None  # Google側が「該当なし」と返した
    payload = json.loads(data)

    best = None
    for section in payload[2:4] if isinstance(payload, list) else []:
        if not section or not section[0]:
            continue
        for item in section[0]:
            try:
                price = item[1][0][1]
                airlines = item[0][1] or []
            except (IndexError, TypeError, KeyError):
                continue
            if isinstance(price, (int, float)) and price > 0:
                if best is None or price < best[0]:
                    best = (price, ", ".join(map(str, airlines)))
    if best is None and isinstance(payload, list):
        shape = [type(x).__name__ + (f"[{len(x)}]" if isinstance(x, list) else "") for x in payload[:6]]
        log(f"    （結果データはあるが価格なし: 長さ{len(payload)} 先頭の形 {shape}）")
    return best


def run_query(w: dict, legs: list, trip: str):
    """1回分の検索。(price, airlines, google_url) または None"""
    from fast_flights import FlightQuery, Passengers, create_query, fetch_flights_html

    opts = dict(airlines=w.get("airlines"), max_stops=w.get("max_stops"))
    q = create_query(
        flights=[FlightQuery(date=d.isoformat(), from_airport=a, to_airport=b, **opts)
                 for d, a, b in legs],
        trip=trip,
        seat=w["seat"],
        passengers=Passengers(adults=C.ADULTS),
        language="en-US",
        currency=C.CURRENCY,
    )
    try:
        best = cheapest_from_html(fetch_flights_html(q))
    finally:
        time.sleep(random.uniform(C.SLEEP_MIN_SEC, C.SLEEP_MAX_SEC))
    if best is None:
        log(f"    該当なし（Googleフライトで確認: {q.url()}）")
        return None
    return best[0], best[1], q.url()


def search_fare(w: dict, dep: date, ret: date, orig: str, dest: str):
    """最安値を返す（one_way の枠は片道、それ以外は往復）。(price, airlines, google_url) または None"""
    if w.get("one_way"):
        return run_query(w, [(dep, orig, dest)], "one-way")
    if w.get("split_oneways"):
        # 片道単位で売る航空会社（ZIPAIRなど）は、行き・帰りを別々に検索して合計
        out = run_query(w, [(dep, orig, dest)], "one-way")
        if out is None:
            return None
        back = run_query(w, [(ret, dest, orig)], "one-way")
        if back is None:
            return None
        names = ", ".join(dict.fromkeys(f"{out[1]}, {back[1]}".split(", ")))
        return out[0] + back[0], names, out[2]
    return run_query(w, [(dep, orig, dest), (ret, dest, orig)], "round-trip")


def note_result(kind: str) -> None:
    """検索結果を数え、価格が取れない状態が続いたら一休み、それでもだめなら打ち切る。"""
    STATS[kind] += 1
    if kind == "ok":
        STATS["streak"] = 0
        return
    STATS["streak"] += 1
    if STATS["streak"] < C.BLOCK_STREAK:
        return
    if not STATS["paused"]:
        STATS["paused"], STATS["streak"] = True, 0
        wait = random.uniform(C.BLOCK_PAUSE_MIN_SEC, C.BLOCK_PAUSE_MAX_SEC)
        log(f"  ⏸ {C.BLOCK_STREAK}回続けて価格が取れないので {wait/60:.0f}分休みます")
        time.sleep(wait)
        return
    STATS["stopped"] = True
    log("  ⛔ 休んだあとも価格が取れないので、今回の検索はここで打ち切ります")
    raise GoogleBlocked()


def best_for_dates(w: dict, dep: date, ret: date):
    """出発空港×到着空港の組み合わせのうち最安を返す。"""
    best = None
    for orig in w["origins"]:
        for dest in w["destinations"]:
            r, failed = None, True
            for attempt in range(1 + C.RETRY_COUNT):
                try:
                    r = search_fare(w, dep, ret, orig, dest)
                    failed = False
                    break
                except Exception as e:  # ネットワーク・Google側の変更など
                    log(f"  ! {orig}-{dest} {dep}→{ret}: {type(e).__name__}: {e}")
                    if attempt < C.RETRY_COUNT:
                        # Googleに断られたときは、少し長めに待ってからやり直す
                        time.sleep(random.uniform(C.RETRY_WAIT_MIN_SEC, C.RETRY_WAIT_MAX_SEC))
                        log("    → やり直し")
            note_result("ok" if r else ("err" if failed else "none"))
            if r and (best is None or r[0] < best[0]):
                best = (*r, f"{orig}→{dest}")
    return best  # (price, airlines, url, route) or None


# ───────────────────────── 判定 ─────────────────────────
def evaluate(entry: dict, price: float, route_low: float | None, threshold: float) -> list[str]:
    """通知理由のリストを返す（空なら通知しない）。entryは更新前の状態。"""
    hist = [p for _, p in entry.get("history", [])]
    reasons = []
    if price <= threshold:
        reasons.append(f"目標額 {money(threshold)} 以下")
    if len(hist) >= C.MIN_HISTORY:
        med = statistics.median(hist)
        if price <= med * (1 - C.DROP_PCT / 100):
            reasons.append(f"急落：この日程のふだんの相場 {money(med)} より {100 - price / med * 100:.0f}% 安い")
    if route_low is not None and price <= route_low * (1 - C.REALERT_PCT / 100):
        reasons.append(f"全日程を通じた最安値を更新（前回まで {money(route_low)}）")
    # 「この日程の最安値更新」は小さな値動きでも起きるので、他の理由があるときの補足だけにする
    if reasons and len(hist) >= C.MIN_HISTORY and price < min(hist):
        reasons.append(f"この日程の過去最安（前回まで {money(min(hist))}）")
    return reasons


def error_fare_check(entry: dict, price: float, watch_ref: float | None):
    """エラー運賃らしい極端な安さか判定する。該当すれば理由の文字列、なければ None。

    比べる相場は、その日程の記録が十分あればその中央値、なければ同じ枠の全日程の中央値。
    """
    hist = [p for _, p in entry.get("history", [])]
    if len(hist) >= C.MIN_HISTORY:
        ref, what = statistics.median(hist), "この日程のふだんの相場"
    elif watch_ref:
        ref, what = watch_ref, "この枠の全日程の相場"
    else:
        return None
    if price <= ref * (1 - C.ERROR_PCT / 100):
        return f"🚨 エラー運賃の可能性：{what} {money(ref)} より {100 - price / ref * 100:.0f}% 安い"
    return None


def should_alert(entry: dict, price: float, reasons: list[str], threshold: float, today: str) -> bool:
    # 目標額以下の間は、値上がり・値下がりに関係なく「1日1回」通知する。
    # 同じ日の2回目以降は、前回の通知よりさらに3%以上下がったとき、またはエラー運賃の可能性があるときだけ。
    if price <= threshold:
        if entry.get("last_alert_day") != today:
            return True
        last = entry.get("last_alert")
        return (last is not None and price <= last * (1 - C.REALERT_PCT / 100)) or any(
            x.startswith("🚨") for x in reasons)
    last = entry.get("last_alert")
    # 通知後、価格が「通知時より10%以上高く」かつ「目標額より高く」戻ったら、再び通知できる状態にする。
    # （目標額より安いまま値上がりしただけでは再通知しない）
    if last is not None and price > max(last * 1.10, threshold):
        entry["last_alert"] = None
        last = None
    if not reasons:
        return False
    return last is None or price <= last * (1 - C.REALERT_PCT / 100)


# ───────────────────────── RSS ─────────────────────────
def _tag(block: str, name: str) -> str:
    m = re.search(rf"<{name}\b[^>]*>(.*?)</{name}>", block, re.S | re.I)
    if not m:
        return ""
    v = m.group(1).strip()
    v = re.sub(r"^<!\[CDATA\[(.*)\]\]>$", r"\1", v, flags=re.S)
    return html.unescape(v).strip()


def parse_feed(raw: bytes) -> list[tuple[str, str, str]]:
    """RSSを (タイトル, リンク, 本文) のリストにする。XMLが崩れていても読めるだけ読む。"""
    try:
        root = ET.fromstring(raw)
        return [((i.findtext("title") or "").strip(), (i.findtext("link") or "").strip(),
                 i.findtext("description") or "") for i in root.iter("item")]
    except ET.ParseError:
        text = raw.decode("utf-8", "replace")
        blocks = re.findall(r"<item\b.*?</item>", text, re.S | re.I)
        if not blocks:
            head = re.sub(r"\s+", " ", text[:120])
            raise RuntimeError(f"フィードではない応答（アクセス制限の可能性）: {head}")
        return [(_tag(b, "title"), _tag(b, "link"), _tag(b, "description")) for b in blocks]


def rss_cabin(text: str) -> str:
    """記事の本文からクラスを推定して、通知に付ける目印を返す。"""
    if "first class" in text:
        return "（ファースト）"
    if "business class" in text or "lie-flat" in text or "lie flat" in text:
        return "（ビジネス）"
    if "premium economy" in text:
        return "（プレミアムエコノミー）"
    return ""


def check_rss(state: dict) -> None:
    seen = set(state.get("rss_seen", []))
    first_run = not seen
    dest_kw = [k.lower() for k in C.RSS_DEST_KEYWORDS]
    orig_kw = [k.lower() for k in C.RSS_ORIGIN_KEYWORDS]
    new_seen = list(state.get("rss_seen", []))
    for feed in C.RSS_FEEDS:
        try:
            req = urllib.request.Request(feed, headers={
                "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                               "(KHTML, like Gecko) Chrome/129.0 Safari/537.36"),
                "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            })
            with urllib.request.urlopen(req, timeout=30) as r:
                items = parse_feed(r.read())
        except Exception as e:
            log(f"  ! RSS {feed}: {type(e).__name__}: {e}")
            continue
        log(f"  RSS {feed}: {len(items)} 件")
        for title, link, desc in items:
            if not link or link in seen:
                continue
            seen.add(link)
            new_seen.append(link)
            text = f"{title} {desc}".lower()
            if first_run:
                continue  # 初回は既存記事を既読にするだけ（大量通知を防ぐ）
            dest_ok = any(k in text for k in dest_kw)
            is_error = any(k in title.lower() for k in ("error fare", "mistake fare"))
            na_origin = (any(k in text for k in ("usa", "u.s.", "united states", "canada"))
                         or any(k in text for k in orig_kw))
            cabin = rss_cabin(text)
            if is_error and dest_ok and na_origin:
                # エラー運賃は出発地を問わず（米国・カナダ発なら）日本行きを全部通知
                telegram(f"🚨 <b>エラー運賃{cabin}</b>\n{html.escape(title)}\n{html.escape(link)}\n"
                         "※航空会社が取り消すことがあります。発券が確定するまでホテル等は予約しないでください")
            elif dest_ok and any(k in text for k in orig_kw):
                telegram(f"📰 <b>セール情報{cabin}</b>\n{html.escape(title)}\n{html.escape(link)}")
    state["rss_seen"] = new_seen[-400:]


# ───────────────────────── メイン ─────────────────────────
def run_watch(w: dict, ws: dict, dates, today: date, now: str) -> list:
    """1つの監視枠を検索・判定・通知する。取れた価格のリストを返す。"""
    fares = ws.setdefault("fares", {})
    route_low = ws.get("route_low")
    had_low = route_low is not None  # 初回は「全期間最安」の通知をしない
    current = []
    # エラー運賃判定用：この枠の各日程の直近価格の中央値（日程が5つ以上あるときだけ使う）
    lasts = [e["history"][-1][1] for e in fares.values() if e.get("history")]
    watch_ref = statistics.median(lasts) if len(lasts) >= 5 else None
    log(f"[{w['name']}] {len(dates)} 日程 × {len(w['origins']) * len(w['destinations'])} 区間 ({w['seat']})")

    for dep, ret in dates:
        key = f"{dep}" if w.get("one_way") else f"{dep}_{ret}"
        r = best_for_dates(w, dep, ret)
        if r is None:
            log(f"  {key}: 価格なし")
            continue
        price, airlines, url, route = r
        log(f"  {key}: {money(price)} {route} {airlines}")
        current.append((price, dep, ret, route, airlines))

        entry = fares.setdefault(key, {"history": [], "last_alert": None})
        reasons = evaluate(entry, price, route_low if had_low else None, w["threshold"])
        err = error_fare_check(entry, price, watch_ref)
        if err:  # 「急落」と同じ内容になるので、エラー運賃の行にまとめる
            reasons = [err] + [x for x in reasons if not x.startswith("急落")]
        if should_alert(entry, price, reasons, w["threshold"], today.isoformat()) and not TEST:
            head = "🚨🚨 <b>エラー運賃の可能性</b> 🚨🚨\n" if err else ""
            foot = ("\n※すぐ消えることがあります。米国発の航空券は購入後24時間以内なら無料で取り消せるのが一般的なので、"
                    "まず押さえてから判断を。航空会社が取り消す場合もあるので、発券確定までホテル等は予約しないでください") if err else ""
            telegram(
                head
                + f"{html.escape(w['label'])}\n<b>{route} {money(price)}</b>（{'片道' if w.get('one_way') else '往復'}）\n"
                + (f"{dep:%Y/%m/%d} 発\n" if w.get("one_way") else f"{dep:%Y/%m/%d} 発 → {ret:%Y/%m/%d} 帰\n")
                + f"{html.escape(airlines)}\n"
                + "\n".join(f"・{x}" for x in reasons)
                + f"\n<a href=\"{html.escape(url)}\">Googleフライトで見る</a>"
                + foot
            )
            entry["last_alert"] = price
            entry["last_alert_day"] = today.isoformat()
        entry["history"] = (entry["history"] + [[now, price]])[-C.HISTORY_LEN:]
        route_low = price if route_low is None else min(route_low, price)

    if not TEST:
        ws["route_low"] = route_low
    for k in list(fares):  # 出発日が過ぎた日程を削除
        if date.fromisoformat(k.split("_")[0]) < today:
            del fares[k]
    return current


def main() -> None:
    state = load_state()
    if RSS_ONLY:
        check_rss(state)
        if not DRY_RUN:
            save_state(state)
        log("RSSチェック完了")
        return
    today = datetime.now(timezone.utc).astimezone(LOCAL_TZ).date()
    now = datetime.now(timezone.utc).isoformat(timespec="minutes")
    dates = search_dates(today)
    if TEST:
        dates = dates[:1]
        telegram("✅ テスト通知：運賃アラートボットからTelegramに届きました。")

    results = {}
    for w in C.WATCHES:
        ws = state["watches"].setdefault(w["name"], {"fares": {}, "route_low": None})
        wdates = search_dates(today, w)[:1] if TEST else search_dates(today, w)
        if STATS["stopped"]:
            results[w["name"]] = []
            continue
        try:
            results[w["name"]] = run_watch(w, ws, wdates, today, now)
        except GoogleBlocked:
            results[w["name"]] = []
    got_any = any(results.values())

    total = STATS["ok"] + STATS["none"] + STATS["err"]
    log(f"検索結果：価格あり {STATS['ok']} / 該当なし {STATS['none']} / 失敗 {STATS['err']}（計{total}回）"
        + ("　※途中で打ち切り" if STATS["stopped"] else ""))
    # 価格がほとんど取れなかった日は、その日のうちに1回だけ知らせる
    if (not TEST and total and (STATS["stopped"] or STATS["ok"] / total < C.LOW_SUCCESS_PCT / 100)
            and state.get("low_success_day") != today.isoformat()):
        telegram(f"⚠️ 今回の運賃チェックは、Googleに断られて <b>{total}回中{STATS['ok']}回</b>しか価格が取れませんでした"
                 + ("（途中で打ち切り）" if STATS["stopped"] else "")
                 + "。\n通知が来なくても、安い運賃が無くなったとは限りません。気になる日程はGoogleフライトで直接確認してください。")
        state["low_success_day"] = today.isoformat()

    # 故障検知（Googleの仕様変更などで価格が取れなくなった場合）
    if got_any:
        if state.get("fail_alerted"):
            telegram("🔧 運賃の取得が復旧しました。")
        state["fail_runs"], state["fail_alerted"] = 0, False
    elif dates:
        state["fail_runs"] = state.get("fail_runs", 0) + 1
        if state["fail_runs"] >= C.FAIL_ALERT_AFTER_RUNS and not state.get("fail_alerted"):
            telegram(f"⚠️ {state['fail_runs']}回続けて運賃を取得できていません。"
                     "fast-flights の更新か、データ源の切り替えが必要かもしれません。")
            state["fail_alerted"] = True

    # 毎週月曜に生存確認を兼ねたまとめ
    if got_any and today.weekday() == 0 and state.get("last_summary") != today.isoformat() and not TEST:
        parts = []
        for w in C.WATCHES:
            cur = results[w["name"]]
            if not cur:
                parts.append(f"<b>{html.escape(w['label'])}</b>\n・価格を取得できませんでした")
                continue
            lines = [f"・{d:%m/%d}発 {money(p)}（{rt}）" for p, d, _, rt, _ in sorted(cur)[:3]]
            low = state["watches"][w["name"]]["route_low"]
            parts.append(f"<b>{html.escape(w['label'])}</b>\n" + "\n".join(lines)
                         + f"\n最安記録：{money(low)}")
        telegram("📋 <b>週間まとめ：最安の日程</b>\n\n" + "\n\n".join(parts))
        state["last_summary"] = today.isoformat()

    if not TEST:
        check_rss(state)
    if not TEST and not DRY_RUN:
        save_state(state)
    log("完了")


if __name__ == "__main__":
    main()
