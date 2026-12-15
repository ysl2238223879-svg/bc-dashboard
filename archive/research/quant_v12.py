"""Bounded V12 research queue. Run from a scratch directory with public archive access."""

import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import date, datetime, timezone
from hashlib import sha256
from math import prod
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd

from research.quant_v12_sim import Candidate, COSTS, Market, replay

SYMBOL = "BTCUSDT"
BASELINE = Candidate("breakout20", 1., 2., 10)
LONG_ONLY = replace(BASELINE, signal="breakout20_long_only")
OMIT_FOUR = replace(BASELINE, signal="diagnostic_omit_four")
FOUR_DATES = ("2025-08-26", "2025-08-30", "2025-11-18", "2026-01-26")
THRESHOLDS = (.10, .15, .20, .25, .30, .35, .40, .50)
THRESHOLD_SIGNALS = {f"clearance_{value:.2f}": value for value in THRESHOLDS}
FIXED_FILTER = "clearance_0.25"
ADAPTIVE = "training_selected_threshold"
WORKERS = 2
MAX_EXPERIMENTS = 16
MAX_DAILY_FALLBACK = 6
REPORT_MAX_BYTES = 160_000
MIN_TRADES = 20
CAGR_GATE = 50.
DRAWDOWN_GATE = 20.
SHARPE_GATE = 1.5


def windows_for(as_of):
    end = as_of.replace(day=1)
    start, split_1, split_2 = (end.replace(year=end.year - age).isoformat()
                               for age in (6, 4, 2))
    return {
        "development": (start, split_1),
        "validation_1": (split_1, split_2),
        "validation_2": (split_2, end.isoformat()),
        "full": (start, end.isoformat()),
    }


def already_complete(report, source, windows):
    return (report.get("status") == "complete" and report.get("source_id") == source
            and report.get("windows_utc_end_exclusive") == {
                name: list(window) for name, window in windows.items()
            })


def next_open_signal(long, short):
    new_long = long & ~long.shift(fill_value=False)
    new_short = short & ~short.shift(fill_value=False)
    return pd.Series(np.select([new_long, new_short], [1, -1]),
                     index=long.index).shift(fill_value=0)


def short_filter(signal, confirmation):
    """Apply a close-of-signal-day filter to the already lagged entry events."""
    return signal.where((signal != -1) | confirmation.shift(fill_value=False), 0)


def omit_four_shorts(signal):
    known = signal.index.strftime("%Y-%m-%d").isin(FOUR_DATES)
    return signal.mask((signal == -1) & known, 0)


def research_signals(candles, indicators):
    close = candles.c
    average = close.rolling(100).mean()
    upper = candles.h.shift().rolling(20).max()
    lower = candles.l.shift().rolling(20).min()
    baseline = next_open_signal((close > average) & (close > upper),
                                (close < average) & (close < lower))
    signals = {
        BASELINE.signal: baseline,
        LONG_ONLY.signal: baseline.clip(lower=0),
        OMIT_FOUR.signal: omit_four_shorts(baseline),
        **{name: short_filter(baseline, lower - close >= threshold * indicators.atr.shift())
           for name, threshold in THRESHOLD_SIGNALS.items()},
    }
    return {name: signal.to_numpy() for name, signal in signals.items()}


def serialized(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, indent=2) + "\n"


def digest(value):
    return sha256(serialized(value).encode("utf-8")).hexdigest()


def source_id():
    folder = Path(__file__).resolve().parent
    paths = (folder / "quant_v12.py", folder / "quant_v12_sim.py", folder.parent / "backtest/v16.py")
    return digest({path.name: path.read_text(encoding="utf-8") for path in paths})


def candle_id(ohlc):
    payload = ohlc.to_csv(float_format="%.12g", lineterminator="\n")
    return sha256(payload.encode("utf-8")).hexdigest()


def archive_path(day):
    return f"daily/klines/{SYMBOL}/1d/{SYMBOL}-1d-{day:%Y-%m-%d}.zip"


