"""
feature_engineering.py — OREO v3.1
Subagent: Paqueta（feature-engineer）

職責：讀取單場比賽原始數據，計算所有特徵供 signal_engine 使用。
每個計算函數獨立，缺失輸入返回 None 並記錄 warning。
"""

import json
import logging
import math
from pathlib import Path
from datetime import datetime

logger = logging.getLogger(__name__)

# ── 路徑 ──────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "model_params.json"


def _load_params() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


# ── 1. H_label / A_label ─────────────────────────────────────────────────────
def calc_label(
    team_pts: int | None,
    pts_3rd: int | None,
    pts_16th: int | None,
    round_num: int = 1,
    side: str = "H",
) -> str | None:
    """
    根據當輪賽前積分榜計算隊伍標籤。

    R1 特殊情況：所有隊伍積分=0，全部標記 "MARGIN"。

    否則：
      dist_top3 = pts_3rd  - team_pts
      dist_bot3 = team_pts - pts_16th
      dist_top3 <= 6                       → "PROM"
      dist_bot3 <= 6                       → "RELEG"
      dist_top3 > 6 and dist_bot3 > 6      → "MID_SAFE"
      else（邊緣，理論上不應發生）          → "MARGIN"

    Params:
        team_pts : 該隊目前積分
        pts_3rd  : 當前第3名積分
        pts_16th : 當前第16名積分
        round_num: 比賽輪次（1-based）
        side     : "H" or "A"，僅用於 log
    """
    if round_num == 1:
        return "MARGIN"

    if team_pts is None or pts_3rd is None or pts_16th is None:
        logger.warning(
            "calc_label(%s): 缺少積分資料 team_pts=%r pts_3rd=%r pts_16th=%r，返回 None",
            side, team_pts, pts_3rd, pts_16th,
        )
        return None

    dist_top3 = pts_3rd - team_pts
    dist_bot3 = team_pts - pts_16th

    if dist_top3 <= 6:
        return "PROM"
    if dist_bot3 <= 6:
        return "RELEG"
    if dist_top3 > 6 and dist_bot3 > 6:
        return "MID_SAFE"
    return "MARGIN"


# ── 2. GapBucket ─────────────────────────────────────────────────────────────
def calc_gapbucket(h_window_score: float | None, a_window_score: float | None) -> str | None:
    """
    主客隊「窗口積分」差距分類。
    g = HomeWindowScore - AwayWindowScore

    g <= -8 → "E"
    g <= -3 → "D"
    g <=  2 → "C"
    g <=  7 → "B"
    else    → "A"
    """
    if h_window_score is None or a_window_score is None:
        logger.warning(
            "calc_gapbucket: h_window_score=%r, a_window_score=%r，返回 None",
            h_window_score, a_window_score,
        )
        return None

    g = h_window_score - a_window_score

    if g <= -8:
        return "E"
    if g <= -3:
        return "D"
    if g <= 2:
        return "C"
    if g <= 7:
        return "B"
    return "A"


# ── 3. H_form3 / A_form3 ─────────────────────────────────────────────────────
def calc_form3(results: list[str] | None, side: str = "H") -> int | float | None:
    """
    近三場積分：勝=3，平=1，負=0，總和最大9。
    - 不足3場 → 返回 float('nan')
    - results 為 None → 返回 None 並記錄 warning
    - 每季獨立計算，不跨季（調用方負責只傳入當季比賽結果）

    Params:
        results : 近期比賽結果列表，元素 'W'/'D'/'L'，index 0 為最近一場
        side    : "H" or "A"，僅用於 log
    """
    if results is None:
        logger.warning("calc_form3(%s): results 為 None，返回 None", side)
        return None

    recent = results[:3]
    if len(recent) < 3:
        logger.warning(
            "calc_form3(%s): 不足3場（有 %d 場），返回 NaN", side, len(recent)
        )
        return float("nan")

    pts_map = {"W": 3, "D": 1, "L": 0}
    pts = 0
    for r in recent:
        v = pts_map.get(str(r).upper())
        if v is None:
            logger.warning("calc_form3(%s): 無效結果 %r，返回 None", side, r)
            return None
        pts += v
    return pts


