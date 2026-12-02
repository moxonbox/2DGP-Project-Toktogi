"""Prepare the original particle material without reading a background image."""
from array import array
import ctypes as C
from math import isfinite

SCRATCH_BYTES=256*1024+120

def _linear_api(dll):
    bound=getattr(dll,'_e01_linear_api',None)
    if bound is None:
        function=dll.cpu_vfx_linear;P,U,I,D=C.c_void_p,C.c_uint,C.c_int,C.c_double
        function.restype=I;function.argtypes=[P,U,U,U,I,I,P,U,P,U,U,U,D,D,P,U,U,U]
        error=dll.gpu_error;error.restype=C.c_char_p;error.argtypes=[]
        bound=(function,error);dll._e01_linear_api=bound
    return bound

def coefficients(dll,box,params,medium,protection=None):
    if len(box)!=4 or any(type(v) is not int or abs(v)>1000000 for v in box):
        raise ValueError('Invalid VFX linear tile')
    left,top,right,bottom=box;w,h=right-left,bottom-top
    if not 0<w<=64 or not 0<h<=64 or len(params)!=15 or not all(map(isfinite,params)):
        raise ValueError('Invalid VFX linear tile/material')
    if len(medium.origin)!=2 or not all(map(isfinite,medium.origin)):raise ValueError('Invalid medium origin')
    mw,mh=medium.size
    if (type(mw) is not int or type(mh) is not int or mw<=0 or mh<=0 or mw*mh>2*1024*1024
            or type(medium.mask) is not bytes or len(medium.mask)!=mw*mh):raise ValueError('Invalid medium mask')
    mask,pw,ph=(protection[0],*protection[1]) if protection else (None,0,0)
    if mask is not None and (type(pw) is not int or type(ph) is not int or pw<=0 or ph<=0
            or pw*ph>4*1024*1024 or type(mask) is not bytes or len(mask)!=pw*ph):raise ValueError('Invalid protection')
    function,error=_linear_api(dll)
    data=array('d',params);out=array('d',[0.])*(w*h*4)
    incoming=(C.c_double*len(data)).from_buffer(data);owned=(C.c_double*len(out)).from_buffer(out)
    if not function(owned,len(out),w,h,left,top,incoming,len(data),medium.mask,mw,mh,len(medium.mask),
                    *medium.origin,mask,pw,ph,len(mask) if mask else 0):
        raise ValueError(error().decode('utf8','replace'))
    return out
