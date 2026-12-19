"""東京行き 運賃アラートボット（SerpApi版）
CLT発エコノミー（全社）と ZIPAIR Full-Flat（ヒューストン・西海岸発）を見張る。監視枠は config.WATCHES で増減できる。

価格データ : SerpApi「Google Flights Calendar」API（無料プラン 月250回）
             1回の検索で、約2か月分の出発日すべての最安値がわかる
セール情報 : The Flight Deal などのRSS
通知       : Telegram
実行環境   : GitHub Actions（cron-job.org から1日1回起動）

使い方:
  python bot.py            通常実行（検索→判定→通知→state.json保存）
  python bot.py --dry-run  通知・保存はせず結果を表示するだけ（検索回数は使う）
  python bot.py --test     Telegramにテスト通知を送り、1回だけ検索してみる
  python bot.py --rss-only セール情報のRSSだけをチェック（検索回数は使わない）
"""

from __future__ import annotations

import html
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import config as C

LOCAL_TZ = ZoneInfo("America/New_York")  # 「1日」の区切りはシャーロットの日付で数える
STATE_PATH = Path(__file__).with_name("state.json")
DRY_RUN = "--dry-run" in sys.argv
TEST = "--test" in sys.argv
RSS_ONLY = "--rss-only" in sys.argv
SERPAPI_URL = "https://serpapi.com/search.json"
CLASS_NAME = {1: "economy", 2: "premium economy", 3: "business class", 4: "first class"}


# ───────────────────────── 共通 ─────────────────────────
def log(*a):
    print(*a, flush=True)


def load_state() -> dict:
    state = json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else {}
    for k, v in {"watches": {}, "rss_seen": [], "last_summary": None}.items():
        state.setdefault(k, v)
    # 旧版（Googleに直接アクセスしていた頃）の記録は使わないので消す
    for old in ("clt", "clt-pe", "clt-y", "zipair", "zipair-iah", "zipair-iah-out",
                "zipair-iah-back", "zipair-west-out", "zipair-west-back"):
        state["watches"].pop(old, None)
    for old in ("fail_runs", "fail_alerted", "low_success_day"):
        state.pop(old, None)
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


def hide_key(text: str) -> str:
    """ログ（公開リポジトリなので誰でも見られる）に APIキーが出ないようにする"""
    key = os.environ.get("SERPAPI_KEY", "")
    return text.replace(key, "***") if key else text


