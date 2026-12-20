"""Offline tests only. Does not open any Windows serial port or transmit UDP."""
import sys, csv, json, struct, tempfile, time, unittest, threading, http.client
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import monitor
from ports import Port,Binding,identify,same_device,kind_of
from record import Lab,Pairer,audit
from ubx import checksum,Decoder,GPS,PVT,VEL,POS,SIZE

def wire(k,p):
    body=k.to_bytes(2,'big')+struct.pack('<H',len(p))+bytes(p)
    return b'\xb5\x62'+body+checksum(body)

def epoch(n,unit='A',week=2449,flags=3,missing=None,fix=131):
    tow=199581000+n*200
    out=[]
    for k in (PVT,POS,VEL,GPS):
        if k==missing:continue
        p=bytearray(SIZE[k])
        struct.pack_into('<I',p,4 if k==POS else 0,tow)
        if k==PVT:
            p[20:24]=bytes([3,fix,0,18])
            struct.pack_into('<II',p,40,17,29)
        if k==GPS:
            struct.pack_into('<h',p,8,week)
            p[11]=flags
        if k==POS:
            struct.pack_into('<iii',p,8,-241819800+n+(400 if unit=='B' else 0),538576756,240575867)
        if k==VEL:struct.pack_into('<iiiI',p,4,5,8 if unit=='A' else -8,3,10)
        out.append(wire(k,p))
    return b''.join(out)

def virtual():
    return identify([Port('COM41','USB','u1','hub1'),Port('COM42','UART2','t1','hub1'),
       Port('COM43','UART1','a1','hub1'),Port('COM45','USB','u2','hub2'),
       Port('COM46','UART2','t2','hub2'),Port('COM47','UART1','a2','hub2')])

def transmit(ch,data,name='COM41'):
    def stream(_):
        for j in range(0,len(data),79):yield data[j:j+79]
    return monitor.capture(ch,Port(name,'USB','unit'),threading.Event(),stream)

