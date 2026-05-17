"""
csv_processor.py — OREO v3.1.1
Subagent: csv_processor（replaces 大奎 scraper.py + 阿洛 validator.py）

職責：
  讀取用戶上傳的 football-data.co.uk D2.csv，計算積分/form/窗口分，
  輸出 data/raw/R{N}_fixtures.json（schema 與 scraper.py 完全一致）

用戶操作：
  1. 從 https://www.football-data.co.uk/germanym.php 下載當季 D2.csv
  2. 在 CSV 末尾手動加入當輪賽程行（FTHG/FTAG/FTR 留空，填入 Date/Time/HomeTeam/AwayTeam）
  3. 可選：在賽程行加入 AHh/AHCh 欄位（AH-01 信號用）

CLI 用法：
  python src/data/csv_processor.py --csv data/D2.csv --output data/raw/R29_fixtures.json
  python src/data/csv_processor.py  # 執行嵌入測試
"""

import csv
import json
import argparse
import logging
from pathlib import Path
from datetime import datetime, date

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

ROOT = Path(__file__).resolve().parents[2]

WINDOW_BINS = {
    "W1": (1, 6), "W2": (7, 12), "W3": (13, 17),
    "W4": (18, 23), "W5": (24, 28), "W6": (29, 34),
}

TEAM_NAME_MAP: dict[str, str] = {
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
}


def _normalize_team(name: str) -> str:
    """標準化球隊名稱：外部數據源 → 系統標準名。"""
    name = name.strip()
    return TEAM_NAME_MAP.get(name, name)


def _safe_float(val) -> float | None:
    """CSV 欄位轉 float，空字串/None/無效值返回 None。"""
    if val is None:
        return None
    if not str(val).strip():
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _parse_kickoff_dt(date_str: str, time_str: str) -> str | None:
    """
    組合 Date + Time 為 ISO 格式字串 'YYYY-MM-DD HH:MM'。
    Date 格式：DD/MM/YYYY 或 DD/MM/YY。
    Time 格式：HH:MM:SS 或 HH:MM。
    任一為空返回 None。
    """
    if not date_str.strip() or not time_str.strip():
        return None
    d = None
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            d = datetime.strptime(date_str.strip(), fmt)
            break
        except ValueError:
            continue
    if d is None:
        return None
    # 只取 HH:MM
    t_part = time_str.strip()[:5]
    return f"{d.strftime('%Y-%m-%d')} {t_part}"


def _current_window(round_num: int) -> str:
    """返回輪次所在窗口名稱（W1-W6），超出範圍返回 'W?'。"""
    for name, (lo, hi) in WINDOW_BINS.items():
        if lo <= round_num <= hi:
            return name
    return "W?"


def _window_start(round_num: int) -> int:
    """
    返回計算 window_score 的起始輪次。
    W4/W5/W6 使用 H1_cumul 錨點：從 R18 累積，不重置。
    W1/W2/W3 各自從窗口起始輪重置。
    """
    if round_num >= 18:
        return 18  # H1_cumul：W4/W5/W6 全部從冬歇後 R18 起算
    for lo, hi in WINDOW_BINS.values():
        if lo <= round_num <= hi:
            return lo
    return round_num


def load_csv(path: Path) -> list[dict]:
    """
    讀取 football-data.co.uk CSV，返回 list[dict]（每行一個 dict）。
    過濾掉 HomeTeam 為空的行。
    編碼：優先 UTF-8，失敗降級 latin-1（舊賽季相容）。
    """
    path = Path(path)
    for encoding in ("utf-8", "latin-1"):
        try:
            with open(path, encoding=encoding, newline="") as f:
                reader = csv.DictReader(f)
                rows = [r for r in reader if r.get("HomeTeam", "").strip()]
            logger.info("load_csv: 讀取 %d 行（encoding=%s）", len(rows), encoding)
            return rows
        except UnicodeDecodeError:
            continue
    raise ValueError(f"無法解碼 CSV 文件：{path}")


