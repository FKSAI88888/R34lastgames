"""
report_generator.py — OREO v3.1.1
Subagent: Tonali（bet-sizing）

職責：
1. 讀取 signal_engine 的掃描結果（data/signals/R{N}_signals.json）
2. 整合每場下注建議，套用總注碼規則
3. 輸出 reports/recommendation_R{N}_draft.md（完整推薦清單）

輸出格式：
  ## OREO v3.1 — R{N} 推薦清單
  ### 下注場次
  每場：比賽信息、觸發信號、建議方向+注碼、迴避說明
  ### 本輪無信號場次
  ### 迴避提醒
  ### 統計摘要

CLI 用法：
  python report_generator.py --signals data/signals/R25_signals.json \\
                             --output  reports/recommendation_R25.md
"""

import json
import argparse
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parents[2]

# 方向顯示名稱
DIRECTION_LABEL = {
    "home":    "主勝",
    "away":    "客勝",
    "over25":  "大球 (>2.5)",
    "under25": "小球 (<2.5)",
    "ah_home": "亞盤主隊",
}

# 優先級標籤
PRIORITY_LABEL = {
    "P1": "[P1]",
    "P2": "[P2]",
    "P4": "[P4]",
}


# ── 格式化工具 ────────────────────────────────────────────────────────────────
def _kickoff_display(dt_str: str) -> str:
    """將 ISO 字串格式化為友好顯示，e.g. '週六 13:30'"""
    if not dt_str:
        return ""
    weekday_zh = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(dt_str, fmt)
            return f"{weekday_zh[dt.weekday()]} {dt.strftime('%m/%d %H:%M')}"
        except ValueError:
            continue
    return dt_str


def _stake_bar(stake: float) -> str:
    """將注碼視覺化，e.g. 1.5u → '[====..]'"""
    filled = int(stake / 0.25)
    return "[" + "=" * filled + "." * max(0, 6 - filled) + f"] {stake}u"


def _signal_line(sig_id: str, sig_name: str, priority: str, stake: float) -> str:
    """格式化單個信號行。"""
    return f"  - {PRIORITY_LABEL.get(priority, priority)} `{sig_id}` {sig_name}  ({stake}u)"


