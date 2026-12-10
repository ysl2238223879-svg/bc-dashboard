"""Bounded V12 research queue. Run from a scratch directory with public archive access."""

import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import date, datetime, timezone
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd

from research.quant_v12_sim import Candidate, COSTS, Market, replay

SYMBOL = "BTCUSDT"
SIGNALS = ("breakout20", "breakout55", "pullback20", "pullback20_momentum",
           "rsi_reclaim40", "rsi_reclaim45")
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


def research_signals(candles, indicators):
    close = candles.c
    average = close.rolling(100).mean()
    uptrend = close > average
    downtrend = close < average
    momentum = close.pct_change(20)
    above_fast = close > indicators.e20
    below_fast = close < indicators.e20
    reclaim = above_fast & ~above_fast.shift(fill_value=False)
    reject = below_fast & ~below_fast.shift(fill_value=False)
    signals = {}
    for period in (20, 55):
        upper = candles.h.shift().rolling(period).max()
        lower = candles.l.shift().rolling(period).min()
        signals[f"breakout{period}"] = next_open_signal(
            uptrend & (close > upper), downtrend & (close < lower))
    signals["pullback20"] = next_open_signal(uptrend & reclaim, downtrend & reject)
    signals["pullback20_momentum"] = next_open_signal(
        uptrend & reclaim & (momentum > 0), downtrend & reject & (momentum < 0))
    rsi = indicators.rsi
    for threshold in (40, 45):
        ceiling = 100 - threshold
        signals[f"rsi_reclaim{threshold}"] = next_open_signal(
            uptrend & (rsi.shift() < threshold) & (rsi >= threshold),
            downtrend & (rsi.shift() > ceiling) & (rsi <= ceiling))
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
    return [Candidate(signal, stop, 2., 10) for signal, stop in product(SIGNALS, (1., 1.5))]


def feedback(results):
    ranked = []
    for candidate, scenarios in results:
        early = scenarios["development"]
        stressed = early["stress"]
        if min(early["base"]["trades"], stressed["trades"]) >= MIN_TRADES and stressed["sharpe"] is not None:
            ranked.append((stressed["sharpe"], candidate))
    ranked.sort(key=lambda item: -item[0])
    proposals = [replace(candidate, reward_risk=target)
                 for _, candidate in ranked[:2] for target in (1.25, 3.)]
    existing = {candidate for candidate, _ in results}
    return [candidate for candidate in unique(proposals) if candidate not in existing]


def retry(task):
    for attempt in range(2):
        try:
            return task()
        except (TimeoutError, OSError) as error:
            if attempt:
                raise
            print(f"Retrying transient experiment failure once: {error}", flush=True)
            time.sleep(.25)


def evaluate(market, candidate, windows, windows_to_run):
    def run():
        scenarios = {}
        for name in windows_to_run:
            start, end = windows[name]
            left = market.dates.searchsorted(pd.Timestamp(start, tz="UTC"))
            right = market.dates.searchsorted(pd.Timestamp(end, tz="UTC"))
            scenarios[name] = {costs.name: replay(market, candidate, slice(left, right), costs)
                               for costs in COSTS}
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
    initial = queue()
    with ProcessPoolExecutor(max_workers=WORKERS) as pool:
        early = run_wave(pool, market, initial, windows, ("development",))
        followup = feedback(early)
        if len(initial) + len(followup) > MAX_EXPERIMENTS:
            raise RuntimeError("experiment budget exceeded")
        early.extend(run_wave(pool, market, followup, windows, ("development",)))
        validation = dict(run_wave(pool, market, initial + followup, windows,
                                   ("validation_1", "validation_2", "full")))

    rows = []
    for candidate, scenarios in early:
        scenarios.update(validation[candidate])
        failures = gate(scenarios)
        experiment_id = digest({"source": source, "config": asdict(candidate),
                                "market": coverage["normalized_ohlc_sha256"]})
        rows.append({"id": experiment_id, "config": asdict(candidate),
                     "wave": "initial" if candidate in initial else "feedback",
                     "eligible": not failures, "failed_gates": failures, "scenarios": scenarios})
    return {
        "schema": 2, "strategy_revision": 2, "status": "complete", "source_id": source, "coverage": coverage,
        "windows_utc_end_exclusive": windows, "costs": [asdict(cost) for cost in COSTS],
        "gates": {"cagr_pct_min": CAGR_GATE, "drawdown_pct_max": DRAWDOWN_GATE,
                  "sharpe_min": SHARPE_GATE, "trades_min": MIN_TRADES},
        "initial_count": len(initial), "feedback_count": len(followup),
        "eligible_count": sum(row["eligible"] for row in rows),
        "scenario_count": len(rows) * len(windows) * len(COSTS), "experiments": rows,
        "generated_utc": pd.Timestamp.now(tz="UTC").isoformat(),
    }