def _parse_date(date_str: str) -> date | None:
    """解析 DD/MM/YYYY 或 DD/MM/YY 格式日期。"""
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(date_str.strip(), fmt).date()
        except ValueError:
            continue
    return None


def infer_rounds(rows: list[dict]) -> dict[str, int]:
    """
    按比賽日期分組，用 5 天間距判斷新一輪。
    包含未來場次行（FTR 為空），確保所有行都有輪次。
    返回 {"HomeTeam_vs_AwayTeam": round_num}。
    """
    def sort_key(row):
        d = _parse_date(row.get("Date", ""))
        return d if d is not None else date.max

    sorted_rows = sorted(rows, key=sort_key)

    mapping: dict[str, int] = {}
    current_round = 0
    current_date: date | None = None
    date_round_map: dict[date, int] = {}

    for row in sorted_rows:
        d = _parse_date(row.get("Date", ""))
        if d is None:
            continue
        if current_date is None or (d - current_date).days > 5:
            current_round += 1
            current_date = d
        if d not in date_round_map:
            date_round_map[d] = current_round
        home = _normalize_team(row.get("HomeTeam", ""))
        away = _normalize_team(row.get("AwayTeam", ""))
        if home and away:
            key = f"{home}_vs_{away}"
            mapping[key] = date_round_map[d]

    return mapping


def find_upcoming_round(rows: list[dict], round_map: dict[str, int]) -> int:
    """
    找出第一個 FTHG 為空的場次所在輪次（即用戶手動加入的賽程輪次）。
    若無空白行（全部已有結果），拋出 ValueError。
    """
    upcoming_rounds = set()
    for row in rows:
        fthg = row.get("FTHG", "").strip()
        if not fthg:
            home = _normalize_team(row.get("HomeTeam", ""))
            away = _normalize_team(row.get("AwayTeam", ""))
            key = f"{home}_vs_{away}"
            rnum = round_map.get(key)
            if rnum is not None:
                upcoming_rounds.add(rnum)

    if not upcoming_rounds:
        raise ValueError(
            "CSV 中找不到未來場次行（所有行都有 FTHG 結果）。"
            "請在 CSV 末尾加入當輪賽程行（FTHG/FTAG/FTR 留空）。"
        )
    return min(upcoming_rounds)


def compute_team_stats(
    rows: list[dict],
    round_map: dict[str, int],
    up_to_round: int,
) -> dict[str, dict]:
    """
    計算所有球隊截至 up_to_round（不含）的統計數據。
    返回 {team_name: {season_pts, window_score, form3, form5, recent_results}}。

    window_score: 從當前窗口起始輪次算起（與 scraper.py 一致）。
    form3/form5: 不足場次返回 None。
    """
    win_start = _window_start(up_to_round)
    pts_map = {"W": 3, "D": 1, "L": 0}

    # 收集每隊的 (round_num, result) 記錄
    team_results: dict[str, list[tuple[int, str]]] = {}

    for row in rows:
        home = _normalize_team(row.get("HomeTeam", ""))
        away = _normalize_team(row.get("AwayTeam", ""))
        ftr  = row.get("FTR", "").strip()
        if not home or not away or ftr not in ("H", "D", "A"):
            continue  # 跳過未來場次（FTR 為空）和無效行

        key  = f"{home}_vs_{away}"
        rnum = round_map.get(key)
        if rnum is None or rnum >= up_to_round:
            continue  # 只算 up_to_round 之前完成的比賽

        h_res = "W" if ftr == "H" else ("D" if ftr == "D" else "L")
        a_res = "W" if ftr == "A" else ("D" if ftr == "D" else "L")
        team_results.setdefault(home, []).append((rnum, h_res))
        team_results.setdefault(away, []).append((rnum, a_res))

    stats: dict[str, dict] = {}
    for team, records in team_results.items():
        records_sorted = sorted(records, key=lambda x: x[0])
        all_results = [r for _, r in records_sorted]

        season_pts    = sum(pts_map[r] for r in all_results)
        window_results = [r for rn, r in records_sorted if rn >= win_start]
        window_score  = sum(pts_map[r] for r in window_results)

        recent_rev = list(reversed(all_results))
        form3 = sum(pts_map[r] for r in recent_rev[:3]) if len(recent_rev) >= 3 else None
        form5 = sum(pts_map[r] for r in recent_rev[:5]) if len(recent_rev) >= 5 else None

        stats[team] = {
            "season_pts":     season_pts,
            "window_score":   window_score,
            "form3":          form3,
            "form5":          form5,
            "recent_results": recent_rev[:10],
        }

    return stats


