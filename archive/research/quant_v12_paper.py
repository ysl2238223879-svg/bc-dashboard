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
REPORT_SCHEMA = 2
BAR_COLUMNS = ("o", "h", "l", "c", "v", "bv")
CANDIDATES = (BASELINE, LONG_ONLY, replace(BASELINE, signal="clearance_0.25"),
              replace(BASELINE, signal="clearance_0.40"))
NAMES = dict(zip((candidate.signal for candidate in CANDIDATES),
                 ("原版双向", "纯多", "0.25 ATR", "0.40 ATR")))
FILTERED = tuple(candidate.signal for candidate in CANDIDATES[2:])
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


def account_blocks(trades, days):
    blocks = []
    equity = INITIAL_EQUITY
    for offset in range(0, days, BLOCK_DAYS):
        start = PROSPECTIVE_START + timedelta(days=offset)
        observed = min(BLOCK_DAYS, days - offset)
        end = start + timedelta(days=observed)
        rows = [trade for trade in trades if start.isoformat() <= trade["date"] < end.isoformat()]
        pnl = sum(trade["net_pnl_usdt"] for trade in rows)
        blocks.append({"start": start.isoformat(), "end_exclusive": end.isoformat(),
                       "days": observed, "trades": len(rows), "return_pct": 100 * pnl / equity})
        equity += pnl
    if blocks and blocks[-1]["days"] < BLOCK_DAYS:
        return blocks[:-1], blocks[-1]
    return blocks, None


def filtered_shorts(baseline, filtered):
    retained_dates = {trade["date"] for trade in filtered if trade["side"] == -1}
    omitted = [trade for trade in baseline
               if trade["side"] == -1 and trade["date"] not in retained_dates]
    return {
        "trades": omitted,
        "avoided_losses_usdt": sum(-min(0., trade["net_pnl_usdt"]) for trade in omitted),
        "foregone_profits_usdt": sum(max(0., trade["net_pnl_usdt"]) for trade in omitted),
        "omitted_baseline_net_usdt": sum(trade["net_pnl_usdt"] for trade in omitted),
    }


def contribution_replays(market, candidate, window, trades):
    winners = sorted((trade for trade in trades if trade["net_pnl_usdt"] > 0.),
                     key=lambda trade: (-trade["net_pnl_usdt"], trade["date"]))
    results = {}
    for count in (1, 2):
        if len(winners) < count:
            results[f"drop_{count}"] = None
            continue
        excluded = winners[:count]
        skip = market.dates.strftime("%Y-%m-%d").isin([trade["date"] for trade in excluded])
        signals = {**market.signals, candidate.signal: np.where(skip, 0, market.signals[candidate.signal])}
        model = replay(replace(market, signals=signals), candidate, window, STRESS)
        results[f"drop_{count}"] = {
            "excluded": [{key: trade[key] for key in ("date", "side", "net_pnl_usdt")}
                         for trade in excluded],
            **{key: model[key] for key in ("trades", "return_pct", "final_equity", "max_drawdown_pct")},
        }
    return results


def compare_controls(value, accounts, block=None):
    def reference(candidate):
        row = accounts[candidate.signal]
        return row["return_pct"] if block is None else row["closed_90_day_blocks"][block]["return_pct"]

    return {"vs_bilateral_pp": value - reference(BASELINE),
            "vs_long_only_pp": value - reference(LONG_ONLY)}


def sample_ready(days, accounts):
    return days >= MIN_OBSERVED_DAYS and all(
        accounts[candidate.signal]["trades"] >= MIN_TRADES_PER_ACCOUNT for candidate in CANDIDATES)


def preliminary_review(days, accounts, comparisons, sensitivity):
    if not sample_ready(days, accounts):
        return None

    def ahead(deltas):
        return all(value > 1e-10 for value in deltas.values())

    review = {}
    for name in FILTERED:
        blocks = accounts[name]["closed_90_day_blocks"]
        review[name] = {
            "ahead_of_both_controls": ahead(comparisons[name]),
            "closed_blocks_ahead_of_both": sum(
                ahead(compare_controls(row["return_pct"], accounts, block=i))
                for i, row in enumerate(blocks)),
            "closed_blocks": len(blocks),
            "ahead_after_omission": {
                count: ahead(row["vs_controls"]) if row is not None else None
                for count, row in sensitivity[name].items()
            },
        }
    return review


