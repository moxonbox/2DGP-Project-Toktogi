"""Owned MT19937 streams: cheap independent transaction copies, exact five-sample batches."""
from functools import lru_cache
import ctypes as C
from math import isfinite
import random,struct

_STATE=struct.Struct('<625I')


@lru_cache(maxsize=1)
def _library():
    from gpu_device import native_library
    dll=native_library();P=C.c_void_p;U=C.c_uint
    dll.gpu_error.restype=C.c_char_p;dll.gpu_error.argtypes=[]
    dll.cpu_vfx_random.restype=C.c_int;dll.cpu_vfx_random.argtypes=[P,U,P,U,U,P,U]
    return dll


class RandomStream:
    def __init__(self,seed=0):
        self.seed(seed)

    def seed(self,seed):
        if type(seed) is not int:raise TypeError('VFX random seed must be an integer')
        self._set_validated(random.Random(seed).getstate())

    def _set_validated(self,state):
        _,words,gauss=state
        # Valid gauss caches are immutable scalars; malformed mutable caches cannot alias snapshots.
        if gauss is not None:
            try:valid=type(gauss) in (int,float) and isfinite(gauss)
            except OverflowError:valid=False
            if not valid:raise ValueError('Invalid VFX random Gaussian cache')
        packed=_STATE.pack(*words)
        self._state=packed;self._gauss_next=gauss

    def setstate(self,state):
        candidate=random.Random(0);candidate.setstate(state)
        self._set_validated(candidate.getstate())

    def getstate(self):
        return 3,_STATE.unpack(self._state),self._gauss_next

    def __deepcopy__(self,memo):
        result=type(self).__new__(type(self));memo[id(self)]=result
        result._state=self._state;result._gauss_next=self._gauss_next
        return result

    def samples(self,count=5):
        if type(count) is not int or not 1<=count<=5:raise ValueError('VFX random sample count must be integer 1..5')
        state=self._state
        if type(state) is not bytes or len(state)!=_STATE.size:raise ValueError('Invalid VFX random state buffer')
        source=C.c_char_p(state);next_state=C.create_string_buffer(_STATE.size);output=(C.c_double*count)()
        dll=_library()
        if not dll.cpu_vfx_random(C.cast(source,C.c_void_p),len(state),next_state,len(next_state),count,output,len(output)):
            raise ValueError(dll.gpu_error().decode('utf-8','replace'))
        values=tuple(output)
        if not all(isfinite(v) and 0.<=v<1. for v in values):raise ValueError('Invalid VFX random sample output')
        self._state=next_state.raw
        return values

    def random(self):
        return self.samples(1)[0]