def compute_standings(team_stats: dict) -> tuple[int | None, int | None]:
    """
    從 team_stats 計算 pts_3rd 和 pts_16th（用於 H_label/A_label 計算）。
    若球隊數不足返回 None。
    """
    sorted_teams = sorted(
        team_stats.items(), key=lambda x: x[1]["season_pts"], reverse=True
    )
    pts_3rd  = sorted_teams[2][1]["season_pts"]  if len(sorted_teams) >= 3  else None
    pts_16th = sorted_teams[15][1]["season_pts"] if len(sorted_teams) >= 16 else None
    return pts_3rd, pts_16th


def extract_odds(row: dict) -> dict:
    """
    從 CSV 行提取賠率欄位。
    優先級：Pinnacle 開盤 → Pinnacle 收盤 → BbAv（多書商平均）→ None。
    AHh/AHCh：用戶手動加入的欄位，用於 AH-01 信號（可選）。
    """
    def _get(*keys):
        for k in keys:
            v = _safe_float(row.get(k, ""))
            if v is not None:
                return v
        return None

    return {
        "AvgH": _get("PSH",   "PSCH",   "BbAvH"),
        "AvgD": _get("PSD",   "PSCD",   "BbAvD"),
        "AvgA": _get("PSA",   "PSCA",   "BbAvA"),
        "AvgO": _get("P>2.5", "PC>2.5", "BbAv>2.5"),
        "AvgU": _get("P<2.5", "PC<2.5", "BbAv<2.5"),
        "AHh":  _safe_float(row.get("AHh",  "")),
        "AHCh": _safe_float(row.get("AHCh", "")),
    }


def _infer_season(rows: list[dict]) -> str:
    """
    從 CSV 第一個有效日期推算賽季代碼（如 '2526'）。
    德甲乙聯賽通常 7-8 月開始，故年份 Y → 賽季 Y/(Y+1)。
    """
    for row in rows:
        d = _parse_date(row.get("Date", ""))
        if d is not None:
            y1 = d.year
            y2 = y1 + 1
            return f"{str(y1)[2:]}{str(y2)[2:]}"
    return "unknown"


