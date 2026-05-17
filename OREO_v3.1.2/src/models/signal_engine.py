"""
signal_engine.py — OREO v3.1
Subagent: Toney（signal-scanner）

職責：
1. 讀取單場比賽特徵（由 feature_engineering.compute_features 計算）
2. 對照 model_params.json 逐一檢查 12 個正向信號觸發條件
3. 核查 12 個迴避信號（per-direction：迴避信號只攔截其對應方向的注碼）
4. 套用注碼規則，計算每個方向的建議注碼
5. 輸出觸發清單、迴避清單、最終下注建議

注碼規則（來自 model_params.json / HANDOVER.md）：
  單向上限：1.5u
  P1+P1 → 1.5u，P1+P2 → 1.5u，P2+P2 → cap 1.0u
  任何+P4 → 只加 0.25u，不翻倍
  迴避信號觸發 → 該方向所有正向信號失效

CLI 用法：
  python signal_engine.py --features data/features/R25_features.json \\
                          --output   data/signals/R25_signals.json
"""

import json
import logging
import math
import argparse
from pathlib import Path
from datetime import datetime

logger = logging.getLogger(__name__)

ROOT       = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "model_params.json"


# ── 讀取 model_params ─────────────────────────────────────────────────────────
def _load_params() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


# ── 工具函式 ──────────────────────────────────────────────────────────────────
def _form_valid(v) -> bool:
    """form3/form5 值是有效數字（不是 None 也不是 NaN）。"""
    return v is not None and not (isinstance(v, float) and math.isnan(v))


# ── 正向信號：條件檢查 ────────────────────────────────────────────────────────
def _check_signal(sig_id: str, cond: dict, features: dict) -> bool:
    """
    通用正向信號條件檢查。
    所有條件必須同時成立才返回 True。
    條件字段：
      H_label, A_label, GapBucket, TS
      H_form3_min, H_form3_max, A_form3_max
      RoundNum_min
      ah_move_threshold, exclude_gapbucket
      team_any
    """
    m = features

    if "H_label" in cond:
        if m.get("H_label") != cond["H_label"]:
            return False

    if "A_label" in cond:
        if m.get("A_label") != cond["A_label"]:
            return False

    if "GapBucket" in cond:
        if m.get("GapBucket") != cond["GapBucket"]:
            return False

    if "TS" in cond:
        if m.get("TS") != cond["TS"]:
            return False

    if "H_form3_min" in cond:
        v = m.get("H_form3")
        if not _form_valid(v) or v < cond["H_form3_min"]:
            return False

    if "H_form3_max" in cond:
        v = m.get("H_form3")
        if not _form_valid(v) or v > cond["H_form3_max"]:
            return False

    if "A_form3_max" in cond:
        v = m.get("A_form3")
        if not _form_valid(v) or v > cond["A_form3_max"]:
            return False

    if "RoundNum_min" in cond:
        if m.get("RoundNum", 0) < cond["RoundNum_min"]:
            return False

    if "ah_move_threshold" in cond:
        v = m.get("AH_move")
        if v is None or v >= cond["ah_move_threshold"]:
            return False

    if "exclude_gapbucket" in cond:
        if m.get("GapBucket") in cond["exclude_gapbucket"]:
            return False

    if "team_any" in cond:
        team = cond["team_any"]
        if m.get("HomeTeam", "") != team and m.get("AwayTeam", "") != team:
            return False

    return True


