"""
append_2526.py — OREO v3.1.1 utility
讀取 football-data.co.uk 下載的當季 CSV（含歷史賽果 + 當輪空白行），
計算所有衍生列，替換 master_rolling.csv 中的全部 2526 行。

使用方法：
    python src/data/append_2526.py --csv data/user_downloads/R29.csv
    python src/data/append_2526.py --csv data/user_downloads/R30.csv --dry-run
"""

import csv
import argparse
import math
from pathlib import Path
from datetime import datetime, date
from collections import defaultdict

ROOT       = Path(__file__).resolve().parents[2]
MASTER_CSV = ROOT / "data" / "master_rolling.csv"
SEASON     = "2526"

WINDOW_BINS = {
    "W1": (1, 6), "W2": (7, 12), "W3": (13, 17),
    "W4": (18, 23), "W5": (24, 28), "W6": (29, 34),
}

# 2526 newcomers：固定 W0
W0_NEWCOMERS = {
    "Bochum":        6.222222222,
    "Holstein Kiel": 6.222222222,
    "Bielefeld":     6.0,
    "Dresden":       6.0,
}

TEAM_NAME_MAP = {
    "Preußen Münster":        "Preussen Munster",
    "Greuther Fürth":         "Greuther Furth",
    "Fortuna Düsseldorf":     "Fortuna Dusseldorf",
    "Karlsruher SC":          "Karlsruhe",
    "SpVgg Greuther Fürth":   "Greuther Furth",
    "Hannover 96":            "Hannover",
    "Eintracht Braunschweig": "Braunschweig",
    "SV Elversberg":          "Elversberg",
    "DSC Arminia Bielefeld":  "Bielefeld",
    "SC Paderborn 07":        "Paderborn",
    "SG Dynamo Dresden":      "Dresden",
    "1. FC Nürnberg":         "Nurnberg",
    "1. FC Kaiserslautern":   "Kaiserslautern",
    "SV Darmstadt 98":        "Darmstadt",
    "FC Schalke 04":          "Schalke 04",
    "VfL Bochum 1848":        "Bochum",
    "Hertha BSC":             "Hertha",
    "SC Preußen Münster":     "Preussen Munster",
    "1. FC Magdeburg":        "Magdeburg",
    # latin-1 garbled versions (from master_rolling.csv encoding issues)
    "Preu??en M??nster":      "Preussen Munster",
    "Greuther F?rth":         "Greuther Furth",
    "Fortuna D?sseldorf":     "Fortuna Dusseldorf",
}

# 輸出欄位順序（移除 TS）
COLUMNS = [
    "Season", "Round", "Time_Slot", "Date", "Time", "HomeTeam", "AwayTeam",
    "FTHG", "FTAG", "FTG", "FTR", "HTHG", "HTAG", "HTG", "HTR",
    "HS", "AS", "HST", "AST", "HF", "AF", "HC", "AC", "TTC", "HY", "AY", "HR", "AR",
    "PSH", "PSD", "PSA", "PSCH", "PSCD", "PSCA",
    "P_over25", "P_under25", "PC_over25", "PC_under25",
    "AHh", "PAHH", "PAHA", "AHCh", "PCAHH", "PCAHA",
    "MaxH", "MaxD", "MaxA", "AvgH", "AvgD", "AvgA",
    "Max_over25", "Max_under25", "Avg_over25", "Avg_under25",
    "MaxAHH", "MaxAHA", "AvgAHH", "AvgAHA",
    "RoundNum", "IsOver25", "IsHtOver15",
    "FairH", "FairA", "FairOver", "FairOver_P", "AvgO", "AvgU",
    "HomeScore", "AwayScore", "StrengthGap", "GapBucket",
    "cumH", "cumA",
    "H_label", "A_label", "H_pts_before", "A_pts_before",
    "H_form3", "H_form5", "A_form3", "A_form5",
]


# ── 工具函式 ──────────────────────────────────────────────────────────────────

def normalize_team(name: str) -> str:
    name = name.strip()
    return TEAM_NAME_MAP.get(name, name)


def sf(val) -> float | None:
    """safe float：空值/無效值返回 None。"""
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def parse_date(s: str) -> date | None:
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    return None


def get_window(rnum: int) -> str | None:
    for name, (lo, hi) in WINDOW_BINS.items():
        if lo <= rnum <= hi:
            return name
    return None


