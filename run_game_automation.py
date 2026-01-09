#!/usr/bin/env python3
import argparse
import os
import random
import re
import subprocess
import sys
import time


def ensure_mpl_cache():
    cache_dir = os.path.join(os.path.dirname(__file__), ".mplconfig")
    os.makedirs(cache_dir, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", cache_dir)


def parse_game_output(output):
    result = {
        "status": "UNKNOWN",
        "final_score": None,
        "food": None,
        "ammo": None,
        "zombies_killed": None,
        "turns_survived": None,
        "damage_taken": None,
    }

    if "GAME OVER!" in output:
        result["status"] = "GAME OVER"
    elif "YOU ESCAPED!" in output:
        result["status"] = "WIN"
    elif "QUIT GAME." in output:
        result["status"] = "QUIT"

    m = re.search(r"Final Score:\s*(\d+)", output)
    if m:
        result["final_score"] = int(m.group(1))

    m = re.search(r"Food:\s*(\d+)\s+Ammo:\s*(\d+)\s+Zombies Killed:\s*(\d+)", output)
    if m:
        result["food"] = int(m.group(1))
        result["ammo"] = int(m.group(2))
        result["zombies_killed"] = int(m.group(3))

    m = re.search(r"Turns Survived:\s*(\d+)\s+Damage Taken:\s*(\d+)", output)
    if m:
        result["turns_survived"] = int(m.group(1))
        result["damage_taken"] = int(m.group(2))

    return result


def analyze_game_output(output):
    attack_health_values = []
    attack_events = 0
    food_health_values = []
    health_events = []

    for line in output.splitlines():
        if "ZOMBIE ATTACK! Health decreased to" in line:
            m = re.search(r"Health decreased to\s+(\d+)", line)
            if m:
                value = int(m.group(1))
                attack_health_values.append(value)
                health_events.append(("attack", value))
            attack_events += 1
        elif "A zombie hit you! Health now" in line:
            m = re.search(r"Health now\s+(\d+)", line)
            if m:
                value = int(m.group(1))
                attack_health_values.append(value)
                health_events.append(("attack", value))
            attack_events += 1
        elif "You found food! Points increased to" in line:
            m = re.search(r"Health:\s+(\d+)", line)
            if m:
                value = int(m.group(1))
                food_health_values.append(value)
                health_events.append(("food", value))

    return {
        "attack_events": attack_events,
        "attack_health_values": attack_health_values,
        "food_health_values": food_health_values,
        "health_events": health_events,
    }


def validate_run(parsed, analysis):
    validation_notes = []
    health_drop_ok = None

    last_known_health = None
    for event, value in analysis["health_events"]:
        if event == "attack":
            if last_known_health is not None:
                if value >= last_known_health:
                    health_drop_ok = False
                    validation_notes.append(
                        f"attack_health_not_decreasing(prev={last_known_health}, now={value})"
                    )
                else:
                    if health_drop_ok is None:
                        health_drop_ok = True
            last_known_health = value
        elif event == "food":
            last_known_health = value

    damage_count_ok = None
    if parsed["damage_taken"] is not None:
        if analysis["attack_events"] > 0:
            damage_count_ok = parsed["damage_taken"] >= analysis["attack_events"]
            if not damage_count_ok:
                validation_notes.append(
                    f"damage_taken_lt_attacks(damage={parsed['damage_taken']}, attacks={analysis['attack_events']})"
                )
        else:
            damage_count_ok = True

    validation_pass = True
    if health_drop_ok is False or damage_count_ok is False:
        validation_pass = False
    if analysis["attack_events"] == 0:
        validation_notes.append("no_attack_events_observed")

    return {
        "attack_events": analysis["attack_events"],
        "health_drop_ok": health_drop_ok,
        "damage_count_ok": damage_count_ok,
        "validation_pass": validation_pass,
        "validation_notes": ";".join(validation_notes),
    }


def run_single_game(executable, moves_per_game, timeout_s, seed):
    rng = random.Random(seed)
    moves = "".join(rng.choice("wasd") + "\n" for _ in range(moves_per_game))

    start = time.monotonic()
    try:
        proc = subprocess.run(
            [executable],
            input=moves,
            text=True,
            capture_output=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return {"status": "TIMEOUT", "elapsed_ms": int((time.monotonic() - start) * 1000)}

    elapsed_ms = int((time.monotonic() - start) * 1000)
    parsed = parse_game_output(proc.stdout)
    analysis = analyze_game_output(proc.stdout)
    validation = validate_run(parsed, analysis)
    parsed["elapsed_ms"] = elapsed_ms
    parsed.update(validation)
    return parsed


def build_charts(rows, output_dir):
    ensure_mpl_cache()
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    os.makedirs(output_dir, exist_ok=True)

    run_ids = [r["run_id"] for r in rows]
    scores = [r["final_score"] or 0 for r in rows]
    kills = [r["zombies_killed"] or 0 for r in rows]
    damages = [r["damage_taken"] or 0 for r in rows]
    turns = [r["turns_survived"] or 0 for r in rows]
    attacks = [r.get("attack_events") or 0 for r in rows]
    runtimes = [r["elapsed_ms"] or 0 for r in rows]
    statuses = {}
    validation_counts = {"pass": 0, "fail": 0}
    health_drop_counts = {"ok": 0, "bad": 0, "unknown": 0}
    damage_count_counts = {"ok": 0, "bad": 0, "unknown": 0}
    for r in rows:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
        if r.get("validation_pass") is False:
            validation_counts["fail"] += 1
        else:
            validation_counts["pass"] += 1
        if r.get("health_drop_ok") is True:
            health_drop_counts["ok"] += 1
        elif r.get("health_drop_ok") is False:
            health_drop_counts["bad"] += 1
        else:
            health_drop_counts["unknown"] += 1
        if r.get("damage_count_ok") is True:
            damage_count_counts["ok"] += 1
        elif r.get("damage_count_ok") is False:
            damage_count_counts["bad"] += 1
        else:
            damage_count_counts["unknown"] += 1

    summary_chart_path = os.path.join(output_dir, "test_summary.png")
    fig, axes = plt.subplots(3, 2, figsize=(12, 10))
    fig.suptitle("Test Summary")

    outcomes_labels = list(statuses.keys())
    outcomes_values = [statuses[k] for k in outcomes_labels]
    axes[0, 0].bar(outcomes_labels, outcomes_values, color="#2c7fb8")
    axes[0, 0].set_title("Outcomes")
    axes[0, 0].set_ylabel("Count")

    axes[0, 1].bar(
        ["pass", "fail"],
        [validation_counts["pass"], validation_counts["fail"]],
        color=["#31a354", "#de2d26"],
    )
    axes[0, 1].set_title("Validation")
    axes[0, 1].set_ylabel("Count")

    axes[1, 0].bar(
        ["ok", "bad", "unknown"],
        [health_drop_counts["ok"], health_drop_counts["bad"], health_drop_counts["unknown"]],
        color=["#31a354", "#de2d26", "#9e9ac8"],
    )
    axes[1, 0].set_title("Health Drop Check")
    axes[1, 0].set_ylabel("Count")

    axes[1, 1].bar(
        ["ok", "bad", "unknown"],
        [damage_count_counts["ok"], damage_count_counts["bad"], damage_count_counts["unknown"]],
        color=["#31a354", "#de2d26", "#9e9ac8"],
    )
    axes[1, 1].set_title("Damage Count vs Attacks")
    axes[1, 1].set_ylabel("Count")

    avg_metrics = {
        "score": sum(scores) / len(scores) if scores else 0,
        "kills": sum(kills) / len(kills) if kills else 0,
        "damage": sum(damages) / len(damages) if damages else 0,
        "turns": sum(turns) / len(turns) if turns else 0,
        "attacks": sum(attacks) / len(attacks) if attacks else 0,
    }
    axes[2, 0].bar(list(avg_metrics.keys()), list(avg_metrics.values()), color="#41b6c4")
    axes[2, 0].set_title("Average Metrics")
    axes[2, 0].set_ylabel("Avg Value")

    axes[2, 1].hist(runtimes, bins=12, edgecolor="black", color="#636363")
    axes[2, 1].set_title("Runtime (ms)")
    axes[2, 1].set_ylabel("Count")

    fig.tight_layout()
    fig.savefig(summary_chart_path, dpi=140)
    plt.close(fig)

    details_chart_path = os.path.join(output_dir, "test_details.png")
    fig, axes = plt.subplots(1, 3, figsize=(12, 4))
    fig.suptitle("Test Details")

    axes[0].hist(scores, bins=12, edgecolor="black")
    axes[0].set_title("Final Score Distribution")
    axes[0].set_xlabel("Final Score")
    axes[0].set_ylabel("Count")

    axes[1].hist(kills, bins=10, edgecolor="black", color="#f28e2b")
    axes[1].set_title("Zombies Killed Distribution")
    axes[1].set_xlabel("Zombies Killed")
    axes[1].set_ylabel("Count")

    axes[2].scatter(attacks, damages, alpha=0.7, color="#2b8cbe")
    axes[2].set_title("Attacks vs Damage")
    axes[2].set_xlabel("Attack Events")
    axes[2].set_ylabel("Damage Taken")

    fig.tight_layout()
    fig.savefig(details_chart_path, dpi=140)
    plt.close(fig)

    return [
        summary_chart_path,
        details_chart_path,
    ]


def build_char_pngs(output_dir):
    ensure_mpl_cache()
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    os.makedirs(output_dir, exist_ok=True)
    chars = [
        ("player", "P", "#2ca25f"),
        ("zombie", "Z", "#de2d26"),
        ("food", "F", "#41b6c4"),
        ("ammo", "A", "#f28e2b"),
        ("exit", "E", "#756bb1"),
    ]
    paths = []
    for name, label, color in chars:
        path = os.path.join(output_dir, f"{name}.png")
        plt.figure(figsize=(2, 2))
        plt.text(
            0.5,
            0.5,
            label,
            fontsize=96,
            ha="center",
            va="center",
            color=color,
            fontweight="bold",
        )
        plt.axis("off")
        plt.tight_layout(pad=0)
        plt.savefig(path, dpi=96, transparent=True)
        plt.close()
        paths.append(path)
    return paths


def export_to_excel(rows, output_path):
    try:
        import pandas as pd
    except ImportError as exc:
        print("Missing pandas. Install with: pip install pandas xlsxwriter matplotlib", file=sys.stderr)
        raise exc

    df = pd.DataFrame(rows)
    summary = pd.DataFrame(
        {
            "metric": [
                "runs",
                "wins",
                "game_over",
                "quit",
                "timeout",
                "validations_failed",
                "health_drop_unknown",
                "damage_count_unknown",
                "avg_score",
                "median_score",
                "min_score",
                "max_score",
                "avg_kills",
                "avg_turns",
                "avg_damage",
                "avg_runtime_ms",
                "avg_attack_events",
            ],
            "value": [
                len(df),
                (df["status"] == "WIN").sum(),
                (df["status"] == "GAME OVER").sum(),
                (df["status"] == "QUIT").sum(),
                (df["status"] == "TIMEOUT").sum(),
                (~df["validation_pass"]).sum(),
                df["health_drop_ok"].isna().sum(),
                df["damage_count_ok"].isna().sum(),
                df["final_score"].mean(),
                df["final_score"].median(),
                df["final_score"].min(),
                df["final_score"].max(),
                df["zombies_killed"].mean(),
                df["turns_survived"].mean(),
                df["damage_taken"].mean(),
                df["elapsed_ms"].mean(),
                df["attack_events"].mean(),
            ],
        }
    )

    charts_dir = os.path.join(os.path.dirname(output_path), "charts")
    chart_paths = build_charts(rows, charts_dir)
    char_paths = build_char_pngs(os.path.join(charts_dir, "characters"))

    with pd.ExcelWriter(output_path, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name="runs", index=False)
        summary.to_excel(writer, sheet_name="summary", index=False)
        workbook = writer.book
        assets_sheet = workbook.add_worksheet("assets")
        runs_sheet = writer.sheets["runs"]
        summary_sheet = writer.sheets["summary"]

        for col_idx, col in enumerate(df.columns):
            width = max(len(col) + 2, 12)
            runs_sheet.set_column(col_idx, col_idx, width)

        summary_sheet.set_column(0, 1, 22)

        start_row = 2
        for idx, chart in enumerate(chart_paths):
            row = start_row + idx * 18
            summary_sheet.insert_image(row, 3, chart, {"x_scale": 0.9, "y_scale": 0.9})

        assets_sheet.set_column(0, 0, 20)
        assets_sheet.write(0, 0, "Character PNGs")
        for idx, path in enumerate(char_paths):
            row = 2 + idx * 12
            assets_sheet.write(row, 0, os.path.basename(path))
            assets_sheet.insert_image(row, 1, path, {"x_scale": 1.0, "y_scale": 1.0})


def main():
    parser = argparse.ArgumentParser(description="Auto-play game_new and export results to Excel.")
    parser.add_argument("--runs", type=int, default=10000, help="Number of games to play.")
    parser.add_argument("--moves", type=int, default=200, help="Moves per game.")
    parser.add_argument("--timeout", type=float, default=8.0, help="Timeout per game (seconds).")
    parser.add_argument("--seed", type=int, default=12345, help="Base RNG seed.")
    parser.add_argument("--output", default="game_report.xlsx", help="Excel output file.")
    parser.add_argument(
        "--executable",
        default="output/output/game_new",
        help="Path to game executable.",
    )
    args = parser.parse_args()

    if not os.path.exists(args.executable):
        print(f"Executable not found: {args.executable}", file=sys.stderr)
        sys.exit(1)

    rows = []
    for i in range(1, args.runs + 1):
        seed = args.seed + i
        result = run_single_game(args.executable, args.moves, args.timeout, seed)
        result["run_id"] = i
        result["seed"] = seed
        rows.append(result)

    export_to_excel(rows, args.output)
    print(f"Saved report to {args.output}")


if __name__ == "__main__":
    main()
