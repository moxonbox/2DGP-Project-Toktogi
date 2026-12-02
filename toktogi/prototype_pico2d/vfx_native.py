"""Bounded CPU kernels in the existing source-locked bridge; no graphics device needed."""
from array import array
from functools import lru_cache
import ctypes as C
from math import isfinite
from gpu_rig import _buffer

@lru_cache(maxsize=1)
def library():
    from gpu_device import native_library
    dll=native_library();dll.gpu_error.restype=C.c_char_p;dll.gpu_error.argtypes=[];P=C.c_void_p;U=C.c_uint;D=C.c_double;I=C.c_int
    for name,args in {'cpu_vfx_particle':[P,P,U,U,I,I,P,U,P,U,U,D,D,P,U,U],
        'cpu_vfx_skin_xy':[P,U,P,P,U,P,U,P,U,P,U,P,U],'cpu_vfx_pose':[P,P,U,U,D,P,P],'cpu_vfx_crossings':[P,P,U,P,U,D,D,D,P]}.items():
        f=getattr(dll,name);f.restype=I;f.argtypes=args
    return dll

def check(dll,result):
    if not result:raise ValueError(dll.gpu_error().decode('utf-8'))

class VertexRows:
    def __init__(self,data):
        if not isinstance(data,array) or data.typecode!='d' or len(data)%2:raise ValueError('Invalid VFX snapshot storage')
        self._data=array('d',data)
    @property
    def data(self):return self._data
    def __len__(self):return len(self.data)//2
    def __getitem__(self,index):
        if isinstance(index,slice):return tuple(self[i] for i in range(*index.indices(len(self))))
        if index<0:index+=len(self)
        if not 0<=index<len(self):raise IndexError(index)
        return self.data[index*2],self.data[index*2+1]
    def __eq__(self,other):
        if not hasattr(other,'__iter__'):return NotImplemented
        return tuple(self)==tuple(other)
    def __iter__(self):return ((self.data[i],self.data[i+1]) for i in range(0,len(self.data),2))

def typed(value,code,word):
    view=memoryview(value)
    if not view.c_contiguous or view.ndim!=1 or view.nbytes%word or not isinstance(value,bytes) and (view.format!=code or view.itemsize!=word):raise ValueError('Invalid VFX typed buffer')
    return view.nbytes//word

def pose(a,b,u,transform,*,stride=6):
    if isinstance(a,bytes) or isinstance(b,bytes) or typed(a,'f',4)!=typed(b,'f',4) or len(a)!=len(b) or not len(a) or stride not in (2,6) or len(a)%stride or len(transform)!=6 or not all(map(isfinite,transform)):raise ValueError('Invalid VFX pose buffers')
    dll=library();out=array('d',[0.])*(len(a)//stride*2);params=array('d',transform)
    ap,_,ak=_buffer(a);bp,_,bk=_buffer(b);tp,_,tk=_buffer(params,8);op,_,ok=_buffer(out,8)
    check(dll,dll.cpu_vfx_pose(ap,bp,len(a)//stride,stride,u,tp,op));return VertexRows(out)

def crossings(a,b,water,indices=b''):
    if not isinstance(a,VertexRows) or not isinstance(b,VertexRows) or len(a)!=len(b) or len(a.data)!=len(a)*2 or len(b.data)!=len(b)*2 or len(water)!=4:raise ValueError('Invalid VFX crossing buffers')
    if typed(a.data,'d',8)!=len(a)*2 or typed(b.data,'d',8)!=len(b)*2:raise ValueError('Invalid VFX snapshot dtype')
    index_count=typed(indices,'I',4)
    if index_count%3:raise ValueError('Invalid VFX mesh triangle count')
    dll=library();out=array('d',[0.])*18
    ap,_,ak=_buffer(a.data,8);bp,_,bk=_buffer(b.data,8);op,_,ok=_buffer(out,8)
    ip,_,ik=_buffer(indices)
    check(dll,dll.cpu_vfx_crossings(ap,bp,len(a),ip,index_count,water[3],water[1],water[2],op));return out

def particle(background,box,params,medium,protection):
    if background.mode!='RGBA' or len(params)!=15:raise ValueError('Invalid VFX pixel buffer')
    if len(box)<2 or any(type(v) is not int or abs(v)>1000000 for v in box[:2]):raise ValueError('Invalid VFX tile origin')
    if len(medium.origin)!=2 or not all(map(isfinite,medium.origin)):raise ValueError('Invalid VFX medium origin')
    raw=background.tobytes()
    if len(raw)!=background.width*background.height*4:raise ValueError('Invalid VFX RGBA size')
    mw,mh=medium.size
    if type(mw) is not int or type(mh) is not int or mw<=0 or mh<=0 or mw*mh>2*1024*1024 or not isinstance(medium.mask,bytes) or len(medium.mask)!=mw*mh:raise ValueError('Invalid VFX medium mask')
    dll=library();out=C.create_string_buffer(len(raw));data=array('d',params);p,_,keep=_buffer(data,8)
    mask,pw,ph=(protection[0],*protection[1]) if protection else (None,0,0)
    if mask is not None and (type(pw) is not int or type(ph) is not int or pw<=0 or ph<=0 or not isinstance(mask,bytes) or len(mask)!=pw*ph):raise ValueError('Invalid VFX protection mask')
    check(dll,dll.cpu_vfx_particle(raw,out,background.width,background.height,*box[:2],p,len(data),medium.mask,*medium.size,*medium.origin,mask,pw,ph))
    return out.raw

def skin_xy(bind,bones,weights,bone_count,coefficients,mapping,residuals):
    for value,code,word in ((bind,'f',4),(bones,'H',2),(weights,'H',2),(coefficients,'f',4),(mapping,'I',4),(residuals,'h',2)):typed(value,code,word)
    dll=library()
    a,na,ka=_buffer(bind);b,nb,kb=_buffer(bones,2);w,nw,kw=_buffer(weights,2)
    cp,nc,kc=_buffer(coefficients);mp,nm,km=_buffer(mapping);rp,nr,kr=_buffer(residuals,2)
    if not na or na%3 or nb!=na//3*4 or nw!=nb or nc!=bone_count*12 or nr not in (0,na):raise ValueError('Invalid VFX skin topology/pose sizes')
    out=array('f',[0.])*(nm*2);op,no,ko=_buffer(out)
    check(dll,dll.cpu_vfx_skin_xy(a,na//3,b,w,bone_count,cp,nc,mp,nm,rp,nr,op,no));return out