def build_fixtures_json(csv_path: Path, season: str | None = None) -> dict:
    """
    主要入口：讀取 CSV，計算所有統計，返回 fixtures dict。

    Args:
        csv_path: football-data.co.uk D2.csv 路徑（含當輪空白賽程行）
        season:   賽季代碼（如 '2526'）；None 則自動從日期推算

    Returns:
        與 scraper.py run_pre_match() 完全一致的 dict。
    """
    rows = load_csv(csv_path)
    if not rows:
        raise ValueError(f"CSV 為空或無有效行：{csv_path}")

    if season is None:
        season = _infer_season(rows)

    round_map    = infer_rounds(rows)
    round_num    = find_upcoming_round(rows, round_map)
    win          = _current_window(round_num)
    stats        = compute_team_stats(rows, round_map, up_to_round=round_num)
    pts_3rd, pts_16th = compute_standings(stats)

    # 建立當輪場次列表
    matches = []
    for row in rows:
        home = _normalize_team(row.get("HomeTeam", ""))
        away = _normalize_team(row.get("AwayTeam", ""))
        if not home or not away:
            continue
        key = f"{home}_vs_{away}"
        if round_map.get(key) != round_num:
            continue

        h_stats = stats.get(home, {})
        a_stats = stats.get(away, {})
        odds    = extract_odds(row)
        kickoff = _parse_kickoff_dt(row.get("Date", ""), row.get("Time", ""))

        matches.append({
            "HomeTeam":       home,
            "AwayTeam":       away,
            "KickoffDT":      kickoff,
            "H_pts":          h_stats.get("season_pts"),
            "A_pts":          a_stats.get("season_pts"),
            "pts_3rd":        pts_3rd,
            "pts_16th":       pts_16th,
            "H_window_score": h_stats.get("window_score"),
            "A_window_score": a_stats.get("window_score"),
            "H_form":         h_stats.get("recent_results", [])[:5],
            "A_form":         a_stats.get("recent_results", [])[:5],
            "H_form3_pre":    h_stats.get("form3"),
            "A_form3_pre":    a_stats.get("form3"),
            "RoundNum":       round_num,
            **odds,
        })

    # 按開球時間排序
    matches.sort(key=lambda m: m.get("KickoffDT") or "")

    return {
        "season":       season,
        "round":        round_num,
        "window":       win,
        "mode":         "pre",
        "fetched_at":   datetime.now().isoformat(timespec="seconds"),
        "pts_3rd":      pts_3rd,
        "pts_16th":     pts_16th,
        "team_stats":   stats,
        "matches":      matches,
        "_source":      str(csv_path),
        "_note":        "Generated by csv_processor.py v3.1.1",
    }


def _cli():
    """
    CLI 入口。
    用法：python csv_processor.py --csv data/D2.csv --output data/raw/R29_fixtures.json
    """
    parser = argparse.ArgumentParser(
        description="OREO CSV Processor — 讀取 football-data.co.uk D2.csv，輸出 fixtures JSON"
    )
    parser.add_argument("--csv",    required=True, help="D2.csv 路徑")
    parser.add_argument("--output", required=True, help="輸出 JSON 路徑（如 data/raw/R29_fixtures.json）")
    parser.add_argument("--season", default=None,  help="賽季代碼（如 2526），省略則自動推算")
    args = parser.parse_args()

    csv_path    = Path(args.csv)
    output_path = Path(args.output)

    if not csv_path.exists():
        raise FileNotFoundError(f"CSV 文件不存在：{csv_path}")

    logger.info("處理 CSV：%s", csv_path)
    result = build_fixtures_json(csv_path, season=args.season)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    logger.info("輸出：%s（R%d, %s, %d 場）",
                output_path, result["round"], result["window"], len(result["matches"]))
    print(f"[OK] R{result['round']} {result['window']} → {output_path}")
    print(f"     場次：{len(result['matches'])}，pts_3rd={result['pts_3rd']}，pts_16th={result['pts_16th']}")


# ── Tests ──────────────────────────────────────────────────────────────────────
def _test_core_utils():
    assert _normalize_team("Preußen Münster") == "Preussen Munster"
    assert _normalize_team("Hamburg") == "Hamburg"  # passthrough
    assert _safe_float("1.85") == 1.85
    assert _safe_float("") is None
    assert _safe_float("N/A") is None
    assert _safe_float(None) is None
    assert _parse_kickoff_dt("12/04/2026", "13:30:00") == "2026-04-12 13:30"
    assert _parse_kickoff_dt("", "13:30:00") is None
    assert _parse_kickoff_dt("12/04/2026", "") is None
    assert _current_window(1) == "W1"
    assert _current_window(6) == "W1"
    assert _current_window(7) == "W2"
    assert _current_window(18) == "W4"
    assert _current_window(29) == "W6"
    assert _current_window(99) == "W?"
    assert _window_start(1) == 1
    assert _window_start(6) == 1
    assert _window_start(18) == 18   # W4 start → H1_cumul anchor
    assert _window_start(27) == 18   # W5 → H1_cumul anchor
    assert _window_start(29) == 18   # W6 → H1_cumul anchor
    print("  [PASS] _test_core_utils")


