"""Record complete, checksum-valid packets, then derive epochs from those exact bytes."""
import csv, time, json, socket, struct, threading
from collections import Counter, deque
from ubx import Decoder, LABEL, SIZE, nav_pair
from position import Session, stamp, vec, AXES, VEL, WEEK, HEAD, logrow, Filter, HOST

def batches(file):
    while block:=file.read(65536):yield block

class Groups:
    def __init__(self):
        self.groups={}
        self.bad=0
        self.expired=0
    def add(self,key,payload):
        if SIZE.get(key)!=len(payload):return
        tow=struct.unpack_from('<I',payload,4 if key==0x0113 else 0)[0]
        now=time.monotonic()
        for t,(start,_) in list(self.groups.items()):
            if now-start>1.5 or len(self.groups)>64:
                del self.groups[t]
                self.expired+=1
        group=self.groups.setdefault(tow,(now,{}))[1]
        group[key]=payload
        if len(group)!=4:return
        del self.groups[tow]
        p,v=nav_pair(group)
        if not p['time_valid'] or p['gps_week']>=10000:
            self.bad+=1
            return
        return stamp(p),p,v

def audit(path,breaks=()):
    """Reopen both files. Independent scan by week and TOW, split at physical reconnects."""
    counts=Counter(RAWX=0,SFRBX=0,TIMEGPS=0)
    full=[]
    corrupt=invalid=partial=0
    with path.open('rb') as f:
        for stop in [*breaks,path.stat().st_size]:
            d=Decoder()
            groups=Groups()
            while f.tell()<stop:
                for key,payload,_ in d.feed(f.read(min(65536,stop-f.tell()))):
                    counts[LABEL.get(key,f'{key:04X}')]+=1
                    triple=groups.add(key,payload)
                    if triple:full.append(triple[0])
            corrupt+=d.bad+int(bool(d.buf))
            invalid+=groups.bad
            partial+=len(groups.groups)+groups.expired
    with path.with_suffix('.csv').open(encoding='utf-8-sig') as f:
        rows=[int(r['gps_week'])*WEEK+int(r['itow_ms']) for r in csv.DictReader(f)]
    unique=list(dict.fromkeys(full))
    offsets=[x-y for x,y in zip(rows,unique)]
    steps=Counter(y-x for x,y in zip(rows,rows[1:]))
    typical=steps.most_common(1)[0][0] if steps else None
    jumps=[[x,y] for x,y in zip(rows,rows[1:]) if y-x!=typical]
    def span(ts):return dict(count=len(ts),first_gps_ms=ts[0] if ts else None,last_gps_ms=ts[-1] if ts else None)
    return dict(messages=dict(counts),ubx=span(full),csv=span(rows),invalid_time_groups=invalid,
                partial_groups=partial,duplicate_epochs=len(full)-len(unique),corrupt=corrupt,
                csv_only=sorted(set(rows)-set(full)),ubx_only=sorted(set(full)-set(rows)),
                interval_ms=typical,irregular_steps=jumps,
                max_abs_row_offset_ms=max(map(abs,offsets),default=None),
                aligned=bool(rows) and unique==rows and not corrupt)

class Pairer:
    """Strict, bounded GPS epoch join. Only complete epochs leave this stage."""
    def __init__(self,labels):
        self.labels=labels
        self.pending={}
        self.lost=0
        self.last=-1
    def expire(self,now,clear=False):
        for t,(since,_) in list(self.pending.items()):
            if clear or now-since>=1.5 or t<=self.last:
                del self.pending[t]
                self.lost+=1
    def add(self,label,row,now):
        self.expire(now)
        t=row['t']
        if t<=self.last:return
        pending=self.pending.setdefault(t,(now,{}))[1]
        pending[label]=row
        if all(k in pending for k in self.labels):
            del self.pending[t]
            self.last=t
            self.expire(now)
            return {k:pending[k] for k in self.labels}

def encode(data):
    return json.dumps(data,allow_nan=False,separators=(',',':')).encode()