# ── 4. TS（TimeSlot）────────────────────────────────────────────────────────
def calc_timeslot(kickoff_dt: "datetime | str | None") -> int | None:
    """
    TS1: 週五晚  TS2: 週六 ≤15:30  TS3: 週六 >15:30  TS4: 週日
    kickoff_dt: datetime 物件或 ISO 字串（'2026-03-07 20:30'）
    """
    if kickoff_dt is None:
        logger.warning("calc_timeslot: kickoff_dt 為 None，返回 None")
        return None

    if isinstance(kickoff_dt, str):
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"):
            try:
                kickoff_dt = datetime.strptime(kickoff_dt, fmt)
                break
            except ValueError:
                continue
        else:
            logger.warning("calc_timeslot: 無法解析時間字串 %r", kickoff_dt)
            return None

    weekday = kickoff_dt.weekday()  # 0=Mon … 4=Fri, 5=Sat, 6=Sun
    hour = kickoff_dt.hour
    minute = kickoff_dt.minute

    if weekday == 4:      # 週五
        return 1
    if weekday == 5:      # 週六
        start_min = hour * 60 + minute
        if start_min <= 15 * 60 + 30:
            return 2
        return 3
    if weekday == 6:      # 週日
        return 4

    logger.warning("calc_timeslot: weekday=%d 不在週五/六/日範圍內", weekday)
    return None


# ── 5. FairH / FairOver ──────────────────────────────────────────────────────
def calc_fair_odds(
    avg_h: float | None,
    avg_d: float | None,
    avg_a: float | None,
    avg_o: float | None,
    avg_u: float | None,
) -> dict:
    """
    去除博彩公司抽水後的公平概率。
    FairH    = (1/AvgH) / (1/AvgH + 1/AvgD + 1/AvgA)
    FairOver = (1/AvgO) / (1/AvgO + 1/AvgU)
    返回 {'FairH': float|None, 'FairOver': float|None}
    """
    result: dict = {"FairH": None, "FairOver": None}

    if avg_h is not None and avg_d is not None and avg_a is not None:
        try:
            inv_h, inv_d, inv_a = 1 / avg_h, 1 / avg_d, 1 / avg_a
            result["FairH"] = round(inv_h / (inv_h + inv_d + inv_a), 4)
        except ZeroDivisionError:
            logger.warning("calc_fair_odds: AvgH/D/A 含零值")
    else:
        logger.warning(
            "calc_fair_odds: FairH 所需賠率缺失 AvgH=%r AvgD=%r AvgA=%r",
            avg_h, avg_d, avg_a,
        )

    if avg_o is not None and avg_u is not None:
        try:
            inv_o, inv_u = 1 / avg_o, 1 / avg_u
            result["FairOver"] = round(inv_o / (inv_o + inv_u), 4)
        except ZeroDivisionError:
            logger.warning("calc_fair_odds: AvgO/U 含零值")
    else:
        logger.warning(
            "calc_fair_odds: FairOver 所需賠率缺失 AvgO=%r AvgU=%r", avg_o, avg_u
        )

    return result


# ── 6. AH_move ───────────────────────────────────────────────────────────────
def calc_ah_move(ah_open: float | None, ah_close: float | None) -> float | None:
    """
    亞盤移動方向：AH_move = AHCh - AHh
    負數 = 收盤比開盤利主（讓球收緊）
    ah_open : 開盤亞盤（AHh）
    ah_close: 收盤亞盤（AHCh）
    """
    if ah_open is None or ah_close is None:
        logger.warning(
            "calc_ah_move: ah_open=%r, ah_close=%r，返回 None", ah_open, ah_close
        )
        return None
    return round(ah_close - ah_open, 4)


# ── 主計算入口 ────────────────────────────────────────────────────────────────
def compute_features(match: dict) -> dict:
    """
    輸入：單場比賽 dict（見 main() 中的 sample_match）
    輸出：包含所有計算特徵的 dict

    必要欄位（缺失時對應特徵返回 None 或 NaN）：
        H_pts, A_pts              隊伍當前積分
        pts_3rd, pts_16th         當輪賽前積分榜第3/16名積分
        RoundNum                  比賽輪次
        H_window_score            主隊「窗口積分」（近N場積分，由調用方算好）
        A_window_score            客隊「窗口積分」
        H_form, A_form            近三場結果列表 ['W','D','L',...]（當季，已過濾）
        KickoffDT                 開球時間（str 或 datetime）
        AvgH, AvgD, AvgA          全場賠率均值
        AvgO, AvgU                大/小球賠率均值
        AHh, AHCh                 開/收盤亞盤主隊讓球
    """
    round_num = match.get("RoundNum", 1)
    feats: dict = {}

    feats["H_label"] = calc_label(
        match.get("H_pts"), match.get("pts_3rd"), match.get("pts_16th"),
        round_num=round_num, side="H",
    )
    feats["A_label"] = calc_label(
        match.get("A_pts"), match.get("pts_3rd"), match.get("pts_16th"),
        round_num=round_num, side="A",
    )

    feats["GapBucket"] = calc_gapbucket(
        match.get("H_window_score"), match.get("A_window_score")
    )

    feats["H_form3"] = calc_form3(match.get("H_form"), side="H")
    feats["A_form3"] = calc_form3(match.get("A_form"), side="A")

    feats["TS"] = calc_timeslot(match.get("KickoffDT"))

    fair = calc_fair_odds(
        match.get("AvgH"), match.get("AvgD"), match.get("AvgA"),
        match.get("AvgO"), match.get("AvgU"),
    )
    feats["FairH"] = fair["FairH"]
    feats["FairOver"] = fair["FairOver"]

    feats["AH_move"] = calc_ah_move(match.get("AHh"), match.get("AHCh"))

    return feats


