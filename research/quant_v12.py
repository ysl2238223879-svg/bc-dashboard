"""Bounded V12 research queue. Run from a scratch directory with public archive access."""

import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import asdict, replace
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd

from research.quant_v12_sim import Candidate, COSTS, Market, replay

SYMBOL = "BTCUSDT"
START = "2020-12-01"
END = "2026-12-01"
WINDOWS = {
    "development": (START, "2022-12-01"),
    "validation_1": ("2022-12-01", "2024-12-01"),
    "validation_2": ("2024-12-01", END),
    "full": (START, END),
}
WORKERS = 2
MAX_EXPERIMENTS = 16
MAX_DAILY_FALLBACK = 6
REPORT_MAX_BYTES = 160_000
MIN_TRADES = 20
CAGR_GATE = 50.
DRAWDOWN_GATE = 20.
SHARPE_GATE = 1.5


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


def load_market(cache):
    from backtest import v16 as archive

    archive.CACHE = cache
    cache.mkdir(parents=True, exist_ok=True)
    archive.START = pd.Timestamp(START, tz="UTC")
    archive.END = pd.Timestamp(END, tz="UTC")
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

    close = candles.c
    indicators = archive.indicators(candles)
    average = close.rolling(100).mean()
    upper = candles.h.shift().rolling(55).max()
    lower = candles.l.shift().rolling(55).min()
    breakout = pd.Series(np.nan, index=close.index)
    breakout = breakout.mask(close > upper, 1).mask(close < lower, -1).ffill().fillna(0)
    rsi = indicators.rsi
    signals = {
        "sma100": np.sign(close - average),
        "donchian55": breakout,
        "rsi_trend": pd.Series(np.select([(rsi < 40) & (close > average),
                                          (rsi > 60) & (close < average)], [1, -1]), index=close.index),
    }
    market = Market(
        candles.index, ohlc.to_numpy(), (indicators.atr / close).shift().to_numpy(),
        {name: signal.shift().fillna(0).to_numpy() for name, signal in signals.items()},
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
    return [Candidate(signal, stop, target, 10) for signal, stop, target in product(
        ("sma100", "donchian55", "rsi_trend"), (1., 1.5), (1.5, 2.5)
    )]


def feedback(results):
    ranked = []
    for candidate, scenarios in results:
        early = scenarios["development"]
        stressed = early["stress"]
        if min(early["base"]["trades"], stressed["trades"]) >= MIN_TRADES and stressed["sharpe"] is not None:
            ranked.append((stressed["sharpe"], candidate))
    ranked.sort(key=lambda item: -item[0])
    proposals = [replace(candidate, reward_risk=target)
                 for _, candidate in ranked[:2] for target in (2., 3.)]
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


def evaluate(market, candidate, windows):
    def run():
        scenarios = {}
        for name in windows:
            start, end = WINDOWS[name]
            left = market.dates.searchsorted(pd.Timestamp(start, tz="UTC"))
            right = market.dates.searchsorted(pd.Timestamp(end, tz="UTC"))
            scenarios[name] = {costs.name: replay(market, candidate, slice(left, right), costs)
                               for costs in COSTS}
        return scenarios

    return retry(run)


def run_wave(pool, market, candidates, windows):
    tasks = [(candidate, pool.submit(evaluate, market, candidate, windows))
             for candidate in unique(candidates)]
    results = []
    for candidate, task in tasks:
        try:
            results.append((candidate, task.result()))
        except Exception as error:
            raise RuntimeError(f"experiment failed: {asdict(candidate)} {windows}") from error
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


def research(market, coverage, source):
    initial = queue()
    with ProcessPoolExecutor(max_workers=WORKERS) as pool:
        early = run_wave(pool, market, initial, ("development",))
        followup = feedback(early)
        if len(initial) + len(followup) > MAX_EXPERIMENTS:
            raise RuntimeError("experiment budget exceeded")
        early.extend(run_wave(pool, market, followup, ("development",)))
        validation = dict(run_wave(pool, market, initial + followup,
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
        "schema": 1, "status": "complete", "source_id": source, "coverage": coverage,
        "windows_utc_end_exclusive": WINDOWS, "costs": [asdict(cost) for cost in COSTS],
        "gates": {"cagr_pct_min": CAGR_GATE, "drawdown_pct_max": DRAWDOWN_GATE,
                  "sharpe_min": SHARPE_GATE, "trades_min": MIN_TRADES},
        "initial_count": len(initial), "feedback_count": len(followup),
        "eligible_count": sum(row["eligible"] for row in rows),
        "scenario_count": len(rows) * len(WINDOWS) * len(COSTS), "experiments": rows,
        "generated_utc": pd.Timestamp.now(tz="UTC").isoformat(),
    }


def markdown(report):
    coverage = report["coverage"]
    lines = [
        "# Quant V12 历史研究报告", "",
        f"生成时间（UTC）{report['generated_utc']}。数据为 {SYMBOL} 永续合约 "
        f"{coverage['candles_including_warmup']} 根连续日线（含预热），归档下载校验 SHA-256。", "",
        f"初始实验 {report['initial_count']} 组，反馈实验 {report['feedback_count']} 组，"
        f"共回放 {report['scenario_count']} 个情景，全部门槛通过 {report['eligible_count']} 组。", "",
        "筛选要求每个窗口、两档成本均达到年化复合收益 ≥50%、日收盘最大回撤和"
        "模型内盘中回撤上界均 ≤20%、夏普 ≥1.5、至少交易 20 笔。夏普以零无风险利率和 365 天年化。", "",
        "反馈只用 2020-12 至 2022-12 的开发段压力夏普，后续检查两个独立起始净值的两年窗口"
        "和一条连续六年回放。历史窗口曾用于本项目研究，无法当作未见样本或前瞻业绩。", "",
        "| 信号 | 止损 ATR | 目标 R | 批次 | 六年基础 CAGR | 六年基础日回撤 | 六年压力 CAGR | 六年压力夏普 | 全部通过 |",
        "|---|---:|---:|---|---:|---:|---:|---:|---|",
    ]
    for row in report["experiments"]:
        config = row["config"]
        base = row["scenarios"]["full"]["base"]
        stress = row["scenarios"]["full"]["stress"]
        sharpe = "—" if stress["sharpe"] is None else f"{stress['sharpe']:.3f}"
        lines.append(
            f"| {config['signal']} | {config['stop_atr']} | {config['reward_risk']} | {row['wave']} | "
            f"{base['cagr_pct']:.2f}% | {base['max_drawdown_pct']:.2f}% | {stress['cagr_pct']:.2f}% | "
            f"{sharpe} | {'是' if row['eligible'] else '否'} |"
        )
    lines.extend([
        "", "信号按上一日收盘计算，下一日开盘模拟成交，每日收盘前平仓。逐仓单持仓，"
        "保证金 ≤净值 10%，杠杆 ≤10 倍，合计名义敞口 ≤净值 100%，计划单笔损失含模型成本 ≤净值 1%。"
        "同一根日线同时触及止损和止盈时按止损处理。", "",
        "基础档单边手续费 5 bp、滑点 2 bp，每笔固定资金成本 3 bp，压力档全部翻倍。"
        "固定资金成本为情景假设。日线止损成交、盘中顺序和强平机制属于模型近似，实际跳价和滑点会改变损失。", "",
        "完整分期指标、风控峰值、数据覆盖与每个未通过的筛选项见 [latest.json](latest.json)。"
        "所有指标仅供研究，历史回测无法保证未来收益。", "",
    ])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    source = source_id()
    if args.previous and args.previous.is_file():
        previous = json.loads(args.previous.read_text(encoding="utf-8"))
        if previous.get("source_id") == source and previous.get("status") == "complete":
            print("Identical source and fixed historical windows already complete.", flush=True)
            return

    market, coverage = load_market(Path(".v12-verified-archive"))
    report = research(market, coverage, source)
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