def load_market(cache, window):
    from backtest import v16 as archive

    archive.CACHE = cache
    cache.mkdir(parents=True, exist_ok=True)
    archive.START, archive.END = (pd.Timestamp(bound, tz="UTC") for bound in window)
    archive.WARM = archive.START - pd.Timedelta(days=120)
    expected = pd.date_range(archive.WARM, archive.END - pd.Timedelta(days=1), freq="D")
    monthly = archive.kline(archive.load("klines", "1d"))
    missing = expected.difference(monthly.index)
    if len(missing) > MAX_DAILY_FALLBACK:
        raise RuntimeError(f"{len(missing)} missing days exceed daily fallback cap")
    paths = [archive_path(day) for day in missing]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        recovered = list(pool.map(archive.archive, paths))
    archive.manifest.extend({"path": path, "ok": raw is not None}
                            for path, raw in zip(paths, recovered))
    candles = pd.concat([monthly] + [archive.kline(raw) for raw in recovered if raw is not None])
    candles = candles.loc[~candles.index.duplicated(keep="first")].sort_index().reindex(expected)
    ohlc = candles[["o", "h", "l", "c"]]
    valid = (np.isfinite(ohlc).all(axis=1) & (candles.l > 0)
             & (candles.l <= ohlc[["o", "c"]].min(axis=1))
             & (candles.h >= ohlc[["o", "c"]].max(axis=1)))
    if not valid.all():
        raise RuntimeError(f"missing or invalid candles: {list(candles.index[~valid][:10])}")

    indicators = archive.indicators(candles)
    market = Market(
        candles.index, ohlc.to_numpy(), (indicators.atr / candles.c).shift().to_numpy(),
        research_signals(candles, indicators),
    )
    active = market.dates >= archive.START
    if not np.isfinite(market.atr_fraction[active]).all():
        raise RuntimeError("ATR warmup incomplete")
    coverage = {
        "source": archive.BASE, "symbol": SYMBOL, "candles_including_warmup": len(expected),
        "warmup_start": expected[0].isoformat(), "end_exclusive": archive.END.isoformat(),
        "normalized_ohlc_sha256": candle_id(ohlc),
        "archive_files": archive.manifest, "daily_fallback_count": len(paths),
    }
    return market, coverage


def unique(candidates):
    return list(dict.fromkeys(candidates))


def queue():
    return [BASELINE, LONG_ONLY] + [replace(BASELINE, signal=name) for name in THRESHOLD_SIGNALS]


def rolling_plan(window):
    start, end = map(pd.Timestamp, window)
    test_starts = pd.date_range(start + pd.DateOffset(years=2), end, freq="6MS", inclusive="left")
    return [
        (((test - pd.DateOffset(years=2)).date().isoformat(), test.date().isoformat()),
         (test.date().isoformat(), (test + pd.DateOffset(months=6)).date().isoformat()))
        for test in test_starts
    ]


def select_threshold(training):
    eligible = [key for key, row in training.items()
                if row["trades"] >= MIN_TRADES and row["sharpe"] is not None]
    return max(eligible, key=lambda key: training[key]["sharpe"], default=BASELINE.signal)


def window_slice(market, bounds):
    return slice(*(market.dates.searchsorted(pd.Timestamp(bound, tz="UTC")) for bound in bounds))


def replay_fold(market, candidates, train, test):
    def run():
        train_slice = window_slice(market, train)
        test_slice = window_slice(market, test)
        training = {}
        for candidate in candidates:
            if candidate.signal in THRESHOLD_SIGNALS:
                row = replay(market, candidate, train_slice, COSTS[1])
                training[candidate.signal] = {key: row[key] for key in ("sharpe", "trades")}
        chosen = select_threshold(training)
        fields = ("return_pct", "max_drawdown_pct", "intraday_drawdown_upper_pct", "sharpe", "trades")
        results = {}
        for candidate in candidates:
            results[candidate.signal] = {}
            for cost in COSTS:
                row = replay(market, candidate, test_slice, cost)
                results[candidate.signal][cost.name] = {key: row[key] for key in fields}
        results[ADAPTIVE] = results[chosen]
        return {"train": train, "test": test, "test_days": int(test_slice.stop - test_slice.start),
                "training": training, "selected": chosen, "results": results}

    return retry(run)