# ── 迴避信號：全部硬編碼（條件格式不規則，無法通用解析）────────────────────
def check_avoid_signals(features: dict) -> dict[str, list[str]]:
    """
    核查所有 12 個迴避信號。
    返回 {'direction': ['AV-xx', ...], ...}
    例：{'under25': ['AV-01', 'AV-05'], 'away': ['AV-03']}
    """
    blocked: dict[str, list[str]] = {}

    def add(direction: str, av_id: str):
        blocked.setdefault(direction, []).append(av_id)

    m          = features
    H_label    = m.get("H_label")
    A_label    = m.get("A_label")
    GapBucket  = m.get("GapBucket")
    TS         = m.get("TS")
    FairH      = m.get("FairH")
    RoundNum   = m.get("RoundNum", 0)
    HomeTeam   = m.get("HomeTeam", "")
    AwayTeam   = m.get("AwayTeam", "")
    H_form3    = m.get("H_form3")
    A_form3    = m.get("A_form3")

    # AV-01：H_label=PROM AND H_form3 IN [4,5,6] → 封鎖 under25
    if H_label == "PROM" and _form_valid(H_form3) and H_form3 in (4, 5, 6):
        add("under25", "AV-01")

    # AV-02：A_label=PROM AND A_form3 <= 3 → 封鎖 under25
    if A_label == "PROM" and _form_valid(A_form3) and A_form3 <= 3:
        add("under25", "AV-02")

    # AV-03：GapBucket=A → 封鎖 away
    if GapBucket == "A":
        add("away", "AV-03")

    # AV-04：H_label=MID_SAFE AND RoundNum >= 27 → 封鎖 under25
    if H_label == "MID_SAFE" and RoundNum >= 27:
        add("under25", "AV-04")

    # AV-05：H_label=PROM AND RoundNum >= 18 → 封鎖 under25
    if H_label == "PROM" and RoundNum >= 18:
        add("under25", "AV-05")

    # AV-06：H_form3 <= 3 AND GapBucket=A → 封鎖 under25
    if _form_valid(H_form3) and H_form3 <= 3 and GapBucket == "A":
        add("under25", "AV-06")

    # AV-07：H_label=PROM AND H_form3 <= 3 → 封鎖 under25
    if H_label == "PROM" and _form_valid(H_form3) and H_form3 <= 3:
        add("under25", "AV-07")

    # AV-08：team_any=Karlsruhe → 封鎖 under25
    if "Karlsruhe" in HomeTeam or "Karlsruhe" in AwayTeam:
        add("under25", "AV-08")

    # AV-09：form_diff(H_form3 - A_form3) >= 4 → 封鎖 under25
    if _form_valid(H_form3) and _form_valid(A_form3):
        if (H_form3 - A_form3) >= 4:
            add("under25", "AV-09")

    # AV-10：TS=4 AND FairH IN [0.43, 0.60] → 封鎖 away
    if TS == 4 and FairH is not None and 0.43 <= FairH <= 0.60:
        add("away", "AV-10")

    # AV-11：A_form3 IN [4,5,6] → 封鎖 away
    if _form_valid(A_form3) and A_form3 in (4, 5, 6):
        add("away", "AV-11")

    # AV-12：H_label=RELEG AND RoundNum <= 17 → 封鎖 away
    if H_label == "RELEG" and RoundNum <= 17:
        add("away", "AV-12")

    return blocked


# ── 注碼計算 ──────────────────────────────────────────────────────────────────
def _calc_stake(signals: list[dict]) -> float:
    """
    給定同一方向的觸發信號列表，計算合併注碼。

    規則：
      單一信號 → 使用 stake_units
      P1+P1 or P1+P2 → cap 1.5u
      P2+P2 (只有P2) → cap 1.0u
      任何+P4 → base + 0.25u，cap 1.5u
      只有P4 → 0.25u
    """
    if not signals:
        return 0.0

    p1p2 = [s for s in signals if s["priority"] in ("P1", "P2")]
    has_p4 = any(s["priority"] == "P4" for s in signals)

    if not p1p2:
        base = 0.0
    elif len(p1p2) == 1:
        base = p1p2[0]["stake_units"]
    else:
        priorities = {s["priority"] for s in p1p2}
        if "P1" in priorities:
            base = 1.5          # P1+P1 or P1+P2 → cap 1.5u
        else:
            # 只有 P2
            base = min(sum(s["stake_units"] for s in p1p2), 1.0)

    stake = (base + 0.25) if has_p4 else base
    return round(min(stake, 1.5), 4)


# ── 主要掃描函式 ──────────────────────────────────────────────────────────────
def scan_match(features: dict, params: dict | None = None) -> dict:
    """
    掃描單場比賽，返回完整信號掃描結果。

    Input  features: compute_features() 的輸出 + HomeTeam/AwayTeam/RoundNum
    Output: {
        "HomeTeam": str,
        "AwayTeam": str,
        "RoundNum": int,
        "triggered": [{"id", "name", "direction", "priority", "stake_units"}, ...],
        "avoided_directions": {"under25": ["AV-01", ...], "away": ["AV-03"]},
        "bets": [{"direction", "stake_units", "signals": [ids]}, ...]
    }
    """
    if params is None:
        params = _load_params()

    signals_cfg = params["signals"]

    # ── 正向信號掃描 ──────────────────────────────────────────────────────────
    triggered: list[dict] = []
    for sig_id, sig in signals_cfg.items():
        if not sig.get("enabled", True):
            continue
        cond = sig.get("conditions", {})
        if _check_signal(sig_id, cond, features):
            triggered.append({
                "id":          sig_id,
                "name":        sig["name"],
                "direction":   sig["direction"],
                "priority":    sig["priority"],
                "stake_units": sig["stake_units"],
            })

    # ── 迴避信號核查 ──────────────────────────────────────────────────────────
    avoided = check_avoid_signals(features)

    # ── 過濾被迴避的正向信號 ──────────────────────────────────────────────────
    active: list[dict] = [t for t in triggered if t["direction"] not in avoided]

    # ── 按方向分組，計算注碼 ──────────────────────────────────────────────────
    by_direction: dict[str, list[dict]] = {}
    for sig in active:
        by_direction.setdefault(sig["direction"], []).append(sig)

    bets: list[dict] = []
    for direction, sigs in by_direction.items():
        stake = _calc_stake(sigs)
        if stake > 0:
            bets.append({
                "direction":   direction,
                "stake_units": stake,
                "signals":     [s["id"] for s in sigs],
                "signal_names": [s["name"] for s in sigs],
            })

    # 按 stake_units 降序排列
    bets.sort(key=lambda b: -b["stake_units"])

    return {
        "HomeTeam":          features.get("HomeTeam", ""),
        "AwayTeam":          features.get("AwayTeam", ""),
        "RoundNum":          features.get("RoundNum", 0),
        "KickoffDT":         features.get("KickoffDT", ""),
        "triggered":         triggered,
        "avoided_directions": avoided,
        "bets":              bets,
        "total_stake":       round(sum(b["stake_units"] for b in bets), 4),
    }