def simulate(candles):
    from backtest import v16 as archive

    verified_until = candles.index[-1].date() if len(candles) else None
    start = candles.index.searchsorted(pd.Timestamp(PROSPECTIVE_START, tz="UTC"))
    days = len(candles) - int(start)
    accounts = {}
    ledgers = {}
    sensitivity = {}
    if days:
        indicators = archive.indicators(candles)
        signals = research_signals(candles, indicators)
        market = Market(candles.index, candles[["o", "h", "l", "c"]].to_numpy(),
                        (indicators.atr / candles.c).shift().to_numpy(), signals)
        if not np.isfinite(market.atr_fraction[start:]).all():
            raise ValueError("frozen indicator warmup incomplete")
        window = slice(start, None)
        for candidate in CANDIDATES:
            trades = []
            row = replay(market, candidate, window, STRESS, trades)
            closed, pending = account_blocks(trades, days)
            accounts[candidate.signal] = {**row, "closed_90_day_blocks": closed, "open_90_day_block": pending}
            ledgers[candidate.signal] = trades
            sensitivity[candidate.signal] = contribution_replays(market, candidate, window, trades)
    else:
        for candidate in CANDIDATES:
            accounts[candidate.signal] = {"final_equity": INITIAL_EQUITY, "return_pct": 0., "trades": 0,
                                          "max_drawdown_pct": 0., "closed_90_day_blocks": [],
                                          "open_90_day_block": None}
            ledgers[candidate.signal] = []
            sensitivity[candidate.signal] = {"drop_1": None, "drop_2": None}
    comparisons = {name: compare_controls(row["return_pct"], accounts) for name, row in accounts.items()}
    for tests in sensitivity.values():
        for row in tests.values():
            if row is not None:
                row["vs_controls"] = compare_controls(row["return_pct"], accounts)
    ready = sample_ready(days, accounts)
    if not ready:
        for row in accounts.values():
            row.update(cagr_pct=None, sharpe=None)
    return {
        "status": "review_ready" if ready else ("collecting" if days else "awaiting_data"),
        "verified_through_utc": verified_until.isoformat() if verified_until else None,
        "observed_days": days, "accounts": accounts, "comparisons": comparisons,
        "short_audit": {name: filtered_shorts(ledgers[BASELINE.signal], ledgers[name]) for name in FILTERED},
        "contribution_sensitivity": sensitivity,
        "preliminary_review": preliminary_review(days, accounts, comparisons, sensitivity),
    }