def rolling_summary(folds):
    days = sum(fold["test_days"] for fold in folds)
    summary = {}
    for signal in folds[0]["results"]:
        summary[signal] = {}
        for cost in COSTS:
            rows = [fold["results"][signal][cost.name] for fold in folds]
            returns = [row["return_pct"] for row in rows]
            final_ratio = prod(1 + change / 100 for change in returns)
            summary[signal][cost.name] = {
                "compound_return_pct": (final_ratio - 1) * 100,
                "cagr_pct": (final_ratio ** (365 / days) - 1) * 100,
                "positive_folds": sum(change > 0 for change in returns),
                "beats_bilateral_folds": sum(
                    change > fold["results"][BASELINE.signal][cost.name]["return_pct"] + 1e-10
                    for change, fold in zip(returns, folds)),
                "beats_long_only_folds": sum(
                    change > fold["results"][LONG_ONLY.signal][cost.name]["return_pct"] + 1e-10
                    for change, fold in zip(returns, folds)),
                "worst_fold_return_pct": min(returns),
                "worst_fold_drawdown_pct": max(row["max_drawdown_pct"] for row in rows),
                "trades": sum(row["trades"] for row in rows),
            }
    return summary


def retry(task):
    for attempt in range(2):
        try:
            return task()
        except (TimeoutError, OSError) as error:
            if attempt:
                raise
            print(f"Retrying transient experiment failure once: {error}", flush=True)
            time.sleep(.25)


def direction_totals(trades):
    totals = {}
    for label, sign in (("long", 1), ("short", -1)):
        side = [trade for trade in trades if trade["side"] == sign]
        totals[label] = {
            "trades": len(side),
            **{field: sum(trade[field] for trade in side) for field in
               ("gross_pnl_usdt", "modeled_cost_usdt", "net_pnl_usdt")},
        }
    return totals


def baseline_attribution(trades, start, end, split_latest):
    totals = {"total": direction_totals(trades),
              "known_four_trades": [trade for trade in trades
                                    if trade["side"] == -1 and trade["date"] in FOUR_DATES]}
    if split_latest:
        midpoint = (pd.Timestamp(start) + pd.DateOffset(years=1)).date().isoformat()
        totals["subperiods"] = {
            f"{start} / {midpoint}": direction_totals(
                [trade for trade in trades if trade["date"] < midpoint]),
            f"{midpoint} / {end}": direction_totals(
                [trade for trade in trades if trade["date"] >= midpoint]),
        }
    return totals


def evaluate(market, candidate, windows, windows_to_run):
    def run():
        scenarios = {}
        for name in windows_to_run:
            start, end = windows[name]
            span = window_slice(market, (start, end))
            scenarios[name] = {}
            for costs in COSTS:
                trades = [] if candidate == BASELINE else None
                result = replay(market, candidate, span, costs, trades)
                if trades is not None:
                    result["attribution"] = baseline_attribution(
                        trades, start, end, split_latest=name == "validation_2")
                scenarios[name][costs.name] = result
        return scenarios

    return retry(run)


def run_wave(pool, market, candidates, windows, windows_to_run):
    tasks = [(candidate, pool.submit(evaluate, market, candidate, windows, windows_to_run))
             for candidate in unique(candidates)]
    results = []
    for candidate, task in tasks:
        try:
            results.append((candidate, task.result()))
        except Exception as error:
            raise RuntimeError(f"experiment failed: {asdict(candidate)} {windows_to_run}") from error
    return results


def gate(scenarios):
    failures = []
    for window, models in scenarios.items():
        for cost, row in models.items():
            for name, passed in (
                ("cagr", row["cagr_pct"] >= CAGR_GATE),
                ("drawdown", row["max_drawdown_pct"] <= DRAWDOWN_GATE),
                ("intraday_drawdown", row["intraday_drawdown_upper_pct"] <= DRAWDOWN_GATE),
                ("sharpe", row["sharpe"] is not None and row["sharpe"] >= SHARPE_GATE),
                ("trades", row["trades"] >= MIN_TRADES),
            ):
                if not passed:
                    failures.append(f"{window}/{cost}/{name}")
    return failures