def calc_time_slot(date_str: str, time_str: str, round_num: int = 0) -> int:
    """
    R1 和 R34 全部 → -1
    Friday   17:30 → 1
    Saturday 12:00 → 2
    Saturday 19:30 → 3
    Sunday   12:30 → 4
    其他           → -1
    """
    if round_num in (1, 34):
        return -1
    d = parse_date(date_str)
    if d is None:
        return -1
    t = time_str.strip()[:5]  # 取 HH:MM
    wd = d.weekday()           # 0=Mon, 4=Fri, 5=Sat, 6=Sun
    if wd == 4 and t == "17:30":
        return 1
    if wd == 5 and t == "12:00":
        return 2
    if wd == 5 and t == "19:30":
        return 3
    if wd == 6 and t == "12:30":
        return 4
    return -1


def infer_rounds(rows: list[dict]) -> dict[str, int]:
    """按日期分組（5天間距判斷新輪次），返回 {Home_vs_Away: round_num}。"""
    sorted_rows = sorted(
        rows, key=lambda r: parse_date(r.get("Date", "")) or date.max
    )
    mapping: dict[str, int] = {}
    current_round = 0
    current_date: date | None = None
    date_round_map: dict[date, int] = {}

    for row in sorted_rows:
        d = parse_date(row.get("Date", ""))
        if d is None:
            continue
        if current_date is None or (d - current_date).days > 5:
            current_round += 1
            current_date = d
        if d not in date_round_map:
            date_round_map[d] = current_round
        home = normalize_team(row.get("HomeTeam", ""))
        away = normalize_team(row.get("AwayTeam", ""))
        if home and away:
            mapping[f"{home}_vs_{away}"] = date_round_map[d]

    return mapping


def calc_fair_1x2(h, d, a) -> tuple[float | None, float | None]:
    """FairH, FairA from 1X2 odds。"""
    h, d, a = sf(h), sf(d), sf(a)
    if not h or not d or not a:
        return None, None
    t = 1 / h + 1 / d + 1 / a
    return round((1 / h) / t, 9), round((1 / a) / t, 9)


def calc_fair_ou(o, u) -> float | None:
    """FairOver from Over/Under odds。"""
    o, u = sf(o), sf(u)
    if not o or not u:
        return None
    t = 1 / o + 1 / u
    return round((1 / o) / t, 9)


def gap_bucket(g: float) -> str:
    if g is None or (isinstance(g, float) and math.isnan(g)):
        return ""
    if g <= -8:
        return "E"
    if g <= -3:
        return "D"
    if g <= 2:
        return "C"
    if g <= 7:
        return "B"
    return "A"


def fmt(v) -> str:
    """格式化為 CSV 字串。"""
    if v is None or v == "":
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        if math.isnan(v):
            return ""
        return str(v)
    return str(v)


# ── 載入 CSV ──────────────────────────────────────────────────────────────────

def load_csv(path: Path, encoding: str = "utf-8") -> list[dict]:
    try:
        with open(path, encoding=encoding, newline="") as f:
            return [r for r in csv.DictReader(f) if r.get("HomeTeam", "").strip()]
    except UnicodeDecodeError:
        with open(path, encoding="latin-1", newline="") as f:
            return [r for r in csv.DictReader(f) if r.get("HomeTeam", "").strip()]


# ── W0 計算 ───────────────────────────────────────────────────────────────────

def compute_w0_from_2425(master_rows: list[dict]) -> dict[str, float]:
    """從 master_rolling.csv 的 2425 賽季計算留隊球隊的 W0（上季 W5+W6 積分之和）。"""
    rows_2425 = [r for r in master_rows if r.get("Season", "") == "2425"]
    team_pts: dict[str, dict[str, int]] = defaultdict(lambda: {"W5": 0, "W6": 0})

    for row in rows_2425:
        ftr = row.get("FTR", "").strip()
        if ftr not in ("H", "D", "A"):
            continue

        # 取輪次
        rnum = None
        try:
            rnum = int(str(row.get("RoundNum", "")).strip())
        except ValueError:
            try:
                rnum = int(str(row.get("Round", "")).strip().replace("R", ""))
            except ValueError:
                continue

        w = get_window(rnum)
        if w not in ("W5", "W6"):
            continue

        home = normalize_team(row.get("HomeTeam", ""))
        away = normalize_team(row.get("AwayTeam", ""))
        h_pts = 3 if ftr == "H" else (1 if ftr == "D" else 0)
        a_pts = 3 if ftr == "A" else (1 if ftr == "D" else 0)
        team_pts[home][w] += h_pts
        team_pts[away][w] += a_pts

    return {team: pts["W5"] + pts["W6"] for team, pts in team_pts.items()}