# ── main()：測試確認輸出格式 ──────────────────────────────────────────────────
def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")

    # ── 測試案例 1：正常比賽（R25）────────────────────────────────────────────
    sample_match = {
        # 積分榜（賽前）
        "RoundNum":   25,
        "H_pts":      48,    # 主隊積分
        "A_pts":      22,    # 客隊積分
        "pts_3rd":    45,    # 第3名積分
        "pts_16th":   20,    # 第16名積分
        # dist_top3(H) = 45-48 = -3 → ≤6 → PROM
        # dist_top3(A) = 45-22 = 23 → >6; dist_bot3(A) = 22-20 = 2 → ≤6 → RELEG
        # 窗口積分（例：近6場積分）
        "H_window_score": 14,
        "A_window_score":  2,
        # g = 14-2 = 12 → >7 → GapBucket=A
        # 近三場（當季）
        "H_form": ["W", "W", "D"],   # 3+3+1=7
        "A_form": ["L", "L", "D"],   # 0+0+1=1
        # 開球時間
        "KickoffDT": "2026-03-07 13:30",   # 週六下午 → TS2
        # 賠率
        "AvgH": 1.65, "AvgD": 3.80, "AvgA": 5.20,
        "AvgO": 1.85, "AvgU": 1.95,
        # 亞盤
        "AHh": -1.25, "AHCh": -1.50,   # AH_move = -0.25（利主）
    }

    # ── 測試案例 2：R1（全部 MARGIN）───────────────────────────────────────────
    r1_match = {
        "RoundNum": 1,
        "H_pts": 0, "A_pts": 0,
        "pts_3rd": 0, "pts_16th": 0,
        "H_window_score": None, "A_window_score": None,
        "H_form": [],   # 賽季首輪，無歷史 → NaN
        "A_form": [],
        "KickoffDT": "2025-08-01 20:30",   # 週五晚 → TS1
        "AvgH": 2.10, "AvgD": 3.40, "AvgA": 3.60,
        "AvgO": 1.90, "AvgU": 1.90,
        "AHh": 0.0, "AHCh": -0.25,
    }

    for i, match in enumerate([sample_match, r1_match], 1):
        print("=" * 55)
        print(f"測試案例 {i}（R{match['RoundNum']}）")
        print("=" * 55)
        feats = compute_features(match)
        for k, v in feats.items():
            print(f"  {k:<12} = {v}")
        print()

    # ── 期望值驗證（案例1）───────────────────────────────────────────────────
    feats1 = compute_features(sample_match)
    feats2 = compute_features(r1_match)

    checks = [
        ("案例1 H_label",   feats1["H_label"],   "PROM"),
        ("案例1 A_label",   feats1["A_label"],   "RELEG"),
        ("案例1 GapBucket", feats1["GapBucket"], "A"),
        ("案例1 H_form3",   feats1["H_form3"],   7),
        ("案例1 A_form3",   feats1["A_form3"],   1),
        ("案例1 TS",        feats1["TS"],         2),
        ("案例1 AH_move",   feats1["AH_move"],   -0.25),
        ("案例2 H_label",   feats2["H_label"],   "MARGIN"),
        ("案例2 A_label",   feats2["A_label"],   "MARGIN"),
        ("案例2 TS",        feats2["TS"],         1),
        ("案例2 H_form3 是NaN", math.isnan(feats2["H_form3"]) if feats2["H_form3"] is not None else False, True),
    ]

    print("期望值驗證：")
    all_pass = True
    for name, got, expected in checks:
        ok = got == expected
        status = "OK" if ok else "FAIL"
        if not ok:
            all_pass = False
        print(f"  [{status}] {name}: got={got!r}  expected={expected!r}")

    print()
    print("全部通過 [PASS]" if all_pass else "部分失敗，請檢查上方 FAIL 項目")
    print("=" * 55)


if __name__ == "__main__":
    main()