def research(market, coverage, source, windows):
    candidates = queue()
    all_candidates = candidates + [OMIT_FOUR]
    plan = rolling_plan(windows["full"])
    if len(all_candidates) > MAX_EXPERIMENTS or len(plan) != 8:
        raise RuntimeError("experiment budget exceeded")
    with ProcessPoolExecutor(max_workers=WORKERS) as pool:
        results = dict(run_wave(pool, market, all_candidates, windows, tuple(windows)))
        tasks = [pool.submit(replay_fold, market, all_candidates, train, test) for train, test in plan]
        folds = [task.result() for task in tasks]

    rows = []
    for candidate in candidates:
        scenarios = results[candidate]
        failures = gate(scenarios)
        experiment_id = digest({"source": source, "config": asdict(candidate),
                                "market": coverage["normalized_ohlc_sha256"]})
        rows.append({"id": experiment_id, "config": asdict(candidate),
                     "eligible": not failures, "failed_gates": failures, "scenarios": scenarios})
    regular_count = len(candidates) * len(windows) * len(COSTS)
    fold_count = len(plan) * (len(THRESHOLDS) + len(all_candidates) * len(COSTS))
    return {
        "schema": 4, "strategy_revision": 4, "status": "complete", "source_id": source,
        "coverage": coverage, "windows_utc_end_exclusive": windows,
        "costs": [asdict(cost) for cost in COSTS],
        "gates": {"cagr_pct_min": CAGR_GATE, "drawdown_pct_max": DRAWDOWN_GATE,
                  "sharpe_min": SHARPE_GATE, "trades_min": MIN_TRADES},
        "initial_count": len(candidates), "feedback_count": 0,
        "eligible_count": sum(row["eligible"] for row in rows),
        "scenario_count": regular_count, "experiments": rows,
        "total_replays": regular_count + len(windows) * len(COSTS) + fold_count,
        "rolling": {"folds": folds, "summary": rolling_summary(folds)},
        "four_trade_diagnostic": {"dates_utc": FOUR_DATES, "scenarios": results[OMIT_FOUR]},
        "generated_utc": pd.Timestamp.now(tz="UTC").isoformat(),
    }


def label(signal):
    names = {BASELINE.signal: "原版双向", LONG_ONLY.signal: "纯多",
             OMIT_FOUR.signal: "事后仅删四笔", ADAPTIVE: "训练段选阈值"}
    return f"{THRESHOLD_SIGNALS[signal]:.2f} ATR" if signal in THRESHOLD_SIGNALS else names[signal]


def four_trade_markdown(report, experiments):
    full_baseline = experiments[BASELINE.signal]["scenarios"]["full"]["stress"]
    lines = [
        "## 只剔除已知四笔亏损的反事实", "",
        "该回放只在固定日期跳过原版空头，随后按账户净值重算仓位。"
        "这项诊断使用事后已知日期，排除在候选、选参和达标计数之外。", "",
        "| UTC 成交日 | 连续六年原版账户双倍成本下净损益 USDT |",
        "|---|---:|",
    ]
    for trade in full_baseline["attribution"]["known_four_trades"]:
        lines.append(f"| {trade['date']} | {trade['net_pnl_usdt']:.2f} |")
    lines.extend([
        "", "| 双倍成本窗口 | 原版累计收益 | 仅删四笔累计收益 | 0.25 ATR 累计收益 | 过滤相对仅删四笔 |",
        "|---|---:|---:|---:|---:|",
    ])
    for title, window in (("连续六年", "full"), ("最新两年", "validation_2")):
        base = experiments[BASELINE.signal]["scenarios"][window]["stress"]["return_pct"]
        only_four = report["four_trade_diagnostic"]["scenarios"][window]["stress"]["return_pct"]
        filter_25 = experiments[FIXED_FILTER]["scenarios"][window]["stress"]["return_pct"]
        lines.append(f"| {title} | {base:.2f}% | {only_four:.2f}% | {filter_25:.2f}% | "
                     f"{filter_25 - only_four:+.2f} 个百分点 |")
    return lines


