"""Exact scalar capsule advancement; non-game inputs retain the Python path."""
from array import array
from functools import lru_cache
from math import isfinite
import ctypes as C
import sys
UNSUPPORTED=object()
@lru_cache(maxsize=1)
def library():
    from gpu_device import native_library
    dll=native_library();dll.cpu_combat_capsule.argtypes=[C.c_void_p,C.c_uint,C.c_void_p];dll.cpu_combat_capsule.restype=C.c_int
    dll.gpu_error.restype=C.c_char_p;dll.gpu_error.argtypes=[]
    return dll
def capsule(a,b,start,end,low,high,radius,speed):
    if sys.implementation.name!='cpython' or sys.version_info[:2]!=(3,13):return UNSUPPORTED
    values=(*a,*b,*start[0],*start[1],*end[0],*end[1],low,high,radius,speed)
    if len(values)!=16 or any(type(x) not in (int,float) or not isfinite(x) or abs(x)>1e12 for x in values) or min(low,high,radius,speed)<0:return UNSUPPORTED
    inputs=array('d',values);storage=(C.c_double*16).from_buffer(inputs);output=C.c_double();dll=library()
    status=dll.cpu_combat_capsule(storage,16,C.byref(output))
    if status==1:return output.value
    if status==2:return None
    if status==-1:raise RuntimeError('Combat continuous query did not converge')
    raise ValueError(dll.gpu_error().decode('utf8'))