# ── 主計算 ────────────────────────────────────────────────────────────────────

def build_2526_rows(
    r29_rows: list[dict],
    round_map: dict[str, int],
    w0: dict[str, float],
    all_teams: set[str],
) -> list[dict]:
    """
    計算所有 2526 場次的衍生列，返回 list[dict]（符合 COLUMNS 定義）。
    """
    # ── 1. 計算每隊各窗口積分 ─────────────────────────────────────────────
    pts_by_team_window: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for row in r29_rows:
        home = normalize_team(row.get("HomeTeam", ""))
        away = normalize_team(row.get("AwayTeam", ""))
        ftr  = row.get("FTR", "").strip()
        if ftr not in ("H", "D", "A"):
            continue
        key  = f"{home}_vs_{away}"
        rnum = round_map.get(key)
        if rnum is None:
            continue
        w = get_window(rnum)
        if w is None:
            continue
        h_pts = 3 if ftr == "H" else (1 if ftr == "D" else 0)
        a_pts = 3 if ftr == "A" else (1 if ftr == "D" else 0)
        pts_by_team_window[home][w] += h_pts
        pts_by_team_window[away][w] += a_pts

    # ── 2. 計算每隊各窗口起始分（HomeScore/AwayScore 用）────────────────
    # score_W1 = W0
    # score_W2 = W0 + pts_W1
    # score_W3 = W0 + pts_W1 + pts_W2
    # score_W4 = H1_cumul = W0 + pts_W1 + pts_W2 + pts_W3
    # score_W5 = score_W4 + pts_W4
    # score_W6 = score_W5 + pts_W5
    team_scores: dict[str, dict[str, float | None]] = {}

    for team in all_teams:
        w0_val = w0.get(team)
        if w0_val is None:
            team_scores[team] = {w: None for w in ["W1", "W2", "W3", "W4", "W5", "W6"]}
            continue
        p = pts_by_team_window[team]
        w1_end   = w0_val + p.get("W1", 0)
        w2_end   = w1_end + p.get("W2", 0)
        w3_end   = w2_end + p.get("W3", 0)
        h1_cumul = w3_end  # = W0 + W1 + W2 + W3
        w4_end   = h1_cumul + p.get("W4", 0)
        w5_end   = w4_end + p.get("W5", 0)
        team_scores[team] = {
            "W1": w0_val,    # 窗口開始時的評分
            "W2": w1_end,
            "W3": w2_end,
            "W4": h1_cumul,  # 冬歇錨點
            "W5": w4_end,
            "W6": w5_end,
        }

    # ── 3. 按輪次分組 ─────────────────────────────────────────────────────
    rounds: dict[int, list[dict]] = defaultdict(list)
    for row in r29_rows:
        home = normalize_team(row.get("HomeTeam", ""))
        away = normalize_team(row.get("AwayTeam", ""))
        key  = f"{home}_vs_{away}"
        rnum = round_map.get(key)
        if rnum is not None:
            rounds[rnum].append(row)

    # ── 4. 逐輪計算 ───────────────────────────────────────────────────────
    # 滾動狀態：賽前積分、近況記錄
    team_season_pts: dict[str, int] = {t: 0 for t in all_teams}
    team_results:    dict[str, list] = {t: [] for t in all_teams}

    output_rows: list[dict] = []

    for rnum in sorted(rounds.keys()):
        round_rows = rounds[rnum]
        w = get_window(rnum)

        # 本輪賽前快照（用於 label、form、pts_before）
        pts_snap     = dict(team_season_pts)
        results_snap = {t: list(v) for t, v in team_results.items()}

        # 計算本輪積分榜（賽前）
        sorted_pts  = sorted(pts_snap.values(), reverse=True)
        pts_3rd     = sorted_pts[2]  if len(sorted_pts) >= 3  else None
        pts_16th    = sorted_pts[15] if len(sorted_pts) >= 16 else None

        def get_label(team: str) -> str:
            if rnum == 1:
                return "MARGIN"
            if pts_3rd is None or pts_16th is None:
                return "MARGIN"
            tp = pts_snap.get(team, 0)
            dist_top3 = pts_3rd  - tp
            dist_bot3 = tp - pts_16th
            if dist_top3 <= 6:
                return "PROM"
            if dist_bot3 <= 6:
                return "RELEG"
            if dist_top3 > 6 and dist_bot3 > 6:
                return "MID_SAFE"
            return "MARGIN"

        def get_form(team: str, n: int) -> int | None:
            res = results_snap.get(team, [])
            if len(res) < n:
                return None
            pts_map = {"W": 3, "D": 1, "L": 0}
            return sum(pts_map[r] for r in res[-n:])

        for row in round_rows:
            home = normalize_team(row.get("HomeTeam", ""))
            away = normalize_team(row.get("AwayTeam", ""))
            ftr  = row.get("FTR", "").strip()

            # ── 基本計算列 ────────────────────────────────────────────────
            fthg = sf(row.get("FTHG", ""))
            ftag = sf(row.get("FTAG", ""))
            hthg = sf(row.get("HTHG", ""))
            htag = sf(row.get("HTAG", ""))
            hc   = sf(row.get("HC", ""))
            ac   = sf(row.get("AC", ""))

            ftg = int(fthg + ftag) if fthg is not None and ftag is not None else None
            htg = int(hthg + htag) if hthg is not None and htag is not None else None
            ttc = int(hc + ac)     if hc   is not None and ac   is not None else None

            ts       = calc_time_slot(row.get("Date", ""), row.get("Time", ""), rnum)
            is_over  = (ftg >= 3)  if ftg is not None else None
            is_ht_ov = (htg >= 2)  if htg is not None else None

            cum_h = (3 if ftr == "H" else (1 if ftr == "D" else 0)) if ftr in ("H", "D", "A") else None
            cum_a = (3 if ftr == "A" else (1 if ftr == "D" else 0)) if ftr in ("H", "D", "A") else None

            # ── 賠率（Pinnacle → Pinnacle收盤 → BbAv fallback）──────────
            def first(*keys):
                for k in keys:
                    v = sf(row.get(k, ""))
                    if v is not None:
                        return v
                return None

            psh  = sf(row.get("PSH",  ""))
            psd  = sf(row.get("PSD",  ""))
            psa  = sf(row.get("PSA",  ""))
            psch = sf(row.get("PSCH", ""))
            pscd = sf(row.get("PSCD", ""))
            psca = sf(row.get("PSCA", ""))

            avgh = first("PSH",   "PSCH",   "AvgH")
            avgd = first("PSD",   "PSCD",   "AvgD")
            avga = first("PSA",   "PSCA",   "AvgA")

            p_over25   = sf(row.get("P>2.5",  ""))
            p_under25  = sf(row.get("P<2.5",  ""))
            pc_over25  = sf(row.get("PC>2.5", ""))
            pc_under25 = sf(row.get("PC<2.5", ""))
            avg_over25  = first("P>2.5",  "PC>2.5", "Avg>2.5")
            avg_under25 = first("P<2.5",  "PC<2.5", "Avg<2.5")
            max_over25  = sf(row.get("Max>2.5", ""))
            max_under25 = sf(row.get("Max<2.5", ""))

            # ── Fair odds ────────────────────────────────────────────────
            # FairH/FairA：有 Pinnacle 用 Pinnacle，沒有用 Avg
            h_src = psh  if psh  is not None else avgh
            d_src = psd  if psd  is not None else avgd
            a_src = psa  if psa  is not None else avga
            fair_h, fair_a   = calc_fair_1x2(h_src, d_src, a_src)
            fair_over        = calc_fair_ou(avg_over25, avg_under25)
            fair_over_p      = calc_fair_ou(p_over25, p_under25)

            # ── HomeScore / AwayScore / GapBucket ────────────────────────
            h_score = team_scores.get(home, {}).get(w) if w else None
            a_score = team_scores.get(away, {}).get(w) if w else None
            s_gap   = (h_score - a_score) if h_score is not None and a_score is not None else None
            gb      = gap_bucket(s_gap) if s_gap is not None else ""

            # ── Labels & form（用快照）───────────────────────────────────
            h_pts_before = pts_snap.get(home, 0)
            a_pts_before = pts_snap.get(away, 0)
            h_label      = get_label(home)
            a_label      = get_label(away)
            h_form3      = get_form(home, 3)
            h_form5      = get_form(home, 5)
            a_form3      = get_form(away, 3)
            a_form5      = get_form(away, 5)

            out = {
                "Season":       SEASON,
                "Round":        f"R{rnum}",
                "Time_Slot":    ts,
                "Date":         row.get("Date", ""),
                "Time":         row.get("Time", ""),
                "HomeTeam":     home,
                "AwayTeam":     away,
                "FTHG":         fmt(int(fthg)) if fthg is not None else "",
                "FTAG":         fmt(int(ftag)) if ftag is not None else "",
                "FTG":          fmt(ftg),
                "FTR":          ftr,
                "HTHG":         fmt(int(hthg)) if hthg is not None else "",
                "HTAG":         fmt(int(htag)) if htag is not None else "",
                "HTG":          fmt(htg),
                "HTR":          row.get("HTR", ""),
                "HS":           row.get("HS",  ""),
                "AS":           row.get("AS",  ""),
                "HST":          row.get("HST", ""),
                "AST":          row.get("AST", ""),
                "HF":           row.get("HF",  ""),
                "AF":           row.get("AF",  ""),
                "HC":           row.get("HC",  ""),
                "AC":           row.get("AC",  ""),
                "TTC":          fmt(ttc),
                "HY":           row.get("HY",  ""),
                "AY":           row.get("AY",  ""),
                "HR":           row.get("HR",  ""),
                "AR":           row.get("AR",  ""),
                "PSH":          fmt(psh),
                "PSD":          fmt(psd),
                "PSA":          fmt(psa),
                "PSCH":         fmt(psch),
                "PSCD":         fmt(pscd),
                "PSCA":         fmt(psca),
                "P_over25":     fmt(p_over25),
                "P_under25":    fmt(p_under25),
                "PC_over25":    fmt(pc_over25),
                "PC_under25":   fmt(pc_under25),
                "AHh":          row.get("AHh",   ""),
                "PAHH":         row.get("PAHH",  ""),
                "PAHA":         row.get("PAHA",  ""),
                "AHCh":         row.get("AHCh",  ""),
                "PCAHH":        row.get("PCAHH", ""),
                "PCAHA":        row.get("PCAHA", ""),
                "MaxH":         row.get("MaxH",  ""),
                "MaxD":         row.get("MaxD",  ""),
                "MaxA":         row.get("MaxA",  ""),
                "AvgH":         fmt(avgh),
                "AvgD":         fmt(avgd),
                "AvgA":         fmt(avga),
                "Max_over25":   fmt(max_over25),
                "Max_under25":  fmt(max_under25),
                "Avg_over25":   fmt(avg_over25),
                "Avg_under25":  fmt(avg_under25),
                "MaxAHH":       row.get("MaxAHH", ""),
                "MaxAHA":       row.get("MaxAHA", ""),
                "AvgAHH":       row.get("AvgAHH", ""),
                "AvgAHA":       row.get("AvgAHA", ""),
                "RoundNum":     rnum,
                "IsOver25":     "TRUE" if is_over else ("FALSE" if is_over is not None else ""),
                "IsHtOver15":   "TRUE" if is_ht_ov else ("FALSE" if is_ht_ov is not None else ""),
                "FairH":        fmt(fair_h),
                "FairA":        fmt(fair_a),
                "FairOver":     fmt(fair_over),
                "FairOver_P":   fmt(fair_over_p),
                "AvgO":         fmt(avg_over25),
                "AvgU":         fmt(avg_under25),
                "HomeScore":    fmt(h_score),
                "AwayScore":    fmt(a_score),
                "StrengthGap":  fmt(s_gap),
                "GapBucket":    gb,
                "cumH":         fmt(cum_h),
                "cumA":         fmt(cum_a),
                "H_label":      h_label,
                "A_label":      a_label,
                "H_pts_before": h_pts_before,
                "A_pts_before": a_pts_before,
                "H_form3":      fmt(h_form3),
                "H_form5":      fmt(h_form5),
                "A_form3":      fmt(a_form3),
                "A_form5":      fmt(a_form5),
            }
            output_rows.append(out)

        # ── 本輪完成後更新滾動狀態 ────────────────────────────────────────
        for row in round_rows:
            home = normalize_team(row.get("HomeTeam", ""))
            away = normalize_team(row.get("AwayTeam", ""))
            ftr  = row.get("FTR", "").strip()
            if ftr not in ("H", "D", "A"):
                continue
            h_pts = 3 if ftr == "H" else (1 if ftr == "D" else 0)
            a_pts = 3 if ftr == "A" else (1 if ftr == "D" else 0)
            team_season_pts[home] += h_pts
            team_season_pts[away] += a_pts
            team_results[home].append("W" if ftr == "H" else ("D" if ftr == "D" else "L"))
            team_results[away].append("W" if ftr == "A" else ("D" if ftr == "D" else "L"))

    return output_rows


