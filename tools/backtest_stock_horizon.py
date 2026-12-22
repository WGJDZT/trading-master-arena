"""本地、只读、同一入场样本的持有期对照。运行 python -B tools/backtest_stock_horizon.py。"""
from collections import defaultdict, Counter
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from statistics import mean
import sys
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from arena import config, clock, minute_archive, databank
from arena.account import charges, money
from arena.strategies import make
from arena.strategies.stock_horizon import short_exit, swing_exit

KIND = dict(dragon='dragon_board', tail='tail_overnight', gap='gap_momentum',
            reverse='limit_down_bounce', **{'break':'momentum_break'},
            low='low_dig', trend='trend_t')
P = {k:make(v).params.copy() for k,v in KIND.items()}
END, SPLIT = '2026-12-18', '2026-10-12'


def candidates(b, i):
    # 用信号日收盘可知的价格和成交量筛选同类形态，不能复现真实盘中委托簿。
    row, prev = b[i], b[i-1][1]
    op, px, high, low, vol = row
    if min(op, px, low, vol, prev) <= 0 or high > prev*1.105 or low < prev*.895:
        return
    recent = b[i-20:i]
    closes = [bar[1] for bar in recent]
    ma10, ma20 = sum(closes[-10:])/10, sum(closes)/20
    change, gap = px / prev, op / prev
    if 1.07 <= change <= 1.1005:
        yield 'dragon', change + px/high
    if px > op and px >= (high+low)/2:
        yield 'tail', px / ((high+low)/2)
    if 1.02 <= gap <= 1.10 and px >= op*.995:
        yield 'gap', gap + px/op
    if (px <= b[i-3][1]*.93 or low <= prev*.902) and px >= low*1.006 and px > prev*.9054:
        yield 'reverse', px/low - px/b[i-3][1]*.25
    if (1.03 <= change <= 1.10 and px >= max(x[2] for x in recent)*.998 and
            vol >= sum(r[4] for r in recent[-5:])*1.1/5):
        yield 'break', change+px/high
    if px > ma10 and px >= op:
        yield 'trend', px/ma10
    pct = (px-min(closes))/max(1,max(closes)-min(closes))
    if pct <= .35 and min(abs(px/ma10-1),abs(px/ma20-1)) <= .006:
        yield 'low', -pct


def old(kind, m, q, cost, p):
    last = q.last
    if kind == 'dragon':
        return m >= 590 or last*10000 <= cost*(10000+p['stop_bp'])
    if last <= cost*(10000-p['stop_bp'])//10000:
        return True
    if kind == 'trend':
        return False
    if last >= cost*(10000+p['target_bp'])//10000:
        return True
    if kind == 'low':
        return False
    if kind == 'break' and last < q.vwap*985//1000:
        return True
    if kind == 'tail' and m >= 585 and last > cost:
        return True
    return m >= (690 if kind == 'reverse' else 680)


def model(k, variant, age, m, q, cost, peak, closes, alt):
    p = P[k]
    if not variant:
        return old(k, m, q, cost, p)
    if k in ('trend','low'):
        return old(k, m, q, cost, p) or swing_exit(k, age, m, q.last, cost, closes, alt)
    return short_exit(k, age, m, q, cost, peak, p)