class Check(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        monitor.STOP.clear()
    def tearDown(self):self.tmp.cleanup()
    def test_both_profiles_and_exact_frames(self):
        values=[]
        for mode in ['Static','Dynamic']:
            lab=Lab(self.root/mode,'A',mode,True)
            source=b''.join(epoch(i) for i in range(8))
            ch=lab.source['A']
            transmit(ch,source)
            result=lab.finish()
            self.assertEqual(ch.path.read_bytes(),source)
            self.assertEqual(result['matched'],8)
            self.assertTrue(result['receiver']['A']['aligned'])
            values.append(lab.history['A'][-1]['xyz'])
            with ch.path.with_suffix('.csv').open(encoding='utf-8-sig') as f:
                self.assertEqual(next(csv.DictReader(f))['profile'],mode)
        self.assertNotEqual(*values)
    def test_independent_pairing(self):
        for mode in ('Static','Dynamic'):
            lab=Lab(self.root/mode,'AB',mode,True)
            for i in range(12):
                for label in ('B','A'):
                    if i==0:
                        lab.source[label].start('COM41' if label=='A' else 'COM45')
                    if label=='B' and i==4:continue
                    g=monitor.Groups()
                    for key,p,b in Decoder().feed(epoch(i,label)):
                        lab.source[label].frame(key,b,g.add(key,p))
            summary=lab.finish()
            self.assertEqual((summary['matched'],summary['unmatched']),(11,1))
            for v in summary['receiver'].values():self.assertTrue(v['aligned'])
            packets=[json.loads(x) for x in (lab.folder/'epochs.jsonl').read_text().splitlines()]
            for q in packets:
                a,b=q['receivers'].values()
                self.assertEqual(a['t'],b['t'])
                self.assertEqual(a['vxyz'][1],.08)
                self.assertEqual(b['vxyz'][1],-.08)
                self.assertGreater(b['rawxyz'][0]-a['rawxyz'][0],3.99)
                self.assertNotEqual(q['itow_ms'],199581800)
    def test_no_cross_week_or_expired_match(self):
        j=Pairer('AB')
        self.assertIsNone(j.add('A',dict(t=1),0))
        self.assertIsNone(j.add('B',dict(t=604800001),.05))
        self.assertIsNone(j.add('A',dict(t=604800001),2))
        self.assertEqual(j.lost,2)
    def test_integrity_and_invalid_time(self):
        lab=Lab(self.root/'gaps','A','Static',True)
        ch=lab.source['A']
        transmit(ch,epoch(0)+epoch(1,flags=0)+epoch(2,missing=GPS)+epoch(3)+epoch(3)+
                 epoch(4,fix=0)+epoch(5)[:-1]+b'\xff')
        result=lab.finish()['receiver']['A']
        self.assertEqual(result['csv']['count'],3)
        self.assertEqual(result['invalid_time_groups'],1)
        self.assertEqual(result['duplicate_epochs'],1)
        self.assertEqual(result['bad_input_frames'],1)
        self.assertIsNone(lab.history['A'][-1]['xyz'])
        self.assertIsNone(lab.history['A'][-1]['vxyz'])
        self.assertTrue(result['aligned'])
        f=ch.path.with_suffix('.csv')
        f.write_bytes(f.read_bytes().replace(b'199581000',b'199581001'))
        self.assertFalse(audit(ch.path)['aligned'])
    def test_identity_and_renumber(self):
        a,t,u,b,_,_=virtual()
        bind=Binding(a)
        self.assertEqual(bind.options(virtual()),[a,t])
        self.assertFalse(bind.matches(b))
        self.assertFalse(bind.matches(Port('COM41','USB','u1','hub1','a2')))
        self.assertTrue(bind.matches(Port('COM16','USB','u1','hub1','a1')))
        self.assertFalse(bind.matches(u))
        self.assertTrue(same_device(a,t))
        self.assertFalse(same_device(a,b))
        self.assertEqual(kind_of('FTDIBUS\\VID_1546+PID_0508+X\\0000'),'UART2')
        self.assertFalse(Binding(Port('COM9','Other','x')).matches(Port('COM9','Other','y')))
    def test_unavailable_port_disconnect_and_stop(self):
        lab=Lab(self.root/'fallback','A','Static',True)
        stop=threading.Event()
        opened=[]
        def stream(name):
            opened.append(name)
            if len(opened)==1:raise OSError('busy')
            if len(opened)==2:
                yield epoch(0)
                raise OSError('lost')
            yield epoch(1)
            stop.set()
        monitor.acquire(lab.source['A'],Binding(virtual()[0]),stop,virtual,stream)
        result=lab.finish()
        self.assertEqual(opened,['COM41','COM42','COM41'])
        self.assertEqual(result['matched'],2)
        self.assertTrue(result['receiver']['A']['aligned'])
    def test_repeat_start_stop_http(self):
        for n in range(2):
            monitor.STOP.clear()
            gates=threading.Event()
            def reader(port):
                yield epoch(0)
                while not monitor.STOP.wait(.01):yield b''
            def started(url,lab):
                con=http.client.HTTPConnection(url.split('/')[2],timeout=3)
                for _ in range(40):
                    con.request('GET','/data')
                    packet=json.loads(con.getresponse().read())
                    if packet['pairs']:break
                    time.sleep(.02)
                self.assertEqual(packet['pairs'],1)
                con.request('POST','/stop')
                self.assertEqual(con.getresponse().status,403)
                con.request('POST','/stop',headers={'X-Session':packet['token']})
                self.assertEqual(con.getresponse().status,204)
                con.close()
            result=monitor.run('A','Static',{'A':Binding(virtual()[0])},virtual,reader,True,self.root,started)
            self.assertTrue(result['receiver']['A']['aligned'])
if __name__=='__main__':unittest.main(verbosity=2)
