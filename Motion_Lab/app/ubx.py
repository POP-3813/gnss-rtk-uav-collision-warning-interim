"""Passive UBX I/O. No commands sent to the receiver."""
import ctypes, os, re, struct
PVT, POS, VEL, GPS = 0x0107, 0x0113, 0x0111, 0x0120
SIZE = {PVT: 92, POS: 28, VEL: 20, GPS: 16}
LABEL = {PVT:"PVT", POS:"HPPOSECEF", VEL:"VELECEF", GPS:"TIMEGPS",
         0x0215:"RAWX", 0x0213:"SFRBX", 0x0136:"COV"}


def read_windows(name):
    """Open an exclusive COM handle in 115200 8N1 mode. Short reads and timeouts."""
    if os.name != 'nt' or not re.fullmatch(r'COM[1-9]\d*', name):
        raise ValueError("Use Windows and a Windows COM device")
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    def api(fn, args, result=w.BOOL):
        f = getattr(k, fn)
        f.argtypes, f.restype = args, result
        return f
    def check(ok):
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
    H, D, P = w.HANDLE, w.DWORD, ctypes.c_void_p
    create = api('CreateFileW', [w.LPCWSTR,D,D,P,D,D,H], H)
    close = api('CloseHandle', [H])
    getcfg = api('GetCommState', [H,P])
    setcfg = api('SetCommState', [H,P])
    sett = api('SetCommTimeouts',[H,P])
    read = api('ReadFile', [H,P,D,ctypes.POINTER(D),P])
    handle = create('\\\\.\\'+name, 0xC0000000, 0, None, 3, 0, None)
    check(handle != ctypes.c_void_p(-1).value)
    try:
        # Windows DCB: preserve driver-specific control characters.
        dcb = ctypes.create_string_buffer(28)
        struct.pack_into('<I',dcb,0,28)
        check(getcfg(handle,dcb))
        struct.pack_into('<II',dcb,4,115200,1)  # fBinary, no flow control
        struct.pack_into('BBB',dcb,18,8,0,0)  # 8N1
        check(setcfg(handle,dcb))
        timeout = (D*5)(0xffffffff,0xffffffff,50,0,0)
        check(sett(handle,timeout))
        buf = ctypes.create_string_buffer(8192)
        size = D()
        while True:
            check(read(handle,buf,len(buf),ctypes.byref(size),None))
            yield buf.raw[:size.value]
    finally:
        close(handle)


def checksum(data):
    a = b = 0
    for c in data:
        a = (a+c) & 255
        b = (b+a) & 255
    return bytes((a,b))


class Decoder:
    def __init__(self):
        self.buf = bytearray()
        self.bad = 0

    def feed(self, data):
        self.buf.extend(data)
        b = self.buf
        while True:
            start = b.find(b'\xb5\x62')
            if start == -1:
                if len(b)>1:
                    del b[:-1]
                return
            del b[:start]
            if len(b)<6:
                return
            n = int.from_bytes(b[4:6],'little')
            if n>8192:
                del b[:1]
                self.bad += 1
                continue
            if len(b)<n+8:
                return
            if checksum(b[2:6+n]) != b[6+n:8+n]:
                self.bad += 1
                del b[:1]
                continue
            frame = bytes(b[:n+8])
            del b[:n+8]
            yield int.from_bytes(frame[2:4],'big'), frame[6:-2], frame


def nav_pair(group):
    p, h, v, t = (group[key] for key in (PVT,POS,VEL,GPS))
    tow, frac, week = struct.unpack_from('<Iih',t)
    time_ok = (t[11]&3)==3 and 0<=tow<604800000 and week>0
    status = p[21]
    fixed_code = status >> 6
    ok = bool(status&1) and p[20]==3
    mode = ('INVALID' if not ok else 'FIXED' if fixed_code==2 else
            'FLOAT' if fixed_code==1 else 'DGNSS' if status&2 else 'SINGLE')
    meta = dict(gps_week=week if time_ok else None, itow_ms=tow,
                time_valid=time_ok, ftow_ns=frac if time_ok else None,
                fix_type=p[20], mode=mode, num_sv=p[23], diff=bool(status&2))
    xyz = struct.unpack_from('<iiibbb',h,8)
    pos_ok = ok and time_ok and not (h[23]&1)
    pos = dict(meta, kind='position', source='UBX-NAV-HPPOSECEF', valid=bool(pos_ok),
               h_acc_m=struct.unpack_from('<I',p,40)[0]/1000 if pos_ok else None,
               v_acc_m=struct.unpack_from('<I',p,44)[0]/1000 if pos_ok else None,
               p_acc_m=struct.unpack_from('<I',h,24)[0]/10000 if pos_ok else None)
    for i,axis in enumerate('xyz'):
        pos[axis+'_m'] = (xyz[i]*100+xyz[i+3])/10000 if pos_ok else None
    vx,vy,vz,acc = struct.unpack_from('<iiiI',v,4)
    vel_ok = ok and time_ok and acc != 0xffffffff
    vel = dict(meta, kind='velocity', source='UBX-NAV-VELECEF', valid=vel_ok,
               vx_mps=vx/100 if vel_ok else None, vy_mps=vy/100 if vel_ok else None,
               vz_mps=vz/100 if vel_ok else None, s_acc_mps=acc/100 if vel_ok else None)
    return pos,vel