def markdown(report):
    coverage = report["coverage"]
    windows = report["windows_utc_end_exclusive"]
    start, split_1 = windows["development"]
    split_2, end = windows["validation_2"]
    lines = [
        "# Quant V12 第二版策略滚动研究报告", "",
        f"生成时间（UTC）{report['generated_utc']}。数据为 {SYMBOL} 永续合约 "
        f"{coverage['candles_including_warmup']} 根连续日线（含预热），归档下载校验 SHA-256。", "",
        f"初始实验 {report['initial_count']} 组，反馈实验 {report['feedback_count']} 组，"
        f"共回放 {report['scenario_count']} 个情景，全部门槛通过 {report['eligible_count']} 组。", "",
        "筛选要求每个窗口、两档成本均达到年化复合收益 ≥50%、日收盘最大回撤和"
        "模型内盘中回撤上界均 ≤20%、夏普 ≥1.5、至少交易 20 笔。夏普以零无风险利率和 365 天年化。", "",
        f"本轮六年窗口为 {start} 至 {end}（UTC，终点不含）。反馈只用 {start} 至 {split_1} "
        f"开发段的压力夏普。后续分别在 {split_1} 至 {split_2}、{split_2} 至 {end} 两段独立重置净值，"
        "并另跑连续六年。首轮归因影响了本轮的策略设计，重叠历史窗口只用于探索。", "",
        "第二轮以新突破、趋势回踩后重新穿越 EMA20、RSI 回归作进场事件。"
        "趋势方向由 100 日均线确定，另比较带 20 日动量确认的回踩。"
        "条件持续成立期间保持空仓，直到出现新事件。"
        "首轮成本归因及策略变更依据见 [第二轮研究记录](../quant-v12-round-02.md)。", "",
        "| 信号 | 止损 ATR | 目标 R | 批次 | 六年基础笔数 | 毛损益 USDT | 模型成本 USDT | 基础 CAGR | 基础日回撤 | 压力 CAGR | 压力夏普 | 全部通过 |",
        "|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in report["experiments"]:
        config = row["config"]
        base = row["scenarios"]["full"]["base"]
        stress = row["scenarios"]["full"]["stress"]
        sharpe = "—" if stress["sharpe"] is None else f"{stress['sharpe']:.3f}"
        lines.append(
            f"| {config['signal']} | {config['stop_atr']} | {config['reward_risk']} | {row['wave']} | "
            f"{base['trades']} | {base['gross_pnl_usdt']:.2f} | {base['modeled_cost_usdt']:.2f} | "
            f"{base['cagr_pct']:.2f}% | {base['max_drawdown_pct']:.2f}% | {stress['cagr_pct']:.2f}% | "
            f"{sharpe} | {'是' if row['eligible'] else '否'} |"
        )
    lines.extend([
        "", "信号按上一日收盘计算，下一日开盘模拟成交，每日收盘前平仓。逐仓单持仓，"
        "保证金 ≤净值 10%，杠杆 ≤10 倍，合计名义敞口 ≤净值 100%，计划单笔损失含模型成本 ≤净值 1%。"
        "同一根日线同时触及止损和止盈时按止损处理。", "",
        "基础档单边手续费 5 bp、滑点 2 bp，每笔固定资金成本 3 bp，压力档全部翻倍。"
        "毛损益按同一笔已模拟成交的数量及未加滑点的价格差复算，减去模型成本后等于账户净损益。"
        "固定资金成本为情景假设。日线止损成交、盘中顺序和强平机制属于模型近似，实际跳价和滑点会改变损失。", "",
        "完整分期指标、风控峰值、数据覆盖与每个未通过的筛选项见 [latest.json](latest.json)。"
        "所有指标仅供研究，历史回测无法保证未来收益。", "",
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
    content = serialized(report)
    if len(content.encode("utf-8")) > REPORT_MAX_BYTES:
        raise RuntimeError("report exceeds publication budget")
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "latest.json").write_text(content, encoding="utf-8")
    (args.output / "latest.md").write_text(markdown(report), encoding="utf-8")
    print(f"V12_COMPLETE experiments={len(report['experiments'])} "
          f"scenarios={report['scenario_count']} eligible={report['eligible_count']}", flush=True)


if __name__ == "__main__":
    main()
