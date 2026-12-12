"""Independent audit: recompute historical report identities; no trading."""
import json, math
from pathlib import Path

def audit(report):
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
