"""Independent audit: recompute historical report identities; no trading."""
import json, math
from pathlib import Path

def audit(report):
    expected_signals = {"breakout20", "breakout20_long_only"} | {"clearance_" + x for x in ("0.10","0.15","0.20","0.25","0.30","0.35","0.40","0.50")}
    windows = {"development","full","validation_1","validation_2"}
    costs = {"base","stress"}
    fields = ("final_equity","days","cagr_pct","return_pct","gross_pnl_usdt","modeled_cost_usdt","max_margin_pct","max_gross_pct","max_planned_loss_pct")
    try:
        experiments = report["experiments"]
        signals = [e["config"]["signal"] for e in experiments]
        if len(signals) != 10 or set(signals) != expected_signals:
            raise ValueError("missing or duplicate strategy")
        for e in experiments:
            if any(e["config"][k] != v for k,v in {"leverage":10,"stop_atr":1,"reward_risk":2}.items()):
                raise ValueError("unexpected config")
            if set(e["scenarios"]) != windows:
                raise ValueError("window coverage")
            for models in e["scenarios"].values():
                if set(models) != costs:
                    raise ValueError("cost coverage")
                for row in models.values():
                    if any(type(row[k]) not in (int,float) or not math.isfinite(row[k]) for k in fields):
                        raise ValueError("invalid numeric field")
                    if row["days"] <= 0 or row["final_equity"] <= 0 or any(row[k] < 0 for k in fields[5:]):
                        raise ValueError("invalid domain")
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as exc:
        return {"scenarios":0,"failures":[str(exc)],"scope":"report schema and arithmetic only"}
    failures = []
    count = 0
    for exp in report["experiments"]:
        for window, models in exp["scenarios"].items():
            for cost, row in models.items():
                count += 1
                expected = 100 * ((row["final_equity"]/1000)**(365/row["days"])-1)
                checks = {
                    "cagr": math.isclose(expected,row["cagr_pct"],abs_tol=1e-8),
                    "return": math.isclose((row["final_equity"]/1000-1)*100,row["return_pct"],abs_tol=1e-8),
                    "pnl": math.isclose(row["gross_pnl_usdt"]-row["modeled_cost_usdt"],row["final_equity"]-1000,abs_tol=1e-7),
                    "risk": row["max_margin_pct"]<=10+1e-8 and row["max_gross_pct"]<=100+1e-8 and row["max_planned_loss_pct"]<=1+1e-8,
                }
                failures.extend([exp["config"]["signal"],window,cost,k] for k,v in checks.items() if not v)
    return {"scenarios":count,"failures":failures,"scope":"report arithmetic only; no liquidation or market replay"}

if __name__ == "__main__":
    result = audit(json.loads(Path("research/quant-v12-report/latest.json").read_text()))
    print(json.dumps(result,indent=2))
    raise SystemExit(bool(result["failures"]))