# ── 主程式 ────────────────────────────────────────────────────────────────────

def main(csv_path: Path, dry_run: bool = False) -> None:
    print("=" * 60)
    print("append_2526.py — OREO v3.1.1")
    print("=" * 60)

    # 載入 master_rolling
    print(f"\n[1] 載入 {MASTER_CSV.name} ...")
    master_rows = load_csv(MASTER_CSV, encoding="latin-1")
    non_2526    = [r for r in master_rows if r.get("Season", "") != SEASON]
    print(f"    非 2526 行：{len(non_2526)}")
    print(f"    舊 2526 行：{len(master_rows) - len(non_2526)}（將全部替換）")

    # 載入輸入 CSV
    print(f"\n[2] 載入 {csv_path.name} ...")
    r29_rows = load_csv(csv_path, encoding="utf-8")
    print(f"    {csv_path.name} 行數：{len(r29_rows)}")

    # 推算輪次
    print(f"\n[3] 推算輪次 ...")
    round_map    = infer_rounds(r29_rows)
    rounds_found = sorted(set(round_map.values()))
    print(f"    找到 {len(rounds_found)} 輪：R{rounds_found[0]} → R{rounds_found[-1]}")

    # 取得所有 2526 球隊
    all_teams: set[str] = set()
    for row in r29_rows:
        all_teams.add(normalize_team(row.get("HomeTeam", "")))
        all_teams.add(normalize_team(row.get("AwayTeam", "")))
    all_teams.discard("")
    print(f"    球隊數：{len(all_teams)}")

    # 計算 W0
    print(f"\n[4] 計算 W0 ...")
    w0_from_2425 = compute_w0_from_2425(master_rows)
    w0: dict[str, float] = {}
    for team in all_teams:
        if team in W0_NEWCOMERS:
            w0[team] = W0_NEWCOMERS[team]
            src = "newcomer(固定)"
        elif team in w0_from_2425:
            w0[team] = w0_from_2425[team]
            src = f"2425 W5+W6"
        else:
            print(f"    WARNING: {team} no W0 data, using 0")
            w0[team] = 0.0
            src = "缺失(0)"
        print(f"    {team:<25} W0 = {w0[team]:.3f}  ({src})")

    # 建立 2526 行
    print(f"\n[5] 計算所有衍生列 ...")
    new_2526 = build_2526_rows(r29_rows, round_map, w0, all_teams)
    print(f"    生成 {len(new_2526)} 行")

    # 抽查
    print(f"\n[6] 抽查前 5 行：")
    for r in new_2526[:5]:
        print(f"    {r['Round']} {r['HomeTeam']:<20} vs {r['AwayTeam']:<20} "
              f"FTG={r['FTG']} TS={r['Time_Slot']} GB={r['GapBucket']} "
              f"H_label={r['H_label']} form3H={r['H_form3']}")

    if dry_run:
        print(f"\n[DRY RUN] 不寫入檔案。完成。")
        return

    # 寫入
    all_output = non_2526 + new_2526
    print(f"\n[7] 寫入 {MASTER_CSV.name}（共 {len(all_output)} 行）...")
    with open(MASTER_CSV, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in all_output:
            writer.writerow({col: row.get(col, "") for col in COLUMNS})

    print(f"    完成！")
    print(f"    總行數：{len(all_output)}")
    print(f"    2526 行：{len(new_2526)}")
    print("=" * 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="append_2526 — 更新 master_rolling.csv 的 2526 數據")
    parser.add_argument("--csv",     required=True, help="輸入 CSV 路徑（如 data/user_downloads/R29.csv）")
    parser.add_argument("--dry-run", action="store_true", help="試算，不寫入檔案")
    args = parser.parse_args()
    main(csv_path=Path(args.csv), dry_run=args.dry_run)