# ───────────────────────── SerpApi ─────────────────────────
def serpapi_get(params: dict, url: str = SERPAPI_URL) -> dict:
    q = dict(params, api_key=os.environ["SERPAPI_KEY"])
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(q),
                                 headers={"User-Agent": "airfare-bot/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(body).get("error", body)
        except ValueError:
            msg = body[:200]
        raise RuntimeError(hide_key(f"SerpApi HTTP {e.code}: {msg}")) from None
    if data.get("error"):
        raise RuntimeError(hide_key(f"SerpApi: {data['error']}"))
    return data


def searches_left() -> int | None:
    """今月の残り回数（この確認は回数に数えられない）"""
    try:
        acc = serpapi_get({}, "https://serpapi.com/account.json")
    except Exception as e:
        log(f"  ! 残り回数を確認できませんでした: {e}")
        return None
    for k in ("total_searches_left", "plan_searches_left"):
        if isinstance(acc.get(k), int):
            return acc[k]
    return None


def calendar(w: dict, start: date, end: date) -> dict[str, int]:
    """出発日ごとの最安値 {"2027-01-13": 893, ...} を返す（1回の検索）"""
    p = {
        "engine": "google_flights_calendar",
        "departure_id": w["origin"],
        "arrival_id": w["dest"],
        "type": "1" if w["trip"] == "round" else "2",
        "date_range_start": start.isoformat(),
        "date_range_end": end.isoformat(),
        "travel_class": str(w["travel_class"]),
        "currency": C.CURRENCY,
        "hl": "en",
        "gl": "us",
    }
    if w["trip"] == "round":
        p["round_trip_days"] = str(w["stay_days"])
    if w.get("airlines"):
        p["include_airlines"] = ",".join(w["airlines"])
    if w.get("nonstop"):
        p["stops"] = "1"
    try:
        data = serpapi_get(p)
    except RuntimeError as ex:
        # 空港を複数（カンマ区切り）にしたのが原因かもしれないので、1つにしてやり直す（失敗した検索は回数に数えられない）
        if "," not in w["origin"] + w["dest"]:
            raise
        alt = {"HND,NRT": "/m/07dfk"}  # 東京（羽田・成田の両方を含む）
        p["departure_id"] = alt.get(w["origin"], w["origin"].split(",")[0])
        p["arrival_id"] = alt.get(w["dest"], w["dest"].split(",")[0])
        log(f"  ! {ex} → 空港を {p['departure_id']}→{p['arrival_id']} にしてやり直し")
        data = serpapi_get(p)
    out = {}
    for row in data.get("prices") or []:
        d, price = row.get("outbound_date"), row.get("price")
        if d and isinstance(price, (int, float)) and price > 0 and not row.get("has_no_flights"):
            out[d] = int(price)
    return out


def calendar_retry(w: dict, s: date, e: date) -> dict[str, int]:
    """「結果なし」と言われたら、もう一度試し、それでもだめなら期間を半分ずつに分けて調べる。
    （SerpApiは結果が取れなかった検索を回数に数えない）"""
    try:
        return calendar(w, s, e)
    except RuntimeError as ex:
        if "any results" not in str(ex):
            raise
        log(f"  ! [{w['name']}] {s}〜{e}: 結果なし → もう一度")
    time.sleep(3)
    try:
        return calendar(w, s, e)
    except RuntimeError as ex:
        if "any results" not in str(ex) or (e - s).days < 20:
            raise
    mid = s + timedelta(days=(e - s).days // 2)
    log(f"  ! [{w['name']}] まだ結果なし → {s}〜{mid} と {mid + timedelta(days=1)}〜{e} に分けて検索")
    out, errs = {}, []
    for a, b in ((s, mid), (mid + timedelta(days=1), e)):
        try:
            out.update(calendar(w, a, b))
        except RuntimeError as ex:
            errs.append(ex)
        time.sleep(1)
    if not out and errs:
        raise errs[0]
    return out


def windows(w: dict, today: date) -> list[tuple[date, date, bool]]:
    """(開始日, 終了日, 毎日調べる枠か) の一覧。最後の短い端数は1つ前の枠にくっつける"""
    lo = today + timedelta(days=C.MIN_LEAD_DAYS)
    hi = today + timedelta(days=w["horizon_days"])
    out, s = [], lo
    while s <= hi:
        e = min(s + timedelta(days=C.WINDOW_DAYS - 1), hi)
        if out and (e - s).days < 14:
            out[-1] = (out[-1][0], e, out[-1][2])
        else:
            out.append((s, e, (s - today).days < w.get("daily_days", 0)))
        s = e + timedelta(days=1)
    return out


def google_link(w: dict, dep: str) -> str:
    orig = w["origin"].split(",")[0]
    dest = "Tokyo" if w["dest"] == "HND,NRT" else w["dest"].split(",")[0]
    cls = CLASS_NAME.get(w["travel_class"], "")
    if w["trip"] == "round":
        ret = (date.fromisoformat(dep) + timedelta(days=w["stay_days"])).isoformat()
        q = f"Flights from {orig} to {dest} on {dep} through {ret} {cls}"
    else:
        q = f"One way flights from {orig} to {dest} on {dep} {cls}"
    if w.get("airlines") == ["ZG"]:
        q += " ZIPAIR"
    return "https://www.google.com/travel/flights?hl=en&curr=USD&q=" + urllib.parse.quote(q)


# ───────────────────────── 判定 ─────────────────────────
def judge(w: dict, ws: dict, prices: dict[str, int], now: str) -> list[tuple]:
    """価格を記録し、通知すべき日程 (価格, 出発日, 理由) を返す"""
    fares = ws.setdefault("fares", {})
    ref = statistics.median(prices.values()) if len(prices) >= 10 else None
    hits = []
    for d, price in sorted(prices.items()):
        e = fares.setdefault(d, {"history": []})
        hist = [p for _, p in e["history"]]
        reasons = []
        if price <= w["threshold"]:
            reasons.append("目標額以下")
        if len(hist) >= C.MIN_HISTORY:
            med = statistics.median(hist)
            if price <= med * (1 - C.DROP_PCT / 100):
                reasons.append(f"急落（ふだん {money(med)} → {round((1 - price / med) * 100)}%安）")
        if ref and price <= ref * (1 - C.ERROR_PCT / 100):
            reasons.insert(0, f"🚨エラー運賃の可能性（この枠の相場 {money(ref)} の半額近く）")
        if reasons:
            hits.append((price, d, reasons))
        e["history"] = (e["history"] + [[now, price]])[-C.HISTORY_LEN:]
        low = ws.get("route_low")
        ws["route_low"] = price if low is None else min(low, price)
    return sorted(hits)


def notify(w: dict, hits: list[tuple]) -> None:
    trip = "往復" if w["trip"] == "round" else "片道"
    lines = []
    for price, d, reasons in hits[:C.MAX_LINES]:
        dd = date.fromisoformat(d)
        when = f"{dd:%Y/%m/%d}発"
        if w["trip"] == "round":
            when += f" → {dd + timedelta(days=w['stay_days']):%m/%d}帰"
        lines.append(f"・<b>{money(price)}</b> {when}\n　{'／'.join(reasons)}　"
                     f"<a href=\"{google_link(w, d)}\">見る</a>")
    more = f"\n（ほか {len(hits) - C.MAX_LINES} 日程）" if len(hits) > C.MAX_LINES else ""
    head = "🚨 " if any("🚨" in r for _, _, rs in hits for r in rs) else ""
    telegram(f"{head}<b>{html.escape(w['label'])}</b>（{trip}・目標 {money(w['threshold'])}）\n"
             + "\n".join(lines) + more
             + "\n※カレンダーの最安値です。航空会社・便は「見る」で確認してください")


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
def main() -> None:
    state = load_state()
    if RSS_ONLY:
        check_rss(state)
        if not DRY_RUN:
            save_state(state)
        log("RSSチェック完了")
        return

    today = datetime.now(timezone.utc).astimezone(LOCAL_TZ).date()
    today_s = today.isoformat()
    now = datetime.now(timezone.utc).isoformat(timespec="minutes")
    if TEST:
        telegram("✅ テスト通知：運賃アラートボット（SerpApi版）からTelegramに届きました。")

    left = searches_left()
    log(f"SerpApi 今月の残り回数: {left if left is not None else '不明'}")

    # 今日調べる (監視枠, 開始日, 終了日) を、大事な順（エコノミー→ZIPAIR、近い日程→遠い日程）に並べる
    plan = []
    for w in C.WATCHES:
        for s, e, daily in windows(w, today):
            if TEST or daily or today.weekday() in w.get("weekdays", []):
                plan.append((w, s, e))
    if TEST:
        plan = plan[:1]
    if left is not None and len(plan) > left - C.RESERVE_SEARCHES:
        n = max(0, left - C.RESERVE_SEARCHES)
        log(f"残り回数が少ないので {len(plan)} 回のうち {n} 回だけ検索します")
        plan = plan[:n]
    log(f"今日の検索: {len(plan)} 回")

    got = {w["name"]: {} for w in C.WATCHES}
    errors = []
    for w, s, e in plan:
        try:
            prices = calendar_retry(w, s, e)
            got[w["name"]].update(prices)
            rng = f"{min(prices)}〜{max(prices)}" if prices else "なし"
            low = f"最安 {money(min(prices.values()))}" if prices else ""
            log(f"[{w['name']}] {s}〜{e}: {len(prices)}日分（{rng}） {low}")
        except Exception as ex:
            errors.append(f"{w['label']} {s:%m/%d}〜: {ex}")
            log(f"  ! [{w['name']}] {s}〜{e}: {ex}")
        time.sleep(1)

    for w in C.WATCHES:
        prices = got[w["name"]]
        if not prices:
            continue
        ws = state["watches"].setdefault(w["name"], {"fares": {}, "route_low": None})
        hits = judge(w, ws, prices, now)
        cheapest = sorted((p, d) for d, p in prices.items())[:3]
        log(f"[{w['name']}] 安い日程: " + ", ".join(f"{d} {money(p)}" for p, d in cheapest))
        if hits and (ws.get("last_notify_day") != today_s or TEST):
            notify(w, hits)
            ws["last_notify_day"] = today_s
        # 出発日が過ぎた日程を削除
        for d in [d for d in ws["fares"] if date.fromisoformat(d) < today]:
            del ws["fares"][d]

    # 問題があったら1日1回知らせる
    if not TEST and state.get("warn_day") != today_s:
        warn = []
        if errors:
            warn.append(f"⚠️ 運賃の検索で {len(errors)} 件エラーがありました。\n"
                        + "\n".join(html.escape(x) for x in errors[:3]))
        if left is not None and left - len(plan) < C.LOW_LEFT_WARN:
            warn.append(f"⚠️ SerpApi の今月の残りが約 {max(0, left - len(plan))} 回です。"
                        "足りなくなると、月が替わるまで検索を止めます。")
        if warn:
            telegram("\n\n".join(warn))
            state["warn_day"] = today_s

    # 毎週月曜に生存確認を兼ねたまとめ
    if today.weekday() == 0 and state.get("last_summary") != today_s and not TEST:
        parts = []
        for w in C.WATCHES:
            prices = got[w["name"]]
            if not prices:
                parts.append(f"<b>{html.escape(w['label'])}</b>\n・今回は取得できませんでした")
                continue
            best = sorted((p, d) for d, p in prices.items())[:3]
            low = state["watches"][w["name"]].get("route_low")
            parts.append(f"<b>{html.escape(w['label'])}</b>\n"
                         + "\n".join(f"・{date.fromisoformat(d):%m/%d}発 {money(p)}" for p, d in best)
                         + f"\n最安記録：{money(low)}")
        left_txt = f"\n\n（SerpApi 今月の残り 約{left - len(plan)}回）" if left is not None else ""
        telegram("📋 <b>週間まとめ：最安の日程</b>\n\n" + "\n\n".join(parts) + left_txt)
        state["last_summary"] = today_s

    if not TEST:
        check_rss(state)
    if not TEST and not DRY_RUN:
        save_state(state)
    log("完了")


if __name__ == "__main__":
    main()
