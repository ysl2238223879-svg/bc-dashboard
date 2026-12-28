"""Audit archived 17A output without downloading data or trading."""
import json
from pathlib import Path

def audit(data):
    errors=[]
    for row in data["results"]:
        key=(row["z"],row["minutes"])
        a=row["ci95_net_edge"]
        b=row["bonferroni15_net_edge"]
        for j,name in enumerate(("net","edge")):
            if not b[0][j]<=a[0][j]<=a[1][j]<=b[1][j]:
                errors.append((key,name,"non-nested quantiles"))
            if not a[0][j]<=row[name]<=a[1][j]:
                errors.append((key,name,"point outside percentile interval: review"))
        n=sum(v[0] for v in row["annual"].values())
        if n!=row["n"]:
            errors.append((key,"annual count mismatch"))
        for j,name in enumerate(("net","edge"),1):
            avg=sum(v[0]*v[j] for v in row["annual"].values())/n
            if abs(avg-row[name])>1e-8:
                errors.append((key,name,"annual weighted mean mismatch"))
    return errors

if __name__=="__main__":
    d=json.loads(Path(__file__).with_name("signal17.json").read_text())
    errors=audit(d)
    print(json.dumps(errors,indent=2))
    if errors:
        raise SystemExit(1)
