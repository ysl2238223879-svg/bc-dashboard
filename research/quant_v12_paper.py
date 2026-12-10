"""Frozen post-activation comparison of four BTCUSDT paper strategies."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from inspect import getsource
from io import StringIO
import json
from pathlib import Path
import zlib

import numpy as np
import pandas as pd

from research.quant_v12 import (
    BASELINE, LONG_ONLY, REPORT_MAX_BYTES, SYMBOL, THRESHOLD_SIGNALS, WORKERS, archive_path,
    digest, next_open_signal, research_signals, short_filter,
)
from research.quant_v12_sim import COSTS, INITIAL_EQUITY, Market, replay

PROSPECTIVE_START = date(2026, 12, 11)
WARMUP_START = PROSPECTIVE_START - timedelta(days=120)
MIN_OBSERVED_DAYS = 180
MIN_TRADES_PER_ACCOUNT = 20
BLOCK_DAYS = 90
MAX_MONTHLY_REQUESTS = 6
MAX_DAILY_REQUESTS = 18
BAR_COLUMNS = ("o", "h", "l", "c", "v", "bv")
CANDIDATES = (BASELINE, LONG_ONLY, replace(BASELINE, signal="clearance_0.25"),
              replace(BASELINE, signal="clearance_0.40"))
NAMES = dict(zip((candidate.signal for candidate in CANDIDATES),
                 ("原版双向", "纯多", "0.25 ATR", "0.40 ATR")))
STRESS = COSTS[1]
FROZEN_MODEL_SHA256 = "4ebde070e5facace862f456552b5d087b568a919afee091bd17a2530e99d26cc"


def frozen_model_id():
    from backtest import v16 as archive

    return digest({
        "symbol": SYMBOL, "start": PROSPECTIVE_START.isoformat(), "warmup": WARMUP_START.isoformat(),
        "candidates": [asdict(candidate) for candidate in CANDIDATES], "costs": asdict(STRESS),
        "initial_equity": INITIAL_EQUITY,
        "thresholds": {c.signal: THRESHOLD_SIGNALS.get(c.signal) for c in CANDIDATES},
        "readiness_and_blocks": [MIN_OBSERVED_DAYS, MIN_TRADES_PER_ACCOUNT, BLOCK_DAYS],
        "simulator": Path(__file__).with_name("quant_v12_sim.py").read_text(encoding="utf-8"),
        "signals_and_indicators": [getsource(function).replace("\r\n", "\n") for function in
                                   (research_signals, next_open_signal, short_filter,
                                    archive.indicators, archive.wilder)],
    })


def end_limit(as_of):
    """Reserve the most recently closed UTC day for archive publication."""
    return as_of - timedelta(days=1)


def monthly_dates(cursor, limit):
    month = pd.Timestamp(cursor).replace(day=1)
    dates = []
    for _ in range(MAX_MONTHLY_REQUESTS):
        next_month = month + pd.offsets.MonthBegin()
        if next_month.date() > limit:
            break
        dates.append(month.date())
        month = next_month
    return dates


def daily_dates(cursor, limit):
    return [cursor + timedelta(days=offset)
            for offset in range(min(MAX_DAILY_REQUESTS, max(0, (limit - cursor).days)))]


def empty_candles():
    return pd.DataFrame(columns=BAR_COLUMNS,
                        index=pd.DatetimeIndex([], tz="UTC", name="date"), dtype="float64")


def contiguous(candles, start, limit):
    expected = pd.date_range(start, limit - timedelta(days=1), tz="UTC", name="date")
    first_gap = expected.difference(candles.index).min()
    if pd.notna(first_gap):
        expected = expected[expected < first_gap]
    return candles.reindex(expected).loc[:, list(BAR_COLUMNS)]


def validate_bars(candles):
    if (not candles.index.is_unique or not candles.index.is_monotonic_increasing
            or not np.isfinite(candles.to_numpy()).all()
            or not ((candles.l > 0) & (candles.l <= candles[["o", "c"]].min(axis=1))
                    & (candles.h >= candles[["o", "c"]].max(axis=1))
                    & (candles.v >= candles.bv) & (candles.bv >= 0)).all()):
        raise ValueError("invalid candle snapshot")


def encode_checkpoint(candles):
    raw = candles.to_csv(index_label="date", date_format="%Y-%m-%d", lineterminator="\n",
                         float_format="%.17g").encode("utf-8")
    return {"encoding": "zlib+base64/csv", "sha256": sha256(raw).hexdigest(),
            "data": base64.b64encode(zlib.compress(raw, level=9)).decode("ascii")}


def decode_checkpoint(checkpoint):
    raw = zlib.decompress(base64.b64decode(checkpoint["data"], validate=True))
    if (checkpoint["encoding"] != "zlib+base64/csv"
            or sha256(raw).hexdigest() != checkpoint["sha256"]):
        raise ValueError("candle checkpoint checksum mismatch")
    frame = pd.read_csv(StringIO(raw.decode("utf-8")), index_col="date",
                        dtype={name: "float64" for name in BAR_COLUMNS}, float_precision="round_trip")
    frame.index = pd.to_datetime(frame.index, utc=True)
    validate_bars(frame)
    if len(frame) and not frame.index.equals(pd.date_range(
            WARMUP_START, frame.index[-1].date(), tz="UTC", name="date")):
        raise ValueError("candle checkpoint has a date gap")
    return frame


def merge_candles(*frames):
    present = [frame for frame in frames if len(frame)]
    if not present:
        return empty_candles()
    merged = pd.concat(present)
    merged = merged.loc[~merged.index.duplicated(keep="first")].sort_index()
    validate_bars(merged)
    return merged


def extend_checkpoint(previous, limit):
    from backtest import v16 as archive

    cursor = previous.index[-1].date() + timedelta(days=1) if len(previous) else WARMUP_START
    if cursor >= limit:
        return previous
    archive.WARM = pd.Timestamp(WARMUP_START, tz="UTC")
    archive.END = pd.Timestamp(limit, tz="UTC")
    archive.CACHE = Path(".v12-forward-verified")
    archive.CACHE.mkdir(exist_ok=True)

    def verified(path):
        raw = archive.archive(path)
        return empty_candles() if raw is None else archive.kline(raw).loc[:, list(BAR_COLUMNS)]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        paths = [f"monthly/klines/{SYMBOL}/1d/{SYMBOL}-1d-{month:%Y-%m}.zip"
                 for month in monthly_dates(cursor, limit)]
        monthly = list(pool.map(verified, paths))
        available = contiguous(merge_candles(previous, *monthly), WARMUP_START, limit)
        first_missing = available.index[-1].date() + timedelta(days=1) if len(available) else WARMUP_START
        daily = list(pool.map(verified, map(archive_path, daily_dates(first_missing, limit))))
    return contiguous(merge_candles(previous, *monthly, *daily), WARMUP_START, limit)


def closed_blocks(trades, days):
    blocks = []
    equity = INITIAL_EQUITY
    for block in range(days // BLOCK_DAYS):
        start = PROSPECTIVE_START + timedelta(days=block * BLOCK_DAYS)
        end = start + timedelta(days=BLOCK_DAYS)
        rows = [trade for trade in trades if start.isoformat() <= trade["date"] < end.isoformat()]
        pnl = sum(trade["net_pnl_usdt"] for trade in rows)
        blocks.append({"start": start.isoformat(), "end_exclusive": end.isoformat(),
                       "trades": len(rows), "return_pct": 100 * pnl / equity})
        equity += pnl
    return blocks


def simulate(candles):
    from backtest import v16 as archive

    verified_until = candles.index[-1].date() if len(candles) else None
    start = candles.index.searchsorted(pd.Timestamp(PROSPECTIVE_START, tz="UTC"))
    days = len(candles) - int(start)
    accounts = {}
    if days:
        indicators = archive.indicators(candles)
        signals = research_signals(candles, indicators)
        market = Market(candles.index, candles[["o", "h", "l", "c"]].to_numpy(),
                        (indicators.atr / candles.c).shift().to_numpy(), signals)
        if not np.isfinite(market.atr_fraction[start:]).all():
            raise ValueError("frozen indicator warmup incomplete")
        for candidate in CANDIDATES:
            trades = []
            row = replay(market, candidate, slice(start, None), STRESS, trades)
            accounts[candidate.signal] = {**row, "closed_90_day_blocks": closed_blocks(trades, days)}
    else:
        for candidate in CANDIDATES:
            accounts[candidate.signal] = {"final_equity": INITIAL_EQUITY, "return_pct": 0.,
                                          "max_drawdown_pct": 0., "trades": 0, "closed_90_day_blocks": []}
    ready = days >= MIN_OBSERVED_DAYS and all(row["trades"] >= MIN_TRADES_PER_ACCOUNT
                                             for row in accounts.values())
    if not ready:
        for row in accounts.values():
            row.update(cagr_pct=None, sharpe=None)
    return {
        "status": "review_ready" if ready else ("collecting" if days else "awaiting_data"),
        "verified_through_utc": verified_until.isoformat() if verified_until else None,
        "observed_days": days, "accounts": accounts,
    }


def markdown(report):
    statuses = {"awaiting_data": "等待冻结后的完整归档",
                "collecting": "样本积累中", "review_ready": "达到预设复核样本门槛"}
    observed = report["observed_days"]
    lines = [
        "# Quant V12 第五轮前瞻模拟", "",
        "四套参数于 2026-12-10 UTC 冻结。正式样本从 2026-12-11 00:00 UTC 的完整日线开始，"
        "符合只检验 2026-12-01 之后新行情的要求。冻结前的数据仅供预热，不产生前瞻成交和收益。", "",
        f"状态为**{statuses[report['status']]}**。已校验的连续归档覆盖至 "
        f"{report['verified_through_utc'] or '尚无'}（UTC，包含该日），其中正式样本 **{observed} 天**。", "",
        "每个策略独立从 1,000 USDT 开始。原版双向、纯多、0.25 ATR 和 0.40 ATR 均使用 1 ATR 止损、"
        "2R 止盈及原有逐仓风控，只有空头过滤规则不同。四个账户统一使用双倍成本。", "",
        "| 策略 | 成交笔数 | 模拟净值 USDT | 累计收益 | 日收盘最大回撤 | 年化 | 夏普 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, row in report["accounts"].items():
        cagr = "—" if row["cagr_pct"] is None else f"{row['cagr_pct']:.2f}%"
        sharpe = "—" if row["sharpe"] is None else f"{row['sharpe']:.3f}"
        lines.append(f"| {NAMES[name]} | {row['trades']} | {row['final_equity']:.2f} | "
                     f"{row['return_pct']:.2f}% | {row['max_drawdown_pct']:.2f}% | {cagr} | {sharpe} |")
    blocks = next(iter(report["accounts"].values()))["closed_90_day_blocks"]
    if blocks:
        lines.extend(["", "## 不重叠的完整 90 天窗口", "",
                      "| UTC 窗口（终点不含） | 原版双向 | 纯多 | 0.25 ATR | 0.40 ATR |",
                      "|---|---:|---:|---:|---:|"])
        for i, block in enumerate(blocks):
            cells = [f"{row['closed_90_day_blocks'][i]['return_pct']:.2f}%"
                     for row in report["accounts"].values()]
            lines.append(f"| {block['start']} 至 {block['end_exclusive']} | " + " | ".join(cells) + " |")
    lines.extend([
        "", f"至少积累 {MIN_OBSERVED_DAYS} 个正式日线且每个账户至少 {MIN_TRADES_PER_ACCOUNT} 笔，"
        "才展示年化与夏普。达到该门槛仅表示可以初步复核。0 笔时净值表示初始账户余额。",
        "", "逐仓保证金 ≤净值 10%，杠杆 ≤10 倍，总名义敞口 ≤100%，"
        "单笔计划损失含模型成本 ≤1%。双倍成本为单边手续费 10 bp、滑点 4 bp 及每笔固定资金成本 6 bp。",
        "", "公开归档通过 SHA-256 校验。遇到缺日时只处理连续前缀，缺日之后的行情等补齐再计入。"
        "北京时间每月 8 日及 15 日 09:17 复查，新数据到齐后在同一冻结规则下更新。"
        "所有成交按归档价格事后模拟，全程无交易所下单。",
        "", "[数据与冻结配置](prospective.json) · [第四轮历史研究](latest.md)", "",
    ])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--previous", type=Path, required=True)
    args = parser.parse_args()

    if frozen_model_id() != FROZEN_MODEL_SHA256:
        raise RuntimeError("frozen model checksum mismatch")
    previous = json.loads(args.previous.read_text(encoding="utf-8")) if args.previous.is_file() else None
    if previous and previous["model_sha256"] != FROZEN_MODEL_SHA256:
        raise RuntimeError("checkpoint belongs to a different frozen protocol")
    initial = decode_checkpoint(previous["candle_checkpoint"]) if previous else empty_candles()
    limit = end_limit(datetime.now(timezone.utc).date())
    candles = extend_checkpoint(initial, limit)
    if previous and len(candles) == len(initial):
        print("No new contiguous verified candles for the frozen comparison.", flush=True)
        return

    report = {
        "schema": 1, "mode": "archive_based_frozen_prospective_paper", "symbol": SYMBOL,
        "model_sha256": FROZEN_MODEL_SHA256, "prospective_start_utc": PROSPECTIVE_START.isoformat(),
        "warmup_start_utc": WARMUP_START.isoformat(), "cost_model": asdict(STRESS),
        "frozen_candidates": [asdict(candidate) for candidate in CANDIDATES],
        "readiness": {"minimum_days": MIN_OBSERVED_DAYS, "minimum_trades_per_account": MIN_TRADES_PER_ACCOUNT},
        "candle_checkpoint": encode_checkpoint(candles),
        **simulate(candles),
    }
    payload = json.dumps(report, ensure_ascii=True, allow_nan=False, indent=1) + "\n"
    if len(payload.encode("utf-8")) > REPORT_MAX_BYTES:
        raise RuntimeError("prospective report exceeds publication budget")
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "prospective.json").write_text(payload, encoding="utf-8")
    (args.output / "prospective.md").write_text(markdown(report), encoding="utf-8")
    print(f"V12_FORWARD {report['status']} observed_days={report['observed_days']}", flush=True)


if __name__ == "__main__":
    main()