def scan_round(features_list: list[dict], params: dict | None = None) -> list[dict]:
    """掃描整輪所有場次，返回結果列表。"""
    if params is None:
        params = _load_params()
    return [scan_match(f, params) for f in features_list]


# ── CLI 入口 ──────────────────────────────────────────────────────────────────
def _cli():
    parser = argparse.ArgumentParser(description="OREO signal scanner")
    parser.add_argument("--features", required=True, help="features JSON path")
    parser.add_argument("--output",   required=True, help="output signals JSON path")
    args = parser.parse_args()

    with open(args.features, encoding="utf-8") as f:
        data = json.load(f)

    params = _load_params()
    results = scan_round(data["matches"], params)

    out = {
        "season":     data.get("season", ""),
        "round":      data.get("round", 0),
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
        "matches":    results,
    }
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"[OK] 信號掃描完成 → {args.output}")


# ── main()：測試 ──────────────────────────────────────────────────────────────
def main():
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s | %(message)s")
    params = _load_params()

    # ── 測試場景定義 ──────────────────────────────────────────────────────────
    # 精心設計，每個案例只測一個明確假設，避免意外副作用
    test_cases = [
        {
            # GapBucket=A + TS=2 → GBA-H(P1) + GBA-TS2(P2) → home 1.5u
            # H_form3=5 ∉ [0,3]，不觸發 AV-06；form_diff=5-3=2 < 4，不觸發 AV-09
            # AH_move=0 → AH-01 不觸發
            "_desc": "GBA-H(P1)+GBA-TS2(P2) → home=1.5u；AV-03 封鎖 away",
            "HomeTeam": "Hamburg", "AwayTeam": "Cologne",
            "RoundNum": 25, "KickoffDT": "2026-03-07 13:30",
            "H_label": "MID_SAFE", "A_label": "MID_SAFE",
            "GapBucket": "A",
            "H_form3": 5,   "A_form3": 3,   # diff=2
            "TS": 2,
            "FairH": 0.57,  "FairOver": 0.51,
            "AH_move": 0.0,
        },
        {
            # Karlsruhe + H_label=PROM + H_form3=5(4-6) + AH_move=-0.25
            # Triggered: AH-01, NEW-01(P1 over25), F-26(P4 over25)
            # AV-01: H_label=PROM AND H_form3 in [4,5,6] → under25 blocked
            # AV-08: Karlsruhe → under25 blocked
            "_desc": "AH-01+NEW-01+F-26；AV-01+AV-08 封鎖 under25",
            "HomeTeam": "Karlsruhe", "AwayTeam": "Bremen",
            "RoundNum": 26, "KickoffDT": "2026-03-14 13:30",
            "H_label": "PROM",   "A_label": "MID_SAFE",
            "GapBucket": "C",
            "H_form3": 5,        "A_form3": 3,   # diff=2，不觸發 AV-09；A_form3=3 ∉ [4,5,6]，不觸發 AV-11
            "TS": 2,
            "FairH": 0.45,       "FairOver": 0.52,
            "AH_move": -0.25,    # AH-01: < -0.1 AND GapBucket!=E
        },
        {
            # A_label=PROM + A_form3=1(≤3) → NEW-02 over25
            # H_label=MID_SAFE + RoundNum=25(≥18) → MID-LATE over25
            # AV-02: A_label=PROM AND A_form3<=3 → under25 blocked
            # AV-10: TS=4 AND FairH=0.50 ∈ [0.43,0.60] → away blocked
            # AV-11: A_form3=1 ∉ [4,5,6] → 不觸發
            "_desc": "NEW-02+MID-LATE → over25；AV-02+AV-10 各自封鎖方向",
            "HomeTeam": "Nurnberg", "AwayTeam": "Magdeburg",
            "RoundNum": 25, "KickoffDT": "2026-03-08 16:30",
            "H_label": "MID_SAFE", "A_label": "PROM",
            "GapBucket": "C",
            "H_form3": 5,   "A_form3": 1,   # diff=4 → AV-09 觸發 under25 (已由 AV-02 覆蓋)
            "TS": 4,
            "FairH": 0.50,  "FairOver": 0.53,
            "AH_move": 0.0,
        },
        {
            # R1 全 MARGIN；form3=NaN；所有 form 相關信號不應觸發
            "_desc": "R1 MARGIN；form3=NaN → 無信號觸發",
            "HomeTeam": "Bielefeld", "AwayTeam": "Dresden",
            "RoundNum": 1, "KickoffDT": "2025-08-01 20:30",
            "H_label": "MARGIN", "A_label": "MARGIN",
            "GapBucket": "C",
            "H_form3": float("nan"), "A_form3": float("nan"),
            "TS": 1,
            "FairH": 0.48,  "FairOver": 0.52,
            "AH_move": 0.0,
        },
    ]

    expected = [
        # Case 1：GBA-H + GBA-TS2，home 1.5u，away blocked
        {
            "triggered_ids":  {"GBA-H", "GBA-TS2"},
            "avoided_dirs":   {"away"},
            "bet_directions": {"home"},
            "home_stake":     1.5,
        },
        # Case 2：AH-01 + NEW-01 + F-26；under25 blocked；over25=1.25u(P1+P4), ah_home=1.0u
        {
            "triggered_ids":  {"AH-01", "NEW-01", "F-26"},
            "avoided_dirs":   {"under25"},
            "bet_directions": {"ah_home", "over25"},
            "over25_stake":   1.25,   # P1(1.0u) + P4 → 1.0+0.25=1.25u
        },
        # Case 3：NEW-02 + MID-LATE；under25 + away blocked；over25 only
        {
            "triggered_ids":  {"NEW-02", "MID-LATE"},
            "avoided_dirs":   {"under25", "away"},
            "bet_directions": {"over25"},
        },
        # Case 4：無觸發
        {
            "triggered_ids":  set(),
            "avoided_dirs":   set(),
            "bet_directions": set(),
        },
    ]

    print("=" * 60)
    print("signal_engine.py — 測試輸出")
    print("=" * 60)

    all_pass = True
    for i, (tc, exp) in enumerate(zip(test_cases, expected), 1):
        result = scan_match(tc, params)
        triggered_ids  = {t["id"] for t in result["triggered"]}
        avoided_dirs   = set(result["avoided_directions"].keys())
        bet_directions = {b["direction"] for b in result["bets"]}

        print(f"\n[案例 {i}] {tc['HomeTeam']} vs {tc['AwayTeam']}  R{tc['RoundNum']}")
        print(f"  描述：{tc['_desc']}")
        print(f"  觸發信號：{sorted(triggered_ids) or '無'}")
        print(f"  封鎖方向：{sorted(avoided_dirs) or '無'}")
        for b in result["bets"]:
            print(f"  下注：{b['direction']} {b['stake_units']}u  ({', '.join(b['signals'])})")

        checks = []

        exp_tri = exp.get("triggered_ids")
        if exp_tri is not None:
            ok = exp_tri.issubset(triggered_ids)
            checks.append(("expected signals triggered", ok,
                           f"expected subset {exp_tri}, got {triggered_ids}"))

        exp_av = exp.get("avoided_dirs")
        if exp_av is not None:
            ok = exp_av == avoided_dirs
            checks.append(("avoided directions", ok,
                           f"expected {exp_av}, got {avoided_dirs}"))

        exp_bd = exp.get("bet_directions")
        if exp_bd is not None:
            ok = exp_bd.issubset(bet_directions) if exp_bd else (bet_directions == set())
            checks.append(("bet directions", ok,
                           f"expected subset {exp_bd}, got {bet_directions}"))

        for dir_key in ("home_stake", "over25_stake", "under25_stake", "ah_home_stake"):
            exp_s = exp.get(dir_key)
            if exp_s is not None:
                direction = dir_key.replace("_stake", "")
                dir_bets = [b for b in result["bets"] if b["direction"] == direction]
                actual_s = dir_bets[0]["stake_units"] if dir_bets else 0
                ok = actual_s == exp_s
                checks.append((f"{direction} stake", ok,
                               f"expected {exp_s}, got {actual_s}"))

        for name, ok, detail in checks:
            status = "OK" if ok else "FAIL"
            if not ok:
                all_pass = False
            print(f"    [{status}] {name}  {detail if not ok else ''}")

    print("\n" + "=" * 60)
    print("全部通過 [PASS]" if all_pass else "有失敗項目，請核查上方 FAIL")
    print("=" * 60)


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        _cli()
    else:
        main()
