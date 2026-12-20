"""Position-only filters and ECEF transformations."""
import math,time
import numpy as np
HOST='127.0.0.1'
WEEK = 604800000
AXES = ('x_m','y_m','z_m')
VEL = ('vx_mps','vy_mps','vz_mps')
MODES = {'FIXED','FLOAT','DGNSS','SINGLE','UNKNOWN','INVALID'}
def number(v):
    if v is None or v=='':return None
    x=float(v)
    return x if math.isfinite(x) else None
def vec(r,keys):
    x=[number(r.get(k)) for k in keys]
    return None if None in x else np.array(x,dtype=np.float64)
def xyz_ok(x):
    return x is not None and 6e6<np.linalg.norm(x)<7e6
def stamp(r):
    w,t=int(r['gps_week']),int(r['itow_ms'])
    if not (0<w<10000 and 0<=t<WEEK):raise ValueError('Bad GPS time')
    return w*WEEK+t
def rotation(x):
    """Rows are local east, north, up in ECEF. WGS84 geodetic latitude."""
    X,Y,Z=x
    lon=math.atan2(Y,X)
    e2=6.6943799901413165e-3
    lat=math.atan2(Z,math.hypot(X,Y)*(1-e2))
    for i in range(6):
        n=6378137/math.sqrt(1-e2*math.sin(lat)**2)
        lat=math.atan2(Z+e2*n*math.sin(lat),math.hypot(X,Y))
    a,b,c,d=math.sin(lat),math.cos(lat),math.sin(lon),math.cos(lon)
    return np.array([[-c,d,0],[-a*d,-a*c,b],[b*d,b*c,a]])
def arr(v,dec=5):
    return None if v is None else np.round(v,dec).tolist()

class Filter:
    """Causal position-only baseline. Receiver velocity is never used in the update."""
    def __init__(self,static=False):
        self.static=static
        self.x=None
        self.last=None
        self.used=None
        self.rejected=0
    def update(self,t,z,mode,hacc,vacc):
        if z is None or mode not in ('FIXED','FLOAT'):
            return None,'NO_UPDATE'
        # Approximate, conservative starting values for this experiment only.
        h,v=(0.015,0.025) if mode=='FIXED' else (0.35,0.7)
        h=max(h,hacc or 0)
        v=max(v,vacc or 0)
        R=np.diag([h*h,h*h,v*v])
        if self.x is None or t-self.used>2500 or self.rejected>=2:
            if mode!='FIXED':
                return None,'WAIT_FIXED'
            reason='INIT' if self.x is None else 'RESET'
            self.x=np.r_[z,[0.,0.,0.]]
            self.P=np.diag([h*h,h*h,v*v,4.,4.,4.])
            self.last=self.used=t
            self.rejected=0
            return z.copy(),reason
        dt=(t-self.last)*0.001
        if dt<=0:return None,'OUT_OF_ORDER'
        I=np.eye(3)
        F=np.eye(6)
        Q=np.zeros((6,6))
        if self.static:
            Q[:3,:3]=np.diag([0.0015**2,0.0015**2,0.003**2])*dt
        else:
            F[:3,3:]=I*dt
            S=np.diag([0.5,0.5,0.3])
            Q=np.block([[dt**3/3*S,dt**2/2*S],[dt**2/2*S,dt*S]])
        self.x=F@self.x
        self.P=F@self.P@F.T+Q
        self.last=t
        y=z-self.x[:3]
        W=self.P[:3,:3]+R
        score=float(y@np.linalg.solve(W,y))
        if score>16.27:
            self.rejected+=1
            return None,'REJECTED'
        K=np.linalg.solve(W,self.P[:3,:]).T
        self.x+=K@y
        A=np.eye(6)
        A[:,:3]-=K
        self.P=A@self.P@A.T+K@R@K.T
        self.used=t
        self.rejected=0
        return self.x[:3].copy(),'UPDATED'

class Session:
    def __init__(self,static=False,external=False):
        self.kf=Filter(static)
        self.external=external
        self.o=None
        self.last=None
        self.begin=None
        self.n=0
        self.fixed=0
        self.gaps=0
    def push(self,t,z,v,mode,h=None,a=None,sa=None,external_xyz=None,rmc=None):
        if self.last is not None and t<=self.last:return
        if self.last is None:self.begin=t
        elif t-self.last>1500:self.gaps+=1
        self.last=t
        self.n+=1
        if mode=='FIXED':self.fixed+=1
        if not xyz_ok(z):z=None
        if self.o is None:
            initial=z if z is not None else external_xyz
            if xyz_ok(initial):
                self.o=initial.copy()
                self.T=rotation(self.o)
        raw=self.T@(z-self.o) if z is not None else None
        if self.external:
            ok=xyz_ok(external_xyz)
            f=self.T@(external_xyz-self.o) if ok else None
            label='EXTERNAL' if ok else 'UNAVAILABLE'
        else:
            f,label=self.kf.update(t,raw,mode,h,a)
        loc_v=self.T@v if v is not None and self.o is not None else None
        fx=self.o+self.T.T@f if f is not None else None
        speed=float(np.linalg.norm(loc_v[:2])) if loc_v is not None else rmc
        delta=float(np.linalg.norm(f[:2]-raw[:2])) if f is not None and raw is not None else None
        return dict(t=int(t),raw=arr(raw),pos=arr(f),vel=arr(loc_v),mode=mode,kf=label,
                    speed=round(speed,5) if speed is not None else None,
                    delta=round(delta,5) if delta is not None else None,sa=sa,ha=h,
                    xyz=arr(fx),vxyz=arr(v),rawxyz=arr(z),n=self.n,fixed=self.fixed,gaps=self.gaps)

HEAD='gps_week itow_ms mode kf_status pos_valid vel_valid raw_x_m raw_y_m raw_z_m x_m y_m z_m vx_mps vy_mps vz_mps east_m north_m up_m ve_mps vn_mps vu_mps horizontal_mps adjustment_m hacc_m sacc_mps host_rx_unix_ms'.split()
def logrow(r):
    b=[None]*3
    return [r['t']//WEEK,r['t']%WEEK,r['mode'],r['kf'],int(r['pos'] is not None),int(r['vxyz'] is not None),
            *(r['rawxyz'] or b),*(r['xyz'] or b),*(r['vxyz'] or b),*(r['pos'] or b),*(r['vel'] or b),
            r['speed'],r['delta'],r['ha'],r['sa'],time.time_ns()//1000000]
