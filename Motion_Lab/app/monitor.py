"""One desktop process with one passive reader per receiver and a loopback web monitor."""
import ctypes, msvcrt, sys, threading, time, webbrowser, traceback, secrets
from pathlib import Path
from datetime import datetime
from urllib.parse import urlsplit,parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import closing
from record import Lab, Groups, encode, HOST
from ubx import Decoder, read_windows
from ports import choose,inventory

ROOT=Path(__file__).resolve().parent
STOP=threading.Event()
CLOSED=threading.Event()

def capture(ch,port,stop,reader=read_windows):
    """Buffer from the first frame. Commit only after proof of a full time-valid solution."""
    decoder,groups=Decoder(),Groups()
    held=[]
    active=False
    last=time.monotonic()
    try:
        with closing(reader(port.name)) as stream:
            while not stop.is_set():
                try:chunk=next(stream)
                except StopIteration:return 'Stream ended'
                except (ValueError,OSError) as err:return 'Serial read failed: '+str(err)
                for key,payload,frame in decoder.feed(chunk):
                    triple=groups.add(key,payload)
                    if triple:last=time.monotonic()
                    if not active:
                        held.append((key,frame,triple))
                        if len(held)>12000:return 'No valid four-message set'
                        if not triple:continue
                        ch.start(port.name)
                        active=True
                        for item in held:ch.frame(*item)
                        held.clear()
                    else:ch.frame(key,frame,triple)
                if time.monotonic()-last>4:
                    return 'Four NAV messages or valid GPS time missing for 4 s'
        return 'Stopped'
    finally:
        if active:
            ch.bad+=decoder.bad
            ch.invalid+=groups.bad
            ch.partial+=groups.expired+len(groups.groups)

def acquire(ch,binding,stop,scan=inventory,reader=read_windows):
    """Try alternatives from the same verified device, then rescan after a loss."""
    last_note=''
    while not stop.is_set():
        try:options=binding.options(scan())
        except OSError:options=[]
        if not options:
            note='Device missing. Reconnect the same unit, or restart to reselect.'
            if last_note!=note:ch.lab.event(ch.i,note)
            last_note=note
        for p in options:
            if stop.is_set():return
            try:
                if p not in binding.options(scan()):continue
            except OSError:continue
            reason=capture(ch,p,stop,reader)
            if stop.is_set():return
            message=p.name+' / '+reason
            if last_note!=message or ch.lab.status[ch.i]['online']:
                ch.lab.event(ch.i,message+' / checking alternatives',p.name)
            last_note=message
        stop.wait(1.5)

def http_server(lab,stop,port):
    assets={'/':('dashboard.html','text/html'),'/live.css':('live.css','text/css'),'/live.js':('live.js','application/javascript')}
    token=secrets.token_hex(24)
    class View(BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def allowed(self):
            return self.headers.get('Host')==f'{HOST}:{self.server.server_port}'
        def do_POST(self):
            if not self.allowed() or self.path!='/stop' or self.headers.get('X-Session')!=token:
                return self.send_error(403)
            self.send_response(204)
            self.end_headers()
            stop.set()
        def do_GET(self):
            if not self.allowed():return self.send_error(403)
            request=urlsplit(self.path)
            if request.path in assets:
                path,mime=assets[request.path]
                body=(ROOT/path).read_bytes()
            elif request.path=='/data':
                args=parse_qs(request.query)
                cursors={k:int(v[0]) for k,v in args.items() if k in lab.labels and v[0].isdigit() and len(v[0])<15}
                body=encode(dict(lab.snapshot(cursors),token=token))
                mime='application/json'
            else:return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type',mime+'; charset=utf-8')
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.end_headers()
            try:self.wfile.write(body)
            except OSError:pass
    return ThreadingHTTPServer((HOST,port),View)

def close_handler():
    # Windows sends CTRL_CLOSE_EVENT before tearing down the console.
    @ctypes.WINFUNCTYPE(ctypes.c_int,ctypes.c_uint)
    def callback(event):
        if event in (0,1,2,5,6):
            STOP.set()
            if event>=2:CLOSED.wait(4.3)
            return 1
        return 0
    if not ctypes.windll.kernel32.SetConsoleCtrlHandler(callback,1):raise ctypes.WinError()
    return callback

def run(labels,mode,bindings,scan=inventory,reader=read_windows,offline=False,where=None,started=None):
    folder=(where or ROOT.parent/'runs')/datetime.now().strftime(('%Y%m%d_%H%M%S_%f_')+mode)
    lab=Lab(folder,labels,mode,offline)
    print('Output:',folder)
    errors=[]
    def worker(i):
        try:acquire(lab.source[i],bindings[i],STOP,scan,reader)
        except Exception:
            errors.append(traceback.format_exc())
            STOP.set()
    server=None
    readers=[]
    try:
        server=http_server(lab,STOP,0 if offline else 8765 if len(labels)==1 else 8766)
        threading.Thread(target=server.serve_forever,kwargs={'poll_interval':0.1},daemon=True).start()
        for i in labels:
            th=threading.Thread(target=worker,args=(i,))
            th.start()
            readers.append(th)
        url=f'http://{HOST}:{server.server_port}/'
        print('Open',url,'| Press S or Ctrl+C here, or Stop recording in the dashboard.',flush=True)
        if started:started(url,lab)
        elif not offline:webbrowser.open(url)
        while not STOP.wait(.1):
            if not offline and sys.stdin.isatty() and msvcrt.kbhit() and msvcrt.getwch().lower() in ('s','q'):STOP.set()
    finally:
        STOP.set()
        for th in readers:th.join()
        if server:
            server.shutdown()
            server.server_close()
        result=lab.finish()
        for label,info in result['receiver'].items():
            print(label,'rows:',info['csv']['count'],'| UBX / CSV:', 'aligned' if info['aligned'] else 'check audit.json',
                  '| RAWX:',info['messages']['RAWX'],'| SFRBX:',info['messages']['SFRBX'])
        print('Output packets:',result['matched'],'| Unmatched:',result['unmatched'],'| See audit.json')
    if errors:raise RuntimeError('\n'.join(errors))
    return result

def main():
    import argparse
    parser=argparse.ArgumentParser(description='Windows GNSS capture')
    choice=parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--single',action='store_true')
    choice.add_argument('--dual',action='store_true')
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    variant='Dual' if args.dual else 'Single'
    labels='A' if variant=='Single' else 'AB'
    print('Motion Lab /',variant,'receiver / Windows USB')
    if args.check:
        for f in ['dashboard.html','live.js','live.css']:assert (ROOT/f).is_file()
        print('Offline launch check OK')
        return
    print('1   Static    Fixed antenna\n2   Dynamic   Moving antenna\nQ   Quit')
    option=''
    while option not in ('1','2','Q'):option=input('Select a mode: ').strip().upper()
    if option=='Q':return
    bindings=choose(labels)
    handle=close_handler()
    try:run(labels,'Static' if option=='1' else 'Dynamic',bindings)
    finally:
        CLOSED.set()
        ctypes.windll.kernel32.SetConsoleCtrlHandler(handle,0)

if __name__=='__main__':
    try:main()
    except (EOFError,KeyboardInterrupt):print('Cancelled.')
    except Exception as ex:
        print('Motion Lab stopped.',ex)
        sys.exit(1)
