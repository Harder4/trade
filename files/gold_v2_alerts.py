#!/usr/bin/env python3
"""
استراتيجية الذهب المطوّرة (V2): MOMENTUM 1H + EMA200 + TP3
- ترسل شارت شموع يابانية بتصميم TradingView الداكن مع الدخول و SL و TP1/TP2/TP3 و EMA200
- تعمل بشكل مستقل تماماً عن market_alerts.py
"""
import calendar
import io
import json
import os
import sys
import time
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import requests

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


def fetch_1h_candles():
    url = "https://api.twelvedata.com/time_series"
    params = {
        "symbol": SYMBOL,
        "interval": "1h",
        "outputsize": 250,
        "timezone": "UTC",
        "apikey": TD_KEY,
    }
    r = requests.get(url, params=params, timeout=30)
    data = r.json()
    if not isinstance(data, dict) or "values" not in data:
        raise RuntimeError(f"Twelve Data error: {data.get('message', data)}")

    candles = []
    for v in data["values"]:
        ts = calendar.timegm(time.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S"))
        candles.append({
            "ts": ts,
            "dt": v["datetime"][5:16],  # MM-DD HH:MM
            "open": float(v["open"]),
            "high": float(v["high"]),
            "low": float(v["low"]),
            "close": float(v["close"]),
        })
    candles.sort(key=lambda x: x["ts"])
    now_ts = time.time()
    return [c for c in candles if (now_ts - c["ts"]) >= 3600]


def calc_ema(values, period):
    alpha = 2.0 / (period + 1)
    ema = [values[0]]
    for val in values[1:]:
        ema.append(alpha * val + (1 - alpha) * ema[-1])
    return ema


def to_pips(price_diff):
    return price_diff / PIP_SIZE


def generate_tv_chart(candles, ema200, tr, is_test=False):
    """يرسم شارت شموع يابانية بأسلوب TradingView الداكن مع الدخول و SL و TP1/TP2/TP3."""
    window = 45
    c_slice = candles[-window:]
    e_slice = ema200[-window:]
    n = len(c_slice)

    bg_color = "#131722"
    grid_color = "#2a2e39"
    text_color = "#d1d4dc"
    bull_color = "#26a69a"
    bear_color = "#ef5350"
    ema_color = "#f5b041"

    fig, ax = plt.subplots(figsize=(11, 6), dpi=140)
    fig.patch.set_facecolor(bg_color)
    ax.set_facecolor(bg_color)

    # رسم الشموع
    for idx, c in enumerate(c_slice):
        color = bull_color if c["close"] >= c["open"] else bear_color
        ax.plot([idx, idx], [c["low"], c["high"]], color=color, linewidth=1.1, zorder=2)
        body_bottom = min(c["open"], c["close"])
        body_height = max(abs(c["close"] - c["open"]), 0.05)
        ax.add_patch(Rectangle((idx - 0.32, body_bottom), 0.64, body_height, facecolor=color, edgecolor=color, zorder=3))

    # رسم خط EMA 200
    ax.plot(range(n), e_slice, color=ema_color, linewidth=1.8, label="EMA 200", zorder=4)

    # مساحة مستقبلية على اليمين لإظهار مناطق الصفقة (مثل أداة TradingView)
    entry_x = n - 1
    end_x = n + 9

    entry = tr["entry"]
    sl = tr["sl"]
    tp1, tp2, tp3 = tr["tp1"], tr["tp2"], tr["tp3"]

    # تظليل منطقة وقف الخسارة (أحمر) ومنطقة الأهداف (أخضر)
    ax.add_patch(Rectangle((entry_x, min(entry, sl)), end_x - entry_x, abs(entry - sl),
                           facecolor=bear_color, alpha=0.18, zorder=1))
    ax.add_patch(Rectangle((entry_x, min(entry, tp3)), end_x - entry_x, abs(tp3 - entry),
                           facecolor=bull_color, alpha=0.16, zorder=1))

    # خطوط المستويات والتسميات
    levels = [
        (tp3, f"TP3  {tp3:.2f}", "#00e676", "--", 1.5),
        (tp2, f"TP2  {tp2:.2f}", "#26a69a", ":", 1.3),
        (tp1, f"TP1  {tp1:.2f}", "#26a69a", ":", 1.3),
        (entry, f"ENTRY {entry:.2f}", "#2962ff", "-", 1.8),
        (sl, f"SL   {sl:.2f}", "#ff5252", "--", 1.6),
    ]
    for price, label, col, ls, lw in levels:
        ax.plot([entry_x - 2, end_x], [price, price], color=col, linestyle=ls, linewidth=lw, zorder=5)
        ax.text(end_x + 0.3, price, label, color="white", fontsize=8.5, fontweight="bold",
                va="center", ha="left",
                bbox=dict(boxstyle="round,pad=0.25", facecolor=col, edgecolor="none", alpha=0.9), zorder=6)

    # ضبط المحاور
    all_prices = [c["high"] for c in c_slice] + [c["low"] for c in c_slice] + [sl, tp3]
    y_min, y_max = min(all_prices), max(all_prices)
    pad = (y_max - y_min) * 0.08
    ax.set_ylim(y_min - pad, y_max + pad)
    ax.set_xlim(-1, end_x + 6.5)

    # محاور الوقت والسعر
    tick_idx = list(range(0, n, 8))
    ax.set_xticks(tick_idx)
    ax.set_xticklabels([c_slice[i]["dt"] for i in tick_idx], color=text_color, fontsize=8)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", colors=text_color, labelsize=8.5)
    ax.grid(True, color=grid_color, linestyle="-", linewidth=0.5, alpha=0.7)

    for spine in ax.spines.values():
        spine.set_color(grid_color)

    tag = " [TEST PREVIEW]" if is_test else ""
    side_str = "LONG (BUY)" if tr["side"] == "BUY" else "SHORT (SELL)"
    ax.set_title(f"XAU/USD • 1H • GOLD V2 STRATEGY ({side_str}){tag}",
                 color="white", fontsize=12, fontweight="bold", loc="left", pad=12)
    ax.legend(loc="upper left", facecolor=bg_color, edgecolor=grid_color, labelcolor="white", fontsize=9)

    buf = io.BytesIO()
    plt.tight_layout()
    plt.savefig(buf, format="png", facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf


def send_telegram_text(text):
    if DRY_RUN or not TG_TOKEN or not TG_CHAT:
        print("---- [DRY_RUN TEXT] ----\n" + text)
        return
    requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
        data={"chat_id": TG_CHAT, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"},
        timeout=30,
    ).raise_for_status()


def send_telegram_photo(img_buf, caption):
    if DRY_RUN or not TG_TOKEN or not TG_CHAT:
        print("---- [DRY_RUN PHOTO] ----\n" + caption)
        return
    requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto",
        data={"chat_id": TG_CHAT, "caption": caption, "parse_mode": "HTML"},
        files={"photo": ("gold_v2_chart.png", img_buf, "image/png")},
        timeout=30,
    ).raise_for_status()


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


def format_entry(tr, change, ema200_val, is_test=False):
    is_buy = tr["side"] == "BUY"
    signal = "🟢 شراء (BUY) 🔼" if is_buy else "🔴 بيع (SELL) 🔽"
    risk_pips = to_pips(abs(tr["entry"] - tr["sl"]))
    header = "🧪 <b>[اختبار الهوية البصرية — الذهب V2]</b>" if is_test else "🥇 <b>[استراتيجية الذهب V2 — Momentum + EMA200]</b>"
    return "\n".join([
        header,
        f"نوع الإشارة: {signal} ({change:+.2f}%)",
        f"📊 الاتجاه: السعر {'فوق' if is_buy else 'تحت'} EMA200 ({ema200_val:.2f})",
        "➖➖➖➖➖➖➖",
        f"📍 الدخول: <b>{tr['entry']:.2f}</b>",
        f"🎯 TP1 (نقل للـ BE): {tr['tp1']:.2f} (+{risk_pips:.1f} pips)",
        f"🎯 TP2 (نقل لـ TP1): {tr['tp2']:.2f} (+{risk_pips*2:.1f} pips)",
        f"🎯 TP3 (الهدف النهائي): {tr['tp3']:.2f} (+{risk_pips*3:.1f} pips)",
        f"🛑 وقف الخسارة: {tr['sl']:.2f} (-{risk_pips:.1f} pips)",
        "➖➖➖➖➖➖➖",
        "ℹ️ رسالة اختبار فقط (لم تُفتح صفقة)" if is_test else "⚙️ صفقة واحدة فقط | إغلاق تلقائي بعد 24 ساعة",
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

    # وضع الاختبار الفوري: يرسل شارت تجريبي بآخر سعر حقيقي
    if SEND_TEST:
        is_buy = last_c["close"] > last_ema
        entry = last_c["close"]
        risk = round(entry * 0.003, 2)  # مسافة تجريبية للمعاينة فقط
        demo_tr = {
            "side": "BUY" if is_buy else "SELL",
            "entry": entry,
            "sl": entry - risk if is_buy else entry + risk,
            "tp1": entry + risk if is_buy else entry - risk,
            "tp2": entry + risk * 2.0 if is_buy else entry - risk * 2.0,
            "tp3": entry + risk * 3.0 if is_buy else entry - risk * 3.0,
        }
        img = generate_tv_chart(candles, ema200, demo_tr, is_test=True)
        caption = format_entry(demo_tr, 0.60 if is_buy else -0.60, last_ema, is_test=True)
        send_telegram_photo(img, caption)
        print("تم إرسال الشارت التجريبي بنجاح.")
        return

    state = load_state()

    tr = state["open_trade"]
    if tr is not None:
        res = evaluate_open_trade(tr, candles)
        if res is not None:
            ev, r_val, pips_val, ev_ts = res
            if ev in ("TP1_HIT", "TP2_HIT"):
                send_telegram_text(format_update(tr, ev, 0.0, 0.0, state["results"]))
            else:
                state["results"].append([ev, round(r_val, 3), round(pips_val, 1), ev_ts])
                send_telegram_text(format_update(tr, ev, r_val, pips_val, state["results"]))
                state["open_trade"] = None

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
                    img = generate_tv_chart(candles, ema200, new_tr, is_test=False)
                    caption = format_entry(new_tr, change, last_ema, is_test=False)
                    send_telegram_photo(img, caption)
                    state["open_trade"] = new_tr
                    state["last_alert_ts"] = last_c["ts"]

    save_state(state)
    print(f"تم الفحص بنجاح. صفقة مفتوحة: {'نعم' if state['open_trade'] else 'لا'} | النتائج: {len(state['results'])}")


if __name__ == "__main__":
    main()