class Lab:
    def __init__(self,folder,labels,mode,offline=False):
        self.folder,self.labels,self.mode,self.offline=folder,labels,mode,offline
        folder.mkdir(parents=True,exist_ok=False)
        self.guard=threading.RLock()
        self.join=Pairer(labels)
        self.history={i:deque(maxlen=3600) for i in labels}
        self.status={i:dict(message='Waiting for receiver',port='',online=False,last=None) for i in labels}
        self.events=folder/'events.jsonl'
        self.source={}
        self.n=self.errors=0
        self.latest=self.when=None
        self.port=53000 if len(labels)>1 else 53001
        self.sock=None if offline else socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.out=(folder/'epochs.jsonl').open('xb',buffering=0)
        self.source={i:Channel(self,i) for i in labels}
        self.event('-', 'Offline verification' if offline else 'Session opened')
    def event(self,i,message,port='',online=False):
        with self.guard:
            if i in self.status:
                self.status[i].update(message=message,port=port,online=online)
                if not online:
                    self.join.expire(time.monotonic(),True)
                    self.when=None
                    self.status[i]['last']=None
            with self.events.open('ab') as f:
                f.write(encode(dict(host_ms=time.time_ns()//1000000,receiver=i,port=port,message=message))+b'\n')
            print(i,port,message,flush=True)
    def send(self,port,data):
        if self.sock:
            try:self.sock.sendto(data,(HOST,port))
            except OSError:self.errors+=1
    def publish(self,i,row,p,v):
        with self.guard:
            now=time.monotonic()
            self.status[i].update(last=now,online=True)
            self.history[i].append(row)
            for j,msg in enumerate((p,v)):
                self.send((51001 if i=='A' else 52001)+j, encode(dict(msg,receiver_id=i,
                    host_sent_unix_ms=time.time_ns()//1000000,seq=row['n'])))
            matched=self.join.add(i,row,now)
            if not matched:return
            self.n+=1
            self.latest=matched
            self.when=now
            t=row['t']
            packet=encode(dict(session=self.folder.name,profile=self.mode,gps_week=t//WEEK,itow_ms=t%WEEK,
                time_valid=True,complete=all(r['pos_valid'] and r['vel_valid'] for r in matched.values()),
                receivers=matched))
            self.out.write(packet+b'\n')
            self.send(self.port,packet)
    def snapshot(self,cursors):
        with self.guard:
            now=time.monotonic()
            self.join.expire(now)
            def age(t):return round(now-t,3) if t is not None else None
            feeds={}
            for i in self.labels:
                st=self.status[i]
                feeds[i]=dict(message=st['message'],port=st['port'],age=age(st['last']),
                    rows=[r for r in self.history[i] if r['t']>cursors.get(i,0)],
                    rawx=self.source[i].counts['RAWX'],sfrbx=self.source[i].counts['SFRBX'])
            return dict(session=self.folder.name,profile=self.mode,receivers=feeds,pairs=self.n,
                        dropped=self.join.lost,pending=len(self.join.pending),age=age(self.when),
                        latest=self.latest if self.when is not None and now-self.when<=2.5 else None,
                        udp=None if self.offline else self.port,errors=self.errors)
    def finish(self):
        self.join.expire(time.monotonic(),True)
        if self.sock:self.sock.close()
        self.out.close()
        for ch in self.source.values():ch.close()
        checks={i:dict(audit(ch.path,ch.breaks),bad_input_frames=ch.bad,live_time_invalid=ch.invalid,
                      live_incomplete=ch.partial,segment_starts=ch.breaks,nonmonotonic=ch.skipped)
                for i,ch in self.source.items()}
        summary=dict(session=self.folder.name,profile=self.mode,offline=self.offline,matched=self.n,
            unmatched=self.join.lost,udp_errors=self.errors,receiver=checks)
        (self.folder/'audit.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
        return summary

class Channel:
    def __init__(self,lab,label):
        self.lab,self.i=lab,label
        self.path=lab.folder/(lab.folder.name+'_'+label+'.ubx')
        self.bin=self.path.open('xb',buffering=0)
        self.file=self.path.with_suffix('.csv').open('x',newline='',encoding='utf-8-sig')
        self.writer=csv.writer(self.file)
        self.writer.writerow(HEAD+['receiver_id','profile','session','port','v_acc_m','num_sv','ftow_ns','raw_valid','time_valid','fix_type','diff'])
        self.file.flush()
        self.session=Session(static=lab.mode=='Static')
        self.counts=Counter()
        self.breaks=[]
        self.intervals=deque(maxlen=32)
        self.bad=self.invalid=self.partial=self.skipped=0
        self.port=''
    def start(self,port):
        if self.bin.tell():
            self.breaks.append(self.bin.tell())
            self.session.kf=Filter(self.lab.mode=='Static')
        self.port=port
        self.lab.event(self.i,'Recording',port,True)
    def frame(self,key,raw,triple):
        if self.bin.write(raw)!=len(raw):raise OSError('Short UBX write')
        self.counts[LABEL.get(key,f'{key:04X}')]+=1
        if not triple:return
        t,p,v=triple
        if self.session.last is not None:
            if t<=self.session.last:
                self.skipped+=1
                return
            self.intervals.append(t-self.session.last)
        r=self.session.push(t,vec(p,AXES) if p['valid'] else None,vec(v,VEL) if v['valid'] else None,
            p['mode'],p['h_acc_m'],p['v_acc_m'],v['s_acc_mps'])
        r.update(receiver_id=self.i,port=self.port,gps_week=t//WEEK,itow_ms=t%WEEK,
                 time_valid=True,raw_valid=r['rawxyz'] is not None,fix_type=p['fix_type'],diff=p['diff'],
                 pos_valid=r['xyz'] is not None,vel_valid=r['vxyz'] is not None,
                 interval=Counter(self.intervals).most_common(1)[0][0] if self.intervals else 1000,
                 num_sv=p['num_sv'],v_acc_m=p['v_acc_m'],ftow_ns=p['ftow_ns'])
        self.writer.writerow(logrow(r)+[self.i,self.lab.mode,self.lab.folder.name,self.port,p['v_acc_m'],p['num_sv'],p['ftow_ns'],int(r['raw_valid']),1,p['fix_type'],int(p['diff'])])
        self.file.flush()
        self.lab.publish(self.i,r,p,v)
    def close(self):
        try:self.file.close()
        finally:self.bin.close()
