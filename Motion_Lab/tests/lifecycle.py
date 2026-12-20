"""Simulate Windows shutdown events and exercise packet delivery only on private test ports."""
from check import Path, unittest, tempfile, threading, time, json, Lab, transmit, Binding, virtual, monitor, epoch, GPS
import socket, ctypes
class Life(unittest.TestCase):
    def test_loopback(self):
        with tempfile.TemporaryDirectory() as base, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as listener:
            listener.bind(('127.0.0.1',0))
            listener.settimeout(2)
            sent=[]
            class Redirect:
                def __init__(self):self.s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
                def sendto(self,data,addr):
                    sent.append(addr)
                    self.s.sendto(data,listener.getsockname())
                def close(self):self.s.close()
            for labels in ('A','AB'):
                sent.clear()
                lab=Lab(Path(base)/labels,labels,'Dynamic',True)
                lab.sock=Redirect()
                for i in labels:transmit(lab.source[i],epoch(1,i),i)
                lab.finish()
                received=[json.loads(listener.recv(16384)) for dest in sent]
                ports=[51001,51002,53001] if labels=='A' else [51001,51002,52001,52002,53000]
                self.assertEqual(sent,[('127.0.0.1',p) for p in ports])
                self.assertEqual(list(received[-1]['receivers']),list(labels))
                self.assertTrue(received[-1]['complete'])
                self.assertEqual(received[-1]['itow_ms'],199581200)
    def test_closing(self):
        with tempfile.TemporaryDirectory() as base:
            for code in (0,2):
                monitor.STOP.clear()
                monitor.CLOSED.clear()
                callback=monitor.close_handler()
                def reader(port):
                    yield epoch(0)
                    while not monitor.STOP.wait(.01):yield b''
                def ready(url,lab):
                    for _ in range(50):
                        if lab.n:break
                        time.sleep(.01)
                    threading.Thread(target=callback,args=(code,)).start()
                try:
                    result=monitor.run('A','Static',{'A':Binding(virtual()[0])},virtual,reader,True,Path(base),ready)
                finally:
                    monitor.CLOSED.set()
                    ctypes.windll.kernel32.SetConsoleCtrlHandler(callback,0)
                self.assertTrue(result['receiver']['A']['aligned'])
    def test_wrong_stream(self):
        with tempfile.TemporaryDirectory() as base:
            lab=Lab(Path(base)/'backup','A','Static',True)
            stop=threading.Event()
            def stream(name):
                if name=='COM41':yield epoch(1,missing=GPS)
                else:
                    yield epoch(2)
                    stop.set()
            monitor.acquire(lab.source['A'],Binding(virtual()[0]),stop,virtual,stream)
            result=lab.finish()
            self.assertTrue(result['receiver']['A']['aligned'])
            self.assertEqual(lab.source['A'].path.read_bytes(),epoch(2))
if __name__=='__main__':unittest.main(verbosity=2)