def report_diagnostics(report):
    lines = ["", "## 逐笔核对过滤掉的空单", "",
             "按 UTC 成交日与原版双向配对。毛损益、成本和净损益取自原版的当时仓位。"
             "避免的亏损和错过的盈利都是归因金额，过滤后账户的实际差额还受后续仓位影响。", "",
             "| 过滤组 | 跳过笔数 | 避免亏损 USDT | 错过盈利 USDT | 原版被跳过空单净损益 USDT |",
             "|---|---:|---:|---:|---:|"]
    records = []
    for name, audit in report["short_audit"].items():
        trades = audit["trades"]
        lines.append(f"| {NAMES[name]} | {len(trades)} | {audit['avoided_losses_usdt']:.2f} | "
                     f"{audit['foregone_profits_usdt']:.2f} | {audit['omitted_baseline_net_usdt']:+.2f} |")
        for trade in trades:
            exit_label = {"close": "收盘", "stop": "止损", "target": "止盈"}[trade["exit"]]
            records.append(f"| {NAMES[name]} | {trade['date']} | {trade['gross_pnl_usdt']:+.2f} | "
                           f"{trade['modeled_cost_usdt']:.2f} | {trade['net_pnl_usdt']:+.2f} | "
                           f"{exit_label} |")
    if records:
        lines.extend(["", "| 过滤组 | UTC 成交日 | 原版毛损益 USDT | 模型成本 USDT | 原版净损益 USDT | 出场 |",
                      "|---|---|---:|---:|---:|---|", *records])
    else:
        lines.extend(["", "尚无可列出的被过滤空单。"])
    lines.extend([
        "", "## 剔除贡献最大的盈利交易", "",
        "按各账户原回放的单笔净利润排名，分别跳过最大的一笔或两笔，然后重跑后续仓位。"
        "双倍成本和未被剔除的信号沿用冻结规则。差值均以未剔除的原版双向、纯多为基准。", "",
        "| 策略 | 剔除 | 被剔除的 UTC 日期及原净利润 USDT | 重算后累计收益 | 较原版（百分点） | 较纯多（百分点） |",
        "|---|---|---|---:|---:|---:|",
    ])
    for name, tests in report["contribution_sensitivity"].items():
        for count, row in tests.items():
            title = "最大一笔" if count == "drop_1" else "最大两笔"
            if row is None:
                lines.append(f"| {NAMES[name]} | {title} | 盈利笔数不足 | — | — | — |")
            else:
                excluded = "、".join(f"{trade['date']} (+{trade['net_pnl_usdt']:.2f})"
                                    for trade in row["excluded"])
                delta = row["vs_controls"]
                lines.append(f"| {NAMES[name]} | {title} | {excluded} | {row['return_pct']:.2f}% | "
                             f"{delta['vs_bilateral_pp']:+.2f} | {delta['vs_long_only_pp']:+.2f} |")
    if report["preliminary_review"] is not None:
        lines.extend([
            "", "## 初评", "",
            "两项样本门槛均已满足。下表同时比较累计表现、完整 90 天分段和盈利交易敏感性。", "",
            "| 过滤组 | 累计同时跑赢两个对照 | 完整分段同时跑赢两个对照 | 剔除最大一笔后仍领先 | 剔除最大两笔后仍领先 |",
            "|---|---|---:|---|---|",
        ])
        answer = {True: "是", False: "否", None: "盈利笔数不足"}
        for name, review in report["preliminary_review"].items():
            after = review["ahead_after_omission"]
            lines.append(f"| {NAMES[name]} | {answer[review['ahead_of_both_controls']]} | "
                         f"{review['closed_blocks_ahead_of_both']}/{review['closed_blocks']} | "
                         f"{answer[after['drop_1']]} | {answer[after['drop_2']]} |")
    return lines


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
        "| 策略 | 成交笔数 | 模拟净值 USDT | 累计收益 | 较原版（百分点） | 较纯多（百分点） | 日收盘最大回撤 | 年化 | 夏普 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, row in report["accounts"].items():
        cagr = "—" if row["cagr_pct"] is None else f"{row['cagr_pct']:.2f}%"
        sharpe = "—" if row["sharpe"] is None else f"{row['sharpe']:.3f}"
        delta = report["comparisons"][name]
        vs_bilateral = f"{delta['vs_bilateral_pp']:+.2f}" if observed else "—"
        vs_long = f"{delta['vs_long_only_pp']:+.2f}" if observed else "—"
        lines.append(f"| {NAMES[name]} | {row['trades']} | {row['final_equity']:.2f} | "
                     f"{row['return_pct']:.2f}% | {vs_bilateral} | {vs_long} | "
                     f"{row['max_drawdown_pct']:.2f}% | {cagr} | {sharpe} |")
    remaining_days = max(0, MIN_OBSERVED_DAYS - observed)
    remaining_trades = "，".join(f"{NAMES[name]} {max(0, MIN_TRADES_PER_ACCOUNT - row['trades'])} 笔"
                                for name, row in report["accounts"].items())
    lines.extend([
        "", f"初评和年化、夏普展示门槛为 {MIN_OBSERVED_DAYS} 个正式日线，且每个账户至少 "
        f"{MIN_TRADES_PER_ACCOUNT} 笔。距门槛还差 {remaining_days} 天；各账户尚缺 {remaining_trades}。"
        "0 笔时净值表示初始账户余额。",
        "", "## 90 天分段", "",
        "分段收益按各账户该段期初净值计算，净值连续累积。未满 90 天的当前段单列，不计入初评分段。",
        "", "| UTC 窗口（终点不含） | 已观察 | 原版双向 | 纯多 | 0.25 ATR | 0.40 ATR |",
        "|---|---:|---:|---:|---:|---:|",
    ])
    blocks = next(iter(report["accounts"].values()))["closed_90_day_blocks"]
    for i, block in enumerate(blocks):
        cells = [f"{row['closed_90_day_blocks'][i]['return_pct']:.2f}%（{row['closed_90_day_blocks'][i]['trades']} 笔）"
                 for row in report["accounts"].values()]
        lines.append(f"| {block['start']} 至 {block['end_exclusive']} | 90/90 天 | " + " | ".join(cells) + " |")
    pending = next(iter(report["accounts"].values()))["open_90_day_block"]
    if pending:
        cells = [f"{row['open_90_day_block']['return_pct']:.2f}%（{row['open_90_day_block']['trades']} 笔）"
                 for row in report["accounts"].values()]
        lines.append(f"| {pending['start']} 至 {pending['end_exclusive']}（未满） | "
                     f"{pending['days']}/90 天 | " + " | ".join(cells) + " |")
    if not blocks and not pending:
        lines.append("| — | 0/90 天 | — | — | — | — |")
    lines.extend(report_diagnostics(report))
    lines.extend([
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
    if previous and previous["schema"] == REPORT_SCHEMA and len(candles) == len(initial):
        print("No new contiguous verified candles for the frozen comparison.", flush=True)
        return

    report = {
        "schema": REPORT_SCHEMA, "mode": "archive_based_frozen_prospective_paper", "symbol": SYMBOL,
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
