(()=>{
const root=document.getElementById("multiMarket");if(!root)return;
const sel=root.querySelector("select"),status=root.querySelector("[data-status]"),price=root.querySelector("[data-price]"),metrics=root.querySelector("[data-metrics]"),body=root.querySelector("tbody");
const venues=["OKX","Bitget","Bybit"];let socket,token=0,snapshot=null,stamp=0,active=0,started=0,lastPing=0,liveTrades=new Map(),tradeText=null,lastTradeAt=0,blocked=false;
const fmt=(x,n=2)=>x!==null&&x!==undefined&&x!==""&&Number.isFinite(Number(x))?Number(x).toLocaleString("en-US",{maximumFractionDigits:n}):"—";
const text=(el,v)=>el.textContent=v;
function line(parent,vals){const tr=document.createElement("tr");for(const v of vals){const td=document.createElement("td");td.textContent=v;tr.append(td)}parent.append(tr)}
function metric(n,v){const d=document.createElement("div");d.className="metric";const l=document.createElement("small");l.textContent=n;const b=document.createElement("b");b.textContent=v;d.append(l,b);metrics.append(d);return b}
function render(){const a=snapshot?.assets?.[sel.value],v=a?.venues?.[a.selected],t=v?.ticker,c=v?.cvd,age=snapshot?Date.now()-snapshot.generated_at:Infinity;metrics.replaceChildren();body.replaceChildren();
text(status,a?"云端快照 "+new Date(snapshot.generated_at).toLocaleString()+" · "+a.selected+" · "+a.status+" · "+Object.entries(a.venues).map(([e,d])=>e+":"+d.status).join(" / ")+(age>900000?" · 已过期，仅历史参考":"")+(Object.keys(v?.errors||{}).length?" · 缺失："+Object.keys(v.errors).join(", "):""):"暂无有效云端快照");
status.className=age>900000||a?.status!=="complete"?"warn":"muted";
for(const [n,x] of [["快照标记价格",fmt(t?.mark)],["资金费率",t?.funding!=null?fmt(t.funding*100,6)+"%":"—"],["OI（标的数量）",fmt(t?.oi)],["24h涨跌幅",t?.change_pct!=null?fmt(t.change_pct)+"%":"—"],["近"+(c?.count??"—")+"笔成交差（"+(c?.unit??"—")+"）",fmt(c?.delta,4)],["成交样本范围",c?new Date(c.from).toLocaleTimeString()+"–"+new Date(c.to).toLocaleTimeString():"—"]])metric(n,x);
tradeText=metric("实时成交差（本连接最近60秒）","等待逐笔成交");showTrades();
for(const i of ["1m","5m","15m","1h","4h","1d"]){const f=v?.timeframes?.[i];line(body,[i,f?new Date(f.close_time).toLocaleString():"—",...["close","ema21","ema55","ema144","rsi14","macd_hist","adx14","atr14","bb_upper","bb_lower","volume_ratio","support20","resistance20"].map(k=>fmt(f?.[k],4))])}
}
async function pull(){try{const r=await fetch("./multi-market.json?t="+Date.now(),{cache:"no-store",signal:AbortSignal.timeout(12000)});if(!r.ok)throw Error("HTTP "+r.status);const j=await r.json();if(j.schema!==2||!Number.isFinite(j.generated_at)||!j.assets)throw Error("格式异常");snapshot=j;render()}catch(e){render();status.textContent+=" · 更新失败："+e.message}}
function showTrades(){if(!tradeText)return;const now=Date.now();for(const [k,x] of liveTrades)if(now-x.t>60000)liveTrades.delete(k);const a=[...liveTrades.values()];text(tradeText,blocked?"连接或成交流中断，等待重新累计":a.length&&now-lastTradeAt<60000?venues[active]+" "+fmt(a.reduce((s,x)=>s+x.q,0),4)+" "+(active===0?"张":"标的")+" · "+a.length+"笔（非完整历史）":"等待逐笔成交")}
function connect(index=0){const id=++token;active=index;stamp=0;started=Date.now();lastPing=started;liveTrades.clear();lastTradeAt=0;blocked=false;showTrades();if(socket)socket.close();const s=sel.value,inst=s.replace("USDT","-USDT-SWAP"),e=venues[index];text(price,"连接 "+e+" 实时行情…");
const urls=["wss://ws.okx.com:8443/ws/v5/public","wss://ws.bitget.com/v2/ws/public","wss://stream.bybit.com/v5/public/linear"];
try{socket=new WebSocket(urls[index])}catch{schedule(id);return}
socket.onopen=()=>{if(id!==token)return;const args=index===0?[{channel:"tickers",instId:inst},{channel:"trades",instId:inst}]:index===1?[{instType:"USDT-FUTURES",channel:"ticker",instId:s},{instType:"USDT-FUTURES",channel:"trade",instId:s}]:["tickers."+s,"publicTrade."+s];socket.send(JSON.stringify({op:"subscribe",args}))};
socket.onmessage=ev=>{if(id!==token||ev.data==="pong")return;try{const j=JSON.parse(ev.data),channel=j.arg?.channel||j.topic||"",rows=Array.isArray(j.data)?j.data:j.data?[j.data]:[];for(const x of rows){
const sym=x.instId||x.symbol||x.s||j.arg?.instId||j.topic?.split(".").at(-1);if(sym!==s&&sym!==inst)continue;
if(channel==="tickers"||channel==="ticker"||channel.startsWith("tickers.")){const t=Number(x.ts??j.ts),v=Number(x.last??x.lastPr??x.lastPrice);if(Number.isFinite(v)&&v>0&&Number.isFinite(t)&&Math.abs(Date.now()-t)<15000){stamp=t;text(price,fmt(v,4)+" USDT · "+e+" 实时成交价");}}
else if(channel==="trades"||channel==="trade"||channel.startsWith("publicTrade.")){const t=Number(x.ts??x.T),q=Number(x.sz??x.size??x.v),side=String(x.side??x.S).toLowerCase(),key=x.tradeId??x.i;if(key!=null&&Number.isFinite(q)&&q>0&&Number.isFinite(t)&&Math.abs(Date.now()-t)<60000&&["buy","sell"].includes(side)){liveTrades.set(String(key),{t,q:side==="buy"?q:-q});lastTradeAt=Date.now();showTrades();}}
}}catch{}};
socket.onerror=()=>schedule(id);socket.onclose=()=>schedule(id);}
function schedule(id){if(id!==token)return;const next=(active+1)%venues.length;++token;blocked=true;showTrades();text(price,venues[active]+" 数据断开 · 正在切换");if(socket)socket.close();const guard=token;setTimeout(()=>{if(guard===token)connect(next)},1500)}
sel.onchange=()=>{render();connect()};root.querySelector("button").onclick=()=>{pull();connect()};render();pull();connect();
setInterval(()=>{if(blocked)return;const now=Date.now();if(now-(stamp||started)>15000){schedule(token);return}if(socket?.readyState===1&&now-lastPing>20000){try{socket.send(active===2?JSON.stringify({op:"ping"}):"ping");lastPing=now}catch{schedule(token)}}showTrades()},3000);
setInterval(()=>{if(!document.hidden)pull()},300000);
})();