def _test_csv_loading():
    import io as _io

    # Minimal CSV: 2 rounds (R1: 3 matches, R2: 2 matches)
    # Dates separated by 8 days to ensure round boundary detected
    fake_csv = """Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,PSH,PSD,PSA,P>2.5,P<2.5,BbAvH,BbAvD,BbAvA,BbAv>2.5,BbAv<2.5,AHh,AHCh
D2,01/08/2025,18:30:00,Hamburg,Hannover,2,1,H,1.85,3.40,4.50,1.80,1.95,,,,,,,
D2,02/08/2025,13:00:00,Karlsruhe,Nurnberg,0,0,D,2.10,3.20,3.50,2.10,1.72,,,,,,,
D2,02/08/2025,15:30:00,Bochum,Elversberg,1,2,A,1.70,3.60,5.00,1.75,2.05,,,,,,,
D2,12/08/2025,18:30:00,Darmstadt,Hamburg,1,0,H,2.30,3.10,3.20,1.85,1.90,,,,,,,
D2,12/08/2025,13:00:00,Hannover,Karlsruhe,,,,,,,,,,,,,,,
"""
    # Parse manually for testing (simulate load_csv from string)
    reader = csv.DictReader(_io.StringIO(fake_csv))
    rows = [r for r in reader if r.get("HomeTeam", "").strip()]
    assert len(rows) == 5, f"Expected 5 rows, got {len(rows)}"

    # Test infer_rounds
    round_map = infer_rounds(rows)
    assert round_map["Hamburg_vs_Hannover"] == 1
    assert round_map["Karlsruhe_vs_Nurnberg"] == 1
    assert round_map["Bochum_vs_Elversberg"] == 1
    assert round_map["Darmstadt_vs_Hamburg"] == 2
    assert round_map["Hannover_vs_Karlsruhe"] == 2  # upcoming (empty FTR) still gets round

    # Test find_upcoming_round
    upcoming = find_upcoming_round(rows, round_map)
    assert upcoming == 2, f"Expected upcoming=2, got {upcoming}"

    print("  [PASS] _test_csv_loading")


def _test_team_stats():
    import io as _io

    # 3 rounds: Hamburg W3, Hannover W1 D1 L1, Karlsruhe played only 2 games
    fake_rows_str = """Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,PSH
D2,01/08/2025,18:30:00,Hamburg,Hannover,2,1,H,1.85
D2,01/08/2025,15:30:00,Karlsruhe,Bochum,1,1,D,2.00
D2,09/08/2025,13:00:00,Hannover,Bochum,2,0,H,2.10
D2,09/08/2025,15:30:00,Elversberg,Hamburg,0,2,A,2.50
D2,17/08/2025,15:30:00,Hamburg,Karlsruhe,3,0,H,1.70
D2,17/08/2025,18:30:00,Bochum,Hannover,1,3,A,2.30
D2,25/08/2025,13:00:00,Hannover,Elversberg,,,,,
"""
    import csv as _csv
    reader = _csv.DictReader(_io.StringIO(fake_rows_str))
    rows = [r for r in reader if r.get("HomeTeam", "").strip()]
    round_map = infer_rounds(rows)
    upcoming = find_upcoming_round(rows, round_map)
    assert upcoming == 4, f"Expected upcoming=4, got {upcoming}"

    stats = compute_team_stats(rows, round_map, up_to_round=upcoming)

    # Hamburg: R1 H-win(3pts), R2 A-win(3pts), R3 H-win(3pts) = 9 pts
    assert stats["Hamburg"]["season_pts"] == 9, f"Hamburg pts={stats['Hamburg']['season_pts']}"
    # form3: last 3 = W,W,W → 9
    assert stats["Hamburg"]["form3"] == 9
    # form5: only 3 games → None
    assert stats["Hamburg"]["form5"] is None
    # Window W1 starts at round 1 → window_score = season_pts = 9
    assert stats["Hamburg"]["window_score"] == 9

    # Hannover: R1 loss(0), R2 win(3), R3 win(3) = 6 pts
    assert stats["Hannover"]["season_pts"] == 6
    assert stats["Hannover"]["form3"] == 6   # W,W,L reversed = W,W,L → 3+3+0=6
    assert stats["Hannover"]["form5"] is None  # only 3 games

    # Karlsruhe: R1 draw(1), R3 loss(0) = 1 pt, only 2 games → form3=None
    assert stats["Karlsruhe"]["season_pts"] == 1
    assert stats["Karlsruhe"]["form3"] is None  # only 2 games

    # Standings
    pts_3rd, pts_16th = compute_standings(stats)
    # Teams: Hamburg=9, Hannover=6, Elversberg=0 (1 game, lost), Bochum=1, Karlsruhe=1
    # Sorted: Hamburg(9), Hannover(6), Bochum(1) or Karlsruhe(1) at 3rd
    assert pts_3rd == 1, f"pts_3rd={pts_3rd}"
    assert pts_16th is None  # fewer than 16 teams

    print("  [PASS] _test_team_stats")


