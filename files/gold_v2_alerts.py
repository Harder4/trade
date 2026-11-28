#!/usr/bin/env python3
"""
استراتيجية الذهب المطوّرة (V2): MOMENTUM 1H + EMA200 + TP3
- تعمل بشكل مستقل تماماً عن market_alerts.py
- صفقة واحدة فقط في كل مرة + وقف متحرك حقيقي + إغلاق بعد 24 ساعة
- تقارير النتائج بوحدة النقاط (Pips) ووحدة المخاطرة (R)
- تدعم وضع الاختبار الفوري عبر SEND_TEST=true أو --test
"""
import calendar
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TD_KEY = os.environ.get("TWELVE_DATA_API_KEY", "").strip()
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
DRY_RUN = os.environ.get("DRY_RUN") == "1"
SEND_TEST = os.environ.get("SEND_TEST", "").lower() in ("1", "true", "yes") or ("--test" in sys.argv)

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state" / "gold_v2.json"

SYMBOL = "XAU/USD"
THRESHOLD = 0.55
EMA_PERIOD = 200
COOLDOWN_SEC = 120 * 60
MAX_GAP_SEC = 120 * 60
TRADE_MAX_SEC = 24 * 3600
PIP_SIZE = 0.10
RESULTS_CAP = 500
UA = "gold-v2-bot/1.0"


def fetch_json(url, retries=3):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "identity"})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8", errors="replace"))
        except (urllib.error.HTTPError, urllib.error.URLError):
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise


def fetch_1h_candles():
    q = urllib.parse.urlencode({
        "symbol": SYMBOL,
        "interval": "1h",
        "outputsize": 250,
        "timezone": "UTC",
        "apikey": TD_KEY,
    })
    data = fetch_json(f"https://api.twelvedata.com/time_series?{q}")
    if not isinstance(data, dict) or "values" not in data:
        msg = data.get("message", data) if isinstance(data, dict) else data
        raise RuntimeError(f"Twelve Data error: {msg}")

    candles = []
    for v in data["values"]:
        ts = calendar.timegm(time.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S"))
        candles.append({
            "ts": ts,
            "open": float(v["open"]),
            "high": float(v["high"]),
            "low": float(v["low"]),
            "close": float(v["close"]),
        })
    candles.sort(key=lambda x: x["ts"])
    now_ts = time.time()
    return [c for c in candles if (now_ts - c["ts"]) >= 3600]


def calc_ema(values, period):
    if not values:
        return []
    alpha = 2.0 / (period + 1)
    ema = [values[0]]
    for val in values[1:]:
        ema.append(alpha * val + (1 - alpha) * ema[-1])
    return ema


def to_pips(price_diff):
    return price_diff / PIP_SIZE


def send_telegram(text):
    if DRY_RUN or not TG_TOKEN or not TG_CHAT:
        print("---- [DRY_RUN أو بيانات تيليغرام غير موجودة] ----")
        print(text)
        return
    body = urllib.parse.urlencode({
        "chat_id": TG_CHAT,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=body)
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def load_state():
    if STATE.exists():
        s = json.loads(STATE.read_text(encoding="utf-8"))
    else:
        s = {}
    s.setdefault("open_trade", None)
    s.setdefault("last_alert_ts", 0)
    s.setdefault("last_processed_ts", 0)
    s.setdefault("results", [])
    return s


def save_state(s):
    if DRY_RUN:
        return
    STATE.parent.mkdir(parents=True, exist_ok=True)
    s["results"] = s["results"][-RESULTS_CAP:]
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


def stats_summary(results):
    if not results:
        return ""
    wins = sum(1 for r in results if r[2] > 0)
    be = sum(1 for r in results if r[2] == 0)
    losses = sum(1 for r in results if r[2] < 0)
    total_r = sum(r[1] for r in results)
    total_pips = sum(r[2] for r in results)
    wr = (wins / len(results)) * 100
    return (
        f"📈 <b>سجل الذهب V2:</b> {wins} ربح | {be} تعادل | {losses} خسارة ({wr:.0f}%)\n"
        f"💰 <b>المجموع التراكمي:</b> {total_pips:+.1f} pips ({total_r:+.1f}R)"
    )


def format_entry(tr, change, ema200_val):
    is_buy = tr["side"] == "BUY"
    signal = "🟢 شراء (BUY) 🔼" if is_buy else "🔴 بيع (SELL) 🔽"
    risk_pips = to_pips(abs(tr["entry"] - tr["sl"]))
    return "\n".join([
        "🥇 <b>[استراتيجية الذهب V2 — Momentum + EMA200]</b>",
        f"نوع الإشارة: {signal} ({change:+.2f}%)",
        f"📊 فلتر الاتجاه: السعر {'فوق' if is_buy else 'تحت'} EMA200 ({ema200_val:.2f})",
        "➖➖➖➖➖➖➖",
        f"📍 الدخول: <b>{tr['entry']:.2f}</b>",
        f"🎯 TP1 (نقل للـ BE): {tr['tp1']:.2f} (+{risk_pips:.1f} pips)",
        f"🎯 TP2 (نقل لـ TP1): {tr['tp2']:.2f} (+{risk_pips*2:.1f} pips)",
        f"🎯 TP3 (الهدف النهائي): {tr['tp3']:.2f} (+{risk_pips*3:.1f} pips)",
        f"🛑 وقف الخسارة: {tr['sl']:.2f} (-{risk_pips:.1f} pips)",
        "➖➖➖➖➖➖➖",
        "⚙️ إدارة الصفقة: صفقة واحدة فقط | إغلاق تلقائي بعد 24 ساعة",
    ])


def format_update(tr, ev, r_val, pips_val, results):
    side = "شراء" if tr["side"] == "BUY" else "بيع"
    head = f"🥇 <b>[تحديث الذهب V2]</b> — {side} @ {tr['entry']:.2f}"
    msgs = {
        "TP1_HIT": "✅ <b>تحقق الهدف 1!</b>\n🔒 تم نقل وقف الخسارة إلى نقطة الدخول (BE).",
        "TP2_HIT": "✅✅ <b>تحقق الهدف 2!</b>\n🔒 تم نقل وقف الخسارة إلى الهدف 1 (حجز +1R).",
        "WIN3": "🏆 <b>ربح كامل — تحقق الهدف 3!</b>",
        "TRAIL_TP1": "✅ <b>ربح — أُغلقت على الوقف المتحرك عند TP1</b>",
        "BE": "⚖️ <b>تعادل — عاد السعر لنقطة الدخول بعد TP1</b>",
        "LOSS": "❌ <b>خسارة — ضرب وقف الخسارة</b>",
        "TIME_CLOSE": "⏳ <b>إغلاق زمني (مرور 24 ساعة)</b>",
    }
    lines = [head, msgs[ev]]
    if ev not in ("TP1_HIT", "TP2_HIT"):
        lines.append(f"📐 النتيجة: <b>{pips_val:+.1f} pips</b> ({r_val:+.2f}R)")
        s = stats_summary(results)
        if s:
            lines.append("➖➖➖➖➖➖➖")
            lines.append(s)
    return "\n".join(lines)


def evaluate_open_trade(tr, candles):
    buy = tr["side"] == "BUY"
    risk = abs(tr["entry"] - tr["sl"]) or 1.0
    update_ev = None

    for c in candles:
        if c["ts"] <= tr["checked_ts"]:
            continue
        tr["checked_ts"] = c["ts"]
        hi, lo, cl = c["high"], c["low"], c["close"]

        if tr["tp2_hit"]:
            stop = tr["tp1"]
        elif tr["tp1_hit"]:
            stop = tr["entry"]
        else:
            stop = tr["sl"]

        sl_hit = (lo <= stop) if buy else (hi >= stop)
        tp1_hit = (hi >= tr["tp1"]) if buy else (lo <= tr["tp1"])
        tp2_hit = (hi >= tr["tp2"]) if buy else (lo <= tr["tp2"])
        tp3_hit = (hi >= tr["tp3"]) if buy else (lo <= tr["tp3"])

        if not tr["tp1_hit"]:
            if sl_hit:
                return ("LOSS", -1.0, -to_pips(risk), c["ts"])
            if tp3_hit:
                return ("WIN3", 3.0, to_pips(risk * 3.0), c["ts"])
            if tp2_hit:
                tr["tp1_hit"] = True
                tr["tp2_hit"] = True
                update_ev = "TP2_HIT"
            elif tp1_hit:
                tr["tp1_hit"] = True
                update_ev = "TP1_HIT"
        elif not tr["tp2_hit"]:
            if sl_hit:
                return ("BE", 0.0, 0.0, c["ts"])
            if tp3_hit:
                return ("WIN3", 3.0, to_pips(risk * 3.0), c["ts"])
            if tp2_hit:
                tr["tp2_hit"] = True
                update_ev = "TP2_HIT"
        else:
            if sl_hit:
                return ("TRAIL_TP1", 1.0, to_pips(risk), c["ts"])
            if tp3_hit:
                return ("WIN3", 3.0, to_pips(risk * 3.0), c["ts"])

        if (c["ts"] - tr["opened_ts"]) >= TRADE_MAX_SEC:
            diff = (cl - tr["entry"]) if buy else (tr["entry"] - cl)
            return ("TIME_CLOSE", diff / risk, to_pips(diff), c["ts"])

    if update_ev:
        return (update_ev, 0.0, 0.0, tr["checked_ts"])
    return None


def main():
    if not TD_KEY:
        sys.exit("TWELVE_DATA_API_KEY غير موجود.")

    candles = fetch_1h_candles()
    if len(candles) < EMA_PERIOD + 2:
        sys.exit("الشموع المجلوبة غير كافية لحساب EMA200.")

    closes = [c["close"] for c in candles]
    ema200 = calc_ema(closes, EMA_PERIOD)
    last_c = candles[-1]
    prev_c = candles[-2]
    last_ema = ema200[-1]

    # وضع الاختبار الفوري: يتحقق من Twelve Data وتيليغرام ويرسل رسالة اختبار فقط
    if SEND_TEST:
        trend_txt = "شراء (BUY) فقط 🟢" if last_c["close"] > last_ema else "بيع (SELL) فقط 🔴"
        test_msg = "\n".join([
            "🧪 <b>[اختبار استراتيجية الذهب V2]</b>",
            "✅ الاتصال بـ Twelve Data وتيليغرام يعمل بنجاح!",
            "➖➖➖➖➖➖➖",
            f"💰 آخر إغلاق للذهب (1H): <b>{last_c['close']:.2f}</b>",
            f"📊 قيمة EMA200 الحالية: <b>{last_ema:.2f}</b>",
            f"🧭 الاتجاه المسموح حالياً: {trend_txt}",
            "➖➖➖➖➖➖➖",
            "ℹ️ هذه رسالة اختبار فقط، ولم يتم فتح أي صفقة.",
        ])
        send_telegram(test_msg)
        print("تم إرسال رسالة الاختبار بنجاح.")
        return

    state = load_state()

    # 1) متابعة الصفقة المفتوحة إن وجدت
    tr = state["open_trade"]
    if tr is not None:
        res = evaluate_open_trade(tr, candles)
        if res is not None:
            ev, r_val, pips_val, ev_ts = res
            if ev in ("TP1_HIT", "TP2_HIT"):
                send_telegram(format_update(tr, ev, 0.0, 0.0, state["results"]))
            else:
                state["results"].append([ev, round(r_val, 3), round(pips_val, 1), ev_ts])
                send_telegram(format_update(tr, ev, r_val, pips_val, state["results"]))
                state["open_trade"] = None

    # 2) فحص إشارة جديدة على آخر شمعة ساعة مغلقة
    if state["open_trade"] is None and last_c["ts"] > state["last_processed_ts"]:
        state["last_processed_ts"] = last_c["ts"]
        gap = last_c["ts"] - prev_c["ts"]
        cooldown_ok = (last_c["ts"] - state["last_alert_ts"]) >= COOLDOWN_SEC

        if gap <= MAX_GAP_SEC and cooldown_ok and prev_c["close"] > 0:
            change = (last_c["close"] - prev_c["close"]) / prev_c["close"] * 100.0
            if abs(change) >= THRESHOLD:
                is_buy = change > 0
                trend_ok = (last_c["close"] > last_ema) if is_buy else (last_c["close"] < last_ema)
                dist = abs(last_c["close"] - prev_c["close"])

                if trend_ok and dist > 0:
                    entry = last_c["close"]
                    risk = dist * 0.5
                    new_tr = {
                        "side": "BUY" if is_buy else "SELL",
                        "opened_ts": last_c["ts"],
                        "checked_ts": last_c["ts"],
                        "entry": entry,
                        "sl": entry - risk if is_buy else entry + risk,
                        "tp1": entry + risk if is_buy else entry - risk,
                        "tp2": entry + risk * 2.0 if is_buy else entry - risk * 2.0,
                        "tp3": entry + risk * 3.0 if is_buy else entry - risk * 3.0,
                        "tp1_hit": False,
                        "tp2_hit": False,
                    }
                    send_telegram(format_entry(new_tr, change, last_ema))
                    state["open_trade"] = new_tr
                    state["last_alert_ts"] = last_c["ts"]

    save_state(state)
    print(f"تم الفحص بنجاح. صفقة مفتوحة: {'نعم' if state['open_trade'] else 'لا'} | إجمالي النتائج: {len(state['results'])}")


if __name__ == "__main__":
    main()