# ── 報告生成 ──────────────────────────────────────────────────────────────────
def generate_report(signals_data: dict) -> str:
    """
    生成推薦 Markdown 報告。

    signals_data: scan_round() 的輸出（即 signals JSON 的 content）
    """
    season    = signals_data.get("season", "")
    round_num = signals_data.get("round", 0)
    scanned   = signals_data.get("scanned_at", "")
    matches   = signals_data.get("matches", [])

    lines: list[str] = []

    # ── 標題 ─────────────────────────────────────────────────────────────────
    lines += [
        f"# OREO v3.1.1 — S{season} R{round_num} 推薦清單",
        f"",
        f"> 生成時間：{scanned}  |  信號版本：model_params.json v3.0",
        f"",
    ]

    # ── 分類場次 ──────────────────────────────────────────────────────────────
    bet_matches   = [m for m in matches if m.get("bets")]
    no_bet_matches = [m for m in matches if not m.get("bets")]
    avoided_only  = [m for m in matches if m.get("avoided_directions") and not m.get("bets")]

    # ── 下注場次 ──────────────────────────────────────────────────────────────
    if bet_matches:
        lines += [
            f"## 下注場次（共 {len(bet_matches)} 場）",
            "",
        ]
        for m in bet_matches:
            home      = m["HomeTeam"]
            away      = m["AwayTeam"]
            kickoff   = _kickoff_display(m.get("KickoffDT", ""))
            triggered = m.get("triggered", [])
            avoided   = m.get("avoided_directions", {})
            bets      = m.get("bets", [])

            lines += [f"### {home} vs {away}  {kickoff}", ""]

            # 觸發信號摘要
            lines += ["**觸發信號：**"]
            for sig in triggered:
                lines.append(_signal_line(
                    sig["id"], sig["name"], sig["priority"], sig["stake_units"]
                ))
            lines.append("")

            # 下注建議
            lines += ["**下注建議：**"]
            for bet in bets:
                direction_zh = DIRECTION_LABEL.get(bet["direction"], bet["direction"])
                bar = _stake_bar(bet["stake_units"])
                sig_ids = ", ".join(f"`{s}`" for s in bet["signals"])
                lines.append(f"  - **{direction_zh}**  {bar}  ({sig_ids})")
            lines.append("")

            # 迴避提醒
            if avoided:
                lines += ["**迴避提醒（以下方向已封鎖）：**"]
                for direction, av_ids in avoided.items():
                    direction_zh = DIRECTION_LABEL.get(direction, direction)
                    av_str = " / ".join(av_ids)
                    lines.append(f"  - ~~{direction_zh}~~ — {av_str}")
                lines.append("")

            lines += ["---", ""]
    else:
        lines += ["## 下注場次", "", "本輪無符合條件場次。", "", "---", ""]

    # ── 無信號場次 ────────────────────────────────────────────────────────────
    if no_bet_matches:
        lines += [
            f"## 本輪無信號場次（共 {len(no_bet_matches)} 場）",
            "",
        ]
        for m in no_bet_matches:
            home = m["HomeTeam"]
            away = m["AwayTeam"]
            kickoff = _kickoff_display(m.get("KickoffDT", ""))
            avoided_dirs = list(m.get("avoided_directions", {}).keys())
            if avoided_dirs:
                dirs_zh = " / ".join(DIRECTION_LABEL.get(d, d) for d in avoided_dirs)
                lines.append(f"- {home} vs {away}  {kickoff}  *(封鎖：{dirs_zh})*")
            else:
                lines.append(f"- {home} vs {away}  {kickoff}")
        lines.append("")

    # ── 統計摘要 ──────────────────────────────────────────────────────────────
    total_stake = sum(
        sum(b["stake_units"] for b in m.get("bets", []))
        for m in matches
    )
    total_bets = sum(len(m.get("bets", [])) for m in matches)

    lines += [
        "## 本輪統計摘要",
        "",
        f"| 項目 | 數值 |",
        f"|------|------|",
        f"| 掃描場次 | {len(matches)} 場 |",
        f"| 下注場次 | {len(bet_matches)} 場 |",
        f"| 下注項目 | {total_bets} 項 |",
        f"| 本輪總注碼 | {round(total_stake, 2)}u |",
        "",
    ]

    # 按方向統計
    direction_summary: dict[str, dict] = {}
    for m in matches:
        for b in m.get("bets", []):
            d = b["direction"]
            if d not in direction_summary:
                direction_summary[d] = {"count": 0, "stake": 0.0}
            direction_summary[d]["count"]  += 1
            direction_summary[d]["stake"]  += b["stake_units"]

    if direction_summary:
        lines += ["**按下注方向：**", ""]
        for direction, info in sorted(direction_summary.items()):
            direction_zh = DIRECTION_LABEL.get(direction, direction)
            lines.append(
                f"- {direction_zh}：{info['count']} 項 / {round(info['stake'], 2)}u"
            )
        lines.append("")

    # ── 安全提醒 ─────────────────────────────────────────────────────────────
    lines += [
        "---",
        "",
        "*此文件由 OREO v3.1 自動生成，僅供研究參考。*",
        "",
    ]

    return "\n".join(lines)


# ── 批次生成 + 保存 ───────────────────────────────────────────────────────────
def generate_and_save(
    signals_json_path: Path,
    output_path: Path,
) -> str:
    """讀取 signals JSON，生成報告，保存 Markdown。"""
    with open(signals_json_path, encoding="utf-8") as f:
        data = json.load(f)

    report = generate_report(data)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)
    return report


# ── CLI ───────────────────────────────────────────────────────────────────────
def _cli():
    parser = argparse.ArgumentParser(description="OREO 報告生成器（Tonali）")
    parser.add_argument("--signals", required=True, help="signals JSON path")
    parser.add_argument("--output",  required=True, help="output .md path")
    args = parser.parse_args()

    report = generate_and_save(Path(args.signals), Path(args.output))
    print(f"[OK] 報告生成 → {args.output}")
    print(f"     {report.count(chr(10))} 行")