def rolling_markdown(rolling):
    lines = [
        "## 滚动历史留出与阈值敏感性", "",
        "每折取前 24 个月作训练，接着留出 6 个月测试，步长 6 个月。"
        "选参对照在训练段至少交易 20 笔的阈值中选择双倍成本夏普最高者，同分取较低阈值；"
        "若没有合格阈值则用原版。固定阈值及双向、纯多对照不变。训练和留出时段依次推进，测试折互不重叠。"
        "四年汇总复合各测试折收益，最大回撤列为各折中的最大值。", "",
        "| 策略 | 基础成本年化 | 双倍成本年化 | 压力盈利折 | 压力跑赢原版折 | 压力跑赢纯多折 | 压力最差折收益 | 压力最大折内回撤 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for signal, costs in rolling["summary"].items():
        row = costs["stress"]
        lines.append(
            f"| {label(signal)} | {costs['base']['cagr_pct']:.2f}% | {row['cagr_pct']:.2f}% | "
            f"{row['positive_folds']}/8 | {row['beats_bilateral_folds']}/8 | "
            f"{row['beats_long_only_folds']}/8 | {row['worst_fold_return_pct']:.2f}% | "
            f"{row['worst_fold_drawdown_pct']:.2f}% |"
        )
    lines.extend([
        "", "### 双倍成本下逐折累计收益", "",
        "| 测试窗口（UTC，终点不含） | 原版双向 | 纯多 | 0.25 ATR | 事后仅删四笔 | 训练段选阈值及测试收益 |",
        "|---|---:|---:|---:|---:|---|",
    ])
    for fold in rolling["folds"]:
        results = fold["results"]
        cells = [f"{results[signal]['stress']['return_pct']:.2f}%"
                 for signal in (BASELINE.signal, LONG_ONLY.signal, FIXED_FILTER, OMIT_FOUR.signal)]
        chosen = f"{label(fold['selected'])} · {results[ADAPTIVE]['stress']['return_pct']:.2f}%"
        lines.append("| " + " | ".join([" / ".join(fold["test"]), *cells, chosen]) + " |")
    return lines


def markdown(report):
    coverage = report["coverage"]
    start, end = report["windows_utc_end_exclusive"]["full"]
    experiments = {row["config"]["signal"]: row for row in report["experiments"]}
    lines = [
        "# Quant V12 第四轮稳健性研究报告", "",
        f"生成时间（UTC）{report['generated_utc']}。BTCUSDT 永续合约归档，"
        f"六年研究窗口 {start} 至 {end}（终点不含），共 {coverage['candles_including_warmup']} 根日线（含预热）。", "",
        f"{report['initial_count']} 个候选及对照接受原有门槛筛选，形成 {report['scenario_count']} 个常规情景。"
        f"含滚动训练、测试和反事实共执行 {report['total_replays']} 次回放，达标 {report['eligible_count']} 组。", "",
        "固定比较原版双向、纯多，以及 0.10 至 0.50 ATR 共八个仅限空头的突破幅度阈值。"
        "所有组采用同一 1 ATR 止损和 2R 目标。筛选沿用每个常规窗口两档成本下"
        "年化 ≥50%、日回撤及模型盘中回撤上界 ≤20%、夏普 ≥1.5、至少 20 笔。", "",
        "留出数据不进入当折选参，但参与过前几轮研究。历史证据仅供探索，"
        "新归档到来前无法验证真正未见行情。方案与本轮解读见 [第四轮研究记录](../quant-v12-round-04.md)。", "",
    ]
    lines.extend(four_trade_markdown(report, experiments))
    lines.append("")
    lines.extend(rolling_markdown(report["rolling"]))
    lines.extend([
        "", "所有组仅做日内历史模拟。保证金 ≤净值 10%，杠杆 ≤10 倍，合计名义敞口 ≤100%，"
        "计划单笔损失含模型成本 ≤净值 1%。同日触及止损和止盈时按止损处理。"
        "基准单边手续费 5 bp、滑点 2 bp，每笔固定资金成本 3 bp，压力档全部翻倍。",
        "", "分项指标、训练得分、成本档、各折结果及四笔交易明细见 [latest.json](latest.json)。", "",
    ])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--as-of", type=date.fromisoformat, help="UTC date for historical reproduction")
    args = parser.parse_args()
    today = datetime.now(timezone.utc).date()
    if args.as_of and args.as_of > today:
        parser.error("--as-of cannot be in the future")
    windows = windows_for(args.as_of or today)
    source = source_id()
    if args.previous and args.previous.is_file():
        previous = json.loads(args.previous.read_text(encoding="utf-8"))
        if already_complete(previous, source, windows):
            print("Identical source and completed monthly window already published.", flush=True)
            return

    market, coverage = load_market(Path(".v12-verified-archive"), windows["full"])
    report = research(market, coverage, source, windows)
    content = json.dumps(report, sort_keys=True, allow_nan=False, indent=1) + "\n"
    if len(content.encode("utf-8")) > REPORT_MAX_BYTES:
        raise RuntimeError("report exceeds publication budget")
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "latest.json").write_text(content, encoding="utf-8")
    (args.output / "latest.md").write_text(markdown(report), encoding="utf-8")
    print(f"V12_COMPLETE experiments={len(report['experiments'])} "
          f"scenarios={report['scenario_count']} eligible={report['eligible_count']}", flush=True)


if __name__ == "__main__":
    main()