def replay(k, b, i, alt, variant, window, morning):
    # 在前一日选定，买于次日开盘。以下两帧是开盘和尾盘近似值。
    # 在第一次评估中不使用当日最高最低、收盘或成交量。
    entry = b[i][0]
    qty = 300000 // entry * 100
    if not qty:
        return None
    outlay = money(entry,qty)
    outlay += sum(charges("买入",outlay))
    cost = outlay*10//qty
    peak = max(entry,b[i][1])
    for age in range(1,window+1):
        j = i+age
        op, close, high, low, volume = b[j]
        prev = b[j-1][1]
        if not volume or min(op,close,low,prev)<=0 or high>prev*1.105 or low<prev*.895:
            return None
        for m,px,top in ((morning,op,op),(895,close,high)):
            peak=max(peak,px)
            if px <= (prev*9+50)//100*10:
                continue
            q=SimpleNamespace(last=px,prev=prev,opening=op,high=top,vwap=op if m==morning else (high+low+2*close)//4)
            closes = [x[1] for x in b[j-11:j]] if k in ('low','trend') else ()
            if model(k,variant,age,m,q,cost,peak,closes,alt[j]):
                received=money(px,qty)
                return ((received-sum(charges("卖出",received)))/outlay-1)*100, age, 0
    # 观察结束仍未出场，按期末估值扣预估卖出费，不能记为真实平仓。
    value=money(b[i+window][1],qty)
    return ((value-sum(charges("卖出",value)))/outlay-1)*100,window,1


def load():
    with closing(databank.connect(read_only=True)) as db:
        db.execute("BEGIN")
        rows=db.execute("SELECT day,code,open,close,high,low,volume FROM bars WHERE day<=? "
                        "ORDER BY day,code",(END,))
        by_day=defaultdict(dict)
        for day,code,*values in rows:
            if config.is_main_board(code) and all(isinstance(v,int) and v>0 for v in values):
                by_day[day][code]=tuple(values)
    days=sorted(d for d,v in by_day.items() if len(v)>=500)
    bars={code:[by_day[d].get(code) for d in days] for code in set().union(*(by_day[d] for d in days))}
    return days,bars


def study(days,bars,morning):
    print("以开盘价近似上午到期价" if morning==780 else "到期延至尾盘评估")
    print("日线",len(days),days[0],days[-1],len(bars))
    selected=defaultdict(list)
    for code,seq in bars.items():
        for i in range(20,len(days)-1):
            if None in seq[i-20:i+1]:
                continue
            for key,score in candidates(seq,i):
                selected[i,key].append((score,code))
    alt=[len(selected[i,'low'])>1 for i in range(len(days))]
    for k in KIND:
        data=defaultdict(list)
        skipped=Counter()
        window=dict(dragon=5,gap=3,reverse=3,tail=1,low=25,trend=35).get(k,5)
        for i in range(21,len(days)-window):
            if days[i]<SPLIT<=days[i+window]:
                continue
            part='前段' if days[i]<SPLIT else '后段'
            for _,code in sorted(selected[i-1,k],reverse=True)[:5]:
                seq=bars[code]
                if (None in seq[i:i+window+1] or seq[i][0]>=(seq[i-1][1]*11+50)//100*10 or
                        not .895<=seq[i][0]/seq[i-1][1]<=1.105):
                    skipped[part]+=1
                    continue
                a=replay(k,seq,i,alt,False,window,morning)
                b=replay(k,seq,i,alt,True,window,morning)
                if not a or not b:
                    skipped[part]+=1
                    continue
                data[part].append((a,b))
        for part,rows in data.items():
            print(k,part,len(rows),skipped[part],sum(a!=b for a,b in rows),
                  ' | '.join(f'{mean(r[0] for r in ar):+.3f}% {100*mean(r[0]>0 for r in ar):.1f}% '
                  f'{mean(r[1] for r in ar):.2f}d {sum(r[2] for r in ar)}未结 '
                  f'P10 {sorted(r[0] for r in ar)[len(ar)//10]:+.2f}%' for ar in zip(*rows)))


def actual():
    # 以真实首笔成交为起点，次日交易分钟只观察至卖出信号，均价使用已观测分钟算术平均。
    # 无买一/委托队列，所有输出仅为退出时刻对照。
    orders = defaultdict(Counter)
    for k in KIND:
        file=ROOT/'账本备份'/'2026-12-21'/(k+'.sqlite3')
        with closing(sqlite3.connect(file.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            positions=db.execute("SELECT code,qty,amount+fee+stamp+impact FROM fills WHERE "
                                 "side='买入' AND day='2026-12-18' ORDER BY id").fetchall()
            for code,qty,cash in positions:
                tape=minute_archive.load(code,'2026-12-21')
                before=minute_archive.load(code,'2026-12-18')
                if not tape['prev'] or not tape['points']:
                    print(k,code,'缺行情')
                    continue
                cost=cash*10//qty
                times=[]
                for dynamic in (False,True):
                    opening=tape['points'][0][1]
                    peak=before['points'][-1][1] if before['points'] else cost
                    high=total=count=0
                    for m,px in tape['points']:
                        if m>=900 or not clock.session(m):
                            continue
                        high=max(high,px)
                        total+=px
                        count+=1
                        peak=max(peak,px)
                        if px<=(tape['prev']*9+50)//100*10:
                            continue
                        q=SimpleNamespace(last=px,prev=tape['prev'],opening=opening,high=high,vwap=total//count)
                        if model(k,dynamic,1,m,q,cost,peak,[],False):
                            times.append(f'{m//60:02}:{m%60:02}')
                            break
                    else:
                        times.append('未清仓')
                orders[k][tuple(times)]+=1
    print('12/18真实买入，12/21分钟退出对照',dict(orders))


if __name__ == '__main__':
    data=load()
    for morning in (780,570):
        study(*data,morning)
    actual()
