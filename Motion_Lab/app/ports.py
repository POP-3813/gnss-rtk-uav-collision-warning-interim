"""Windows USB discovery. Read PnP metadata only. Never probe an arbitrary serial device."""
import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass
import winreg, re
from collections import defaultdict

@dataclass(frozen=True)
class Port:
    name:str
    kind:str
    instance:str
    hub:str=''
    anchor:str=''

def kind_of(device):
    if device.startswith('USB\\VID_1546&PID_01A9\\'):return 'USB'
    if device.startswith('FTDIBUS\\VID_1546+PID_0508+'):return 'UART2'
    if device.startswith('FTDIBUS\\VID_1546+PID_0507+'):return 'UART1'
    return 'Other'

def inventory():
    cfg=c.WinDLL('cfgmgr32')
    size=w.ULONG()
    # CM_GETIDLIST_FILTER_PRESENT. Query again if a device appeared mid-scan.
    for _ in range(3):
        if cfg.CM_Get_Device_ID_List_SizeW(c.byref(size),None,0x100):continue
        buf=c.create_unicode_buffer(size.value+1)
        if not cfg.CM_Get_Device_ID_ListW(None,buf,size,0x100):break
    else:raise OSError('Cannot enumerate present Windows devices')
    result=[]
    for device in buf[:].split('\0'):
        if not device:continue
        device=device.upper()
        if not device.startswith(('USB\\','FTDIBUS\\','BTHENUM\\','ACPI\\','ROOT\\','PCI\\')):continue
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,'SYSTEM\\CurrentControlSet\\Enum\\'+device+'\\Device Parameters') as k:
                name=winreg.QueryValueEx(k,'PortName')[0].upper()
        except OSError:continue
        if not re.fullmatch('COM[1-9][0-9]*',name):continue
        node=w.ULONG()
        if cfg.CM_Locate_DevNodeW(c.byref(node),device,0):continue
        hub=''
        for _ in range(3):
            parent=w.ULONG()
            if cfg.CM_Get_Parent(c.byref(parent),node,0):break
            txt=c.create_unicode_buffer(512)
            if cfg.CM_Get_Device_IDW(parent,txt,512,0):break
            key=txt.value.upper()
            if key.startswith('USB\\VID_0424&PID_2514\\'):
                hub=key
                break
            if key.startswith('USB\\ROOT_'):break
            node=parent
        result.append(Port(name,kind_of(device),device,hub))
    return identify(result)

def identify(ports):
    # Only a unique EVK UART1 on the same internal hub can join two interfaces.
    hubs=defaultdict(list)
    for p in ports:
        if p.hub and p.kind!='Other':hubs[p.hub].append(p)
    result=[]
    for p in ports:
        peers=hubs[p.hub]
        anchors=[q.instance for q in peers if q.kind=='UART1']
        anchor=''
        if p.kind!='Other' and len(anchors)==1 and len({q.kind for q in peers})==len(peers):
            anchor=anchors[0]
        result.append(Port(p.name,p.kind,p.instance,p.hub,anchor))
    return sorted(result,key=lambda p:int(p.name[3:]))

@dataclass
class Binding:
    preferred:Port
    def matches(self,p):
        q=self.preferred
        if p.kind=='UART1':return False
        if q.anchor:
            if p.anchor!=q.anchor:return False
            return p.kind in ('USB','UART2')
        # An unverified topology permits only the manually pinned instance.
        return p.instance==q.instance and q.hub==p.hub
    def options(self,ports):
        return sorted([p for p in ports if self.matches(p)],
                      key=lambda p:(p.instance!=self.preferred.instance,p.kind!='USB'))

def same_device(x,y):
    return x.instance==y.instance or bool(x.hub and x.hub==y.hub) or bool(x.anchor and x.anchor==y.anchor)

def choose(labels):
    ports=inventory()
    if not ports:raise RuntimeError('No serial ports detected. Connect the EVK and check Device Manager.')
    print('\nWindows serial ports   |   Keep UART1 in u-center')
    for p in ports:
        sibling=next((x.name for x in ports if p.anchor and x.instance==p.anchor),'unverified')
        print(f'{p.name:8} {p.kind:8}  '+('reserved for u-center' if p.kind=='UART1' else 'UART1 sibling: '+sibling))
    bindings={}
    for label in labels:
        candidates=[p for p in ports if p.kind!='UART1' and not any(same_device(p,b.preferred) for b in bindings.values())]
        if not candidates:raise RuntimeError('No distinct data interface available for receiver '+label)
        good=[p for p in candidates if p.kind in ('USB','UART2')]
        default=''
        if good and all(same_device(good[0],x) for x in good):
            default=min(good,key=lambda p:p.kind!='USB').name
        while True:
            ans=input(f'Receiver {label} data COM (Q to quit) [{default or "select explicitly"}]: ').strip().upper() or default
            if ans=='Q':raise SystemExit(0)
            if ans.isdigit():ans='COM'+ans
            p=next((p for p in candidates if p.name==ans),None)
            if not p:
                print('Choose an available data port from a different unit.');continue
            if not p.anchor:
                print('No verified EVK hub association. Check this is a separate GNSS device, not a u-center port.')
                if input('Type its COM name again to pin this single interface: ').strip().upper()!=ans:continue
            bindings[label]=Binding(p)
            print(label,'data interfaces:',', '.join(x.name for x in bindings[label].options(ports)))
            break
    return bindings
