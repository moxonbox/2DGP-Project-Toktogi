"""Same arithmetic for the already-certified interior, no provider or contact policy."""
import ctypes as C
from functools import lru_cache
from gpu_device import native_library
@lru_cache(maxsize=1)
def library():
    dll=native_library()
    dll.cpu_surface_loop.restype=C.c_int
    dll.cpu_surface_loop.argtypes=[C.c_void_p,C.c_uint,*([C.c_double]*5),C.c_uint,C.c_void_p,C.c_uint]
    return dll
def advance(source,x,z,ds,t0,t,steps):
    params=(C.c_double*10)(source.left,source.right,source.y,source.slope,*source.previous[0],*source.a)
    output=(C.c_double*2)()
    status=library().cpu_surface_loop(params,10,x,z,ds,t0,t,steps,output,2)
    if status==2:return None
    if status!=1:raise RuntimeError('Invalid native surface loop input/result')
    return output[0],output[1]