# ── main()：測試 ──────────────────────────────────────────────────────────────
def main():
    # 使用合成信號數據測試報告格式
    sample_signals = {
        "season": "2526",
        "round": 25,
        "scanned_at": "2026-03-06T18:00:00",
        "matches": [
            {
                "HomeTeam": "Hamburg",
                "AwayTeam": "Cologne",
                "RoundNum": 25,
                "KickoffDT": "2026-03-07 13:30",
                "triggered": [
                    {"id": "GBA-H",    "name": "GapBucket=A x 主勝",        "direction": "home",   "priority": "P1", "stake_units": 0.75},
                    {"id": "GBA-TS2",  "name": "GapBucket=A x TS=2 x 主勝", "direction": "home",   "priority": "P2", "stake_units": 0.75},
                    {"id": "MID-LATE", "name": "主MID_SAFE x R18+ x 大球",  "direction": "over25", "priority": "P4", "stake_units": 0.25},
                ],
                "avoided_directions": {
                    "away": ["AV-03"],
                },
                "bets": [
                    {"direction": "home",   "stake_units": 1.5,  "signals": ["GBA-H", "GBA-TS2"],  "signal_names": ["GapBucket=A x 主勝", "GapBucket=A x TS=2 x 主勝"]},
                    {"direction": "over25", "stake_units": 0.25, "signals": ["MID-LATE"], "signal_names": ["主MID_SAFE x R18+ x 大球"]},
                ],
                "total_stake": 1.75,
            },
            {
                "HomeTeam": "Karlsruhe",
                "AwayTeam": "Bremen",
                "RoundNum": 25,
                "KickoffDT": "2026-03-07 13:30",
                "triggered": [
                    {"id": "AH-01",  "name": "亞盤移動利主",              "direction": "ah_home", "priority": "P1", "stake_units": 1.0},
                    {"id": "NEW-01", "name": "主PROM x H_form3中(4-6)",   "direction": "over25",  "priority": "P1", "stake_units": 1.0},
                    {"id": "F-26",   "name": "Karlsruhe x 大球",          "direction": "over25",  "priority": "P4", "stake_units": 0.25},
                ],
                "avoided_directions": {
                    "under25": ["AV-01", "AV-08"],
                },
                "bets": [
                    {"direction": "ah_home", "stake_units": 1.0,  "signals": ["AH-01"],          "signal_names": ["亞盤移動利主"]},
                    {"direction": "over25",  "stake_units": 1.25, "signals": ["NEW-01", "F-26"],  "signal_names": ["主PROM x H_form3中(4-6)", "Karlsruhe x 大球"]},
                ],
                "total_stake": 2.25,
            },
            {
                "HomeTeam": "Nurnberg",
                "AwayTeam": "Magdeburg",
                "RoundNum": 25,
                "KickoffDT": "2026-03-08 15:30",
                "triggered": [],
                "avoided_directions": {},
                "bets": [],
                "total_stake": 0,
            },
        ],
    }

    report = generate_report(sample_signals)

    # 保存到 reports/ 供目視確認
    out_path = ROOT / "reports" / "test_recommendation_R25.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8")

    print("=" * 60)
    print("report_generator.py — 測試輸出")
    print("=" * 60)
    print(report)
    print("=" * 60)

    # 驗證
    checks = [
        ("包含 R25 標題",         "R25 推薦清單" in report),
        ("包含 Hamburg 場次",     "Hamburg vs Cologne" in report),
        ("包含 Karlsruhe 場次",   "Karlsruhe vs Bremen" in report),
        ("包含下注建議",           "主勝" in report),
        ("包含 1.5u home",        "1.5u" in report),
        ("包含 1.25u over25",     "1.25u" in report),
        ("包含迴避提醒",           "AV-03" in report),
        ("包含統計摘要",           "總注碼" in report),
        ("輸出到文件",             out_path.exists()),
    ]

    all_pass = True
    for name, ok in checks:
        status = "OK" if ok else "FAIL"
        if not ok:
            all_pass = False
        print(f"  [{status}] {name}")

    print("=" * 60)
    print("全部通過 [PASS]" if all_pass else "有失敗項目，請核查上方 FAIL")
    print("=" * 60)
    print(f"\n報告已保存至：{out_path}")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        _cli()
    else:
        main()
