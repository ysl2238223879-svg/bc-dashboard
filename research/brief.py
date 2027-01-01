"""Small read-only report. Works with just the remote queue and paper ledger."""
from datetime import datetime,timezone,timedelta
import json
from pathlib import Path
from statistics import mean

HERE=Path(__file__).resolve().parent
BAR=14400
FEE=.00105


def summary(queue, ledger, now):
    window=now-timedelta(days=1)
    def recent(timestamp):
        return timestamp and window<datetime.fromisoformat(timestamp)<=now
    jobs=queue['jobs']
    rows=ledger['observations']
    latest=rows[-1] if rows else None
    today=[r for r in rows if recent(r['observed_at'])]
    base=datetime.fromisoformat(ledger['start_utc']).timestamp()
    boundary=int(now.timestamp())//BAR*BAR
    cuts=[boundary-i*BAR for i in range(6) if boundary-i*BAR>=base]
    seen={r['cut'] for r in rows}
    if len(seen)!=len(rows) or [r['cut'] for r in rows]!=sorted(seen):
        raise ValueError('duplicate or reversed ledger')
    gaps=[datetime.fromtimestamp(t,timezone.utc).isoformat() for t in sorted(cuts) if t not in seen]
    completed=[datetime.fromisoformat(j['finished']) for j in jobs if j['status']=='done' and j.get('finished')]
    last=max(completed) if completed else None
    report=dict(asof_utc=now.isoformat(),
        minutes_since_last_result=int((now-last).total_seconds()/60) if last else None,
        no_result_for_two_hours=last is None or now-last>=timedelta(hours=2),
        paper_due_and_missing=boundary not in seen and now.timestamp()-boundary>=1200,
        implementation_errors={j['id']:j['implementation_error'] for j in jobs if j.get('implementation_error')},
        archived_finished_24h=[j['id'] for j in jobs if j['status']=='done' and recent(j.get('finished'))],
        failed_attempt_groups_24h={j['id']:j.get('error') for j in jobs
                                   if j['status']=='blocked' and recent(j.get('finished'))},
        pending=[j['id'] for j in jobs if j['status'] in ('ready','running','design')],
        idle_batches=queue['idle'],paper_observed_24h=len(today),paper_missing_cuts_utc=gaps,
        paper_observations_total=len(rows))
    if latest:
        first=rows[0]['assets']
        # Hypothetical passive reference at first observed closes; no gap filling.
        basket=mean(latest['assets'][k]['close']/a['close'] for k,a in first.items())
        returns=[b['equity']/a['equity']-1 for a,b in zip(rows,rows[1:]) if b['cut']==a['cut']+BAR]
        slippage=[]
        for a,b in zip(rows,rows[1:]):
            if b['cut']!=a['cut']+BAR:
                continue
            for asset,x in b['assets'].items():
                if x['fill'] is not None:
                    side=a['assets'][asset]['order'][0]
                    slippage.append((1 if side=='buy' else -1)*(x['fill']/a['assets'][asset]['close']-1)*1e4)
        report.update(last_cut_utc=datetime.fromtimestamp(latest['cut'],timezone.utc).isoformat(),
            recorded_gaps_total=sum(r['missed'] for r in rows),
            paper_nav=latest['equity'],filled_orders=sum(x['fill'] is not None for r in rows for x in r['assets'].values()),
            basket_net_pct_since_first_close=(basket*(1-FEE)/(1+FEE)-1)*100 if len(rows)>1 else None,
            worst_adjacent_4h_pct=100*min(returns) if returns else None,
            mean_signed_signal_to_fill_bp=mean(slippage) if slippage else None)
    return report


if __name__=='__main__':
    def read(name):
        return json.loads((HERE/name).read_text())
    print(json.dumps(summary(read('queue.json'),read('shadow07.json'),datetime.now(timezone.utc)),ensure_ascii=False))
