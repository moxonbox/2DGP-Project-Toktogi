"""Owned and length-checked presentation kernels; no output is borrowed from callers."""
from array import array
import ctypes as C
from math import isfinite
from PIL import Image


def api(dll):
    bound=getattr(dll,'_presentation_api',None)
    if bound is None:
        P,U,I,Q,D=C.c_void_p,C.c_uint,C.c_int,C.c_uint64,C.c_double
        signatures={'cpu_presentation_merge':[P,U,P,U,P,U],
            'cpu_presentation_tint':[P,U,P,U,U,D,U],
            'gpu_presentation_snapshot':[P,P,Q,P,U,U,U,U]}
        for name,args in signatures.items():
            f=getattr(dll,name);f.argtypes=args;f.restype=I
        dll._presentation_api=True
    return dll


def checked(dll,ok):
    if not ok:
        dll.gpu_error.restype=C.c_char_p
        raise ValueError(dll.gpu_error().decode('utf8','replace'))


def merge(dll,background,coeff):
    if background.mode!='RGBA' or not 0<background.width<=64 or not 0<background.height<=64:
        raise ValueError('Presentation merge needs an owned 64px RGBA tile')
    if not isinstance(coeff,array) or coeff.typecode!='d' or coeff.itemsize!=8 or len(coeff)!=background.width*background.height*4:
        raise ValueError('Presentation coefficients require matching doubles')
    dll=api(dll);raw=background.tobytes();out=C.create_string_buffer(len(raw))
    owned=array('d',coeff);values=(C.c_double*len(owned)).from_buffer(owned)
    checked(dll,dll.cpu_presentation_merge(raw,len(raw),values,len(owned),out,len(raw)))
    return Image.frombytes('RGBA',background.size,out.raw)


def tint(dll,image,value=None,opacity=255):
    if image.mode!='RGBA' or image.width*image.height>512*512:raise ValueError('Presentation sprite cap')
    colour,k=value if value is not None else ((0,0,0),0.)
    if (len(colour)!=3 or any(type(v) is not int or not 0<=v<=255 for v in colour)
            or type(k) not in (int,float) or not isfinite(k) or not 0<=k<=.2
            or type(opacity) is not int or not 0<=opacity<=255):raise ValueError('Invalid presentation tint')
    dll=api(dll);packed=sum(v<<(8*c) for c,v in enumerate(colour));result=image.copy()
    try:
        for top in range(0,image.height,64):
            for left in range(0,image.width,64):
                box=(left,top,min(left+64,image.width),min(top+64,image.height))
                with image.crop(box) as tile:
                    raw=tile.tobytes();out=C.create_string_buffer(len(raw))
                    checked(dll,dll.cpu_presentation_tint(raw,len(raw),out,len(raw),packed,k,opacity))
                    with Image.frombytes('RGBA',tile.size,out.raw) as painted:result.paste(painted,box[:2])
        return result
    except BaseException:result.close();raise