def _test_odds_and_fixtures():
    import io as _io

    # Row with Pinnacle odds
    row_pinnacle = {"PSH": "1.85", "PSD": "3.40", "PSA": "4.50",
                    "P>2.5": "1.80", "P<2.5": "1.95",
                    "AHh": "-0.5", "AHCh": "-0.75",
                    "BbAvH": "1.83", "BbAvD": "3.38", "BbAvA": "4.45"}
    odds = extract_odds(row_pinnacle)
    assert odds["AvgH"] == 1.85   # Pinnacle takes priority
    assert odds["AvgO"] == 1.80
    assert odds["AHh"] == -0.5
    assert odds["AHCh"] == -0.75

    # Row with Pinnacle closing only (no opening)
    row_closing = {"PSH": "", "PSD": "", "PSA": "",
                   "P>2.5": "", "P<2.5": "",
                   "PSCH": "1.87", "PSCD": "3.38", "PSCA": "4.52",
                   "PC>2.5": "1.78", "PC<2.5": "1.97",
                   "BbAvH": "1.83", "AHh": "", "AHCh": ""}
    odds2 = extract_odds(row_closing)
    assert odds2["AvgH"] == 1.87   # fallback to closing
    assert odds2["AvgO"] == 1.78

    # Row with only BbAv (no Pinnacle at all)
    row_bbav = {"PSH": "", "PSCH": "",
                "BbAvH": "1.83", "BbAvD": "3.38", "BbAvA": "4.45",
                "BbAv>2.5": "1.79", "BbAv<2.5": "1.96",
                "AHh": "", "AHCh": ""}
    odds3 = extract_odds(row_bbav)
    assert odds3["AvgH"] == 1.83   # fallback to BbAv
    assert odds3["AvgO"] == 1.79

    # Upcoming match row (all odds empty)
    row_future = {"PSH": "", "PSD": "", "PSA": "",
                  "P>2.5": "", "P<2.5": "",
                  "PSCH": "", "BbAvH": "", "AHh": "", "AHCh": ""}
    odds4 = extract_odds(row_future)
    assert odds4["AvgH"] is None
    assert odds4["AvgO"] is None
    assert odds4["AHh"] is None

    # Test _infer_season from date
    fake_rows = [{"Date": "01/08/2025", "HomeTeam": "A", "AwayTeam": "B"}]
    season = _infer_season(fake_rows)
    assert season == "2526", f"Expected '2526', got '{season}'"

    print("  [PASS] _test_odds_and_fixtures")


def main():
    _test_core_utils()
    _test_csv_loading()
    _test_team_stats()
    _test_odds_and_fixtures()
    print("csv_processor.py — 全部測試通過 [PASS]")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        _cli()
    else:
        main()
