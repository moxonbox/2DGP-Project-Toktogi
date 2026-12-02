"""Exact CPython-3.13 scalar core fitter through the source-locked CPU bridge."""
from array import array
from functools import lru_cache
from dataclasses import dataclass
import ctypes as C
import sys


def _snapshot(value,kind,width):
    view=memoryview(value)
    if (view.ndim!=1 or not view.c_contiguous or view.nbytes%width or
            not isinstance(value,bytes) and (view.format!=kind or view.itemsize!=width)):
        raise ValueError('Invalid core Hurt typed buffer')
    if view.nbytes>800000:raise ValueError('Excessive core Hurt endpoint size')
    return value if type(value) is bytes else view.tobytes(),view.nbytes//width

@lru_cache(maxsize=1)
def library():
    if sys.implementation.name!='cpython' or sys.version_info[:2]!=(3,13) or sys.byteorder!='little':
        raise RuntimeError('Core Hurt native fitter requires validated little-endian CPython 3.13')
    from gpu_device import native_library
    dll=native_library();P=C.c_void_p;U=C.c_uint
    dll.cpu_core_hurt_fit.restype=C.c_int
    dll.cpu_core_hurt_fit.argtypes=[P,U,P,U,C.c_double,P,U,P,U,P,U]
    dll.gpu_error.restype=C.c_char_p;dll.gpu_error.argtypes=[]
    return dll

@dataclass(frozen=True,init=False,slots=True)
class PackedGroups:
    """Validated immutable membership reused by the fitter; no per-tick vertex walk."""
    count:int
    ids:bytes
    starts:bytes
    n:int
    groups:int
    def __init__(self,groups,count):
        if type(count) is not int or not 1<=count<=100000 or not 1<=len(groups)<=48:raise ValueError('Invalid core Hurt groups')
        members=array('I');offsets=array('I',[0])
        for group in groups:
            if not group or any(type(v) is not int or not 0<=v<count for v in group):raise ValueError('Invalid core Hurt member')
            members.extend(group);offsets.append(len(members))
        if len(members)>2000000:raise ValueError('Excessive core Hurt membership')
        for name,value in dict(count=count,ids=members.tobytes(),starts=offsets.tobytes(),n=len(members),groups=len(groups)).items():
            object.__setattr__(self,name,value)

def fit_core(first,second,u,groups):
    if type(u) not in (int,float):raise ValueError('Invalid core Hurt blend')
    from math import isfinite
    if not isfinite(u) or not 0<=u<=1:raise ValueError('Invalid core Hurt blend')
    a,na=_snapshot(first,'f',4);b,nb=_snapshot(second,'f',4)
    if na<2 or na>200000 or na%2 or nb!=na:raise ValueError('Invalid core Hurt endpoint sizes')
    if type(groups) is PackedGroups:
        if groups.count!=na//2:raise ValueError('Core Hurt membership size mismatch')
        if (type(groups.ids) is not bytes or type(groups.starts) is not bytes or not 1<=groups.groups<=48
                or not 1<=groups.n<=2000000 or len(groups.ids)!=groups.n*4 or len(groups.starts)!=(groups.groups+1)*4):
            raise ValueError('Invalid packed core Hurt byte lengths')
        return _fit(a,na,b,nb,u,groups.ids,groups.n,groups.starts,groups.groups)
    if not 1<=len(groups)<=48:raise ValueError('Invalid core Hurt group count')
    members=array('I');offsets=array('I',[0])
    for group in groups:
        if not group:raise ValueError('Empty core Hurt group')
        if len(members)+len(group)>2000000:raise ValueError('Excessive core Hurt membership')
        for v in group:
            if type(v) is not int or not 0<=v<na//2:raise ValueError('Invalid core Hurt member')
        members.extend(group);offsets.append(len(members))
    if len(members)>2000000:raise ValueError('Excessive core Hurt membership')
    # Actual immutable snapshots own both the validated lengths and native call inputs.
    return _fit(a,na,b,nb,u,members.tobytes(),len(members),offsets.tobytes(),len(groups))

def _fit(a,na,b,nb,u,ids,member_count,starts,group_count):
    out=array('d',[0.])*(group_count*5)
    native_out=(C.c_ubyte*(len(out)*8)).from_buffer(out);dll=library()
    if not dll.cpu_core_hurt_fit(a,na,b,nb,float(u),ids,member_count,starts,group_count+1,native_out,len(out)):
        raise ValueError(dll.gpu_error().decode('utf8','replace'))
    return [((out[i],out[i+1]),(out[i+2],out[i+3]),out[i+4]) for i in range(0,len(out),5)]
