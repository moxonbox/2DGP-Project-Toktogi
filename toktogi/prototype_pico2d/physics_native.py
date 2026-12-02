"""Batch existing Chipmunk queries; no geometry or physics approximation."""
import ctypes as C
import struct
from threading import RLock
import pymunk
from pymunk._chipmunk import ffi,lib
from gpu_device import native_library

class ContactRow(C.Structure):
    _fields_=[('query',C.c_uint),('reserved',C.c_uint),('shape',C.c_uint64),('nx',C.c_double),('ny',C.c_double)]

class NativeContacts:
    def __init__(self):
        if (pymunk.version!='7.2.0' or ffi.sizeof('void *')!=8 or ffi.sizeof('cpFloat')!=8
                or ffi.sizeof('cpContactPointSet')!=104 or ffi.offsetof('cpContactPointSet','normal')!=8
                or C.sizeof(ContactRow)!=32):raise RuntimeError('Unsupported Pymunk contact-query ABI')
        self.dll=native_library();self.owner=(ffi,lib)
        self.function=self.dll.cpu_physics_contacts
        self.function.restype=C.c_int
        self.function.argtypes=[C.c_void_p,C.c_void_p,C.c_void_p,C.c_uint,C.c_void_p,C.c_uint,C.POINTER(C.c_uint)]
        self.query=int(ffi.cast('uintptr_t',ffi.addressof(lib,'cpSpaceShapeQuery')))
        self.dll.gpu_error.restype=C.c_char_p
        self.lock=RLock();self.closed=False;self.shapes=();self.pointers=None
        self.identities=None;self.lookup={};self.capacity=1024;self.output=(ContactRow*self.capacity)();self.written=C.c_uint()
    def contacts(self,space,shapes,identities):
        with self.lock:
            shapes=tuple(shapes)
            view=self._query(space,shapes,identities)
            if not shapes:return ()
            rows=[]
            for index,_,pointer,nx,ny in struct.iter_unpack('<IIQdd',view):
                identity=self.lookup.get(pointer)
                if index>=len(shapes):raise RuntimeError('Invalid native contact query index')
                if identity is not None:rows.append((index,identity,(nx,ny)))
            return rows
    def contact_map(self,space,queries,identities):
        with self.lock:
            queries=tuple(queries)
            view=self._query(space,tuple(row[2] for row in queries),identities)
            current={}
            for index,_,pointer,nx,ny in struct.iter_unpack('<IIQdd',view):
                if index>=len(queries):raise RuntimeError('Invalid native contact query index')
                other=self.lookup.get(pointer)
                actor,part,_=queries[index]
                if other and other[0]!=actor:
                    current[(actor,part,other[0],other[1])]=(nx,ny)
            return current
    def _query(self,space,shapes,identities):
        # Both decoders hold the lock until all returned values own their data.
        if self.closed:raise RuntimeError('Native contacts are closed')
        if not shapes:return b''
        if len(shapes)>1024:raise ValueError('Native contact shape budget exceeded')
        if shapes!=self.shapes:
            self.pointers=(C.c_void_p*len(shapes))(*(int(ffi.cast('uintptr_t',s._shape)) for s in shapes))
            self.shapes=shapes
        if identities is not self.identities:
            self.lookup={int(ffi.cast('uintptr_t',p)):identity for p,identity in identities.items()}
            self.identities=identities
        pointer=int(ffi.cast('uintptr_t',space._space))
        while True:
            status=self.function(self.query,pointer,self.pointers,len(shapes),self.output,self.capacity,C.byref(self.written))
            if not status:raise RuntimeError(self.dll.gpu_error().decode('utf8'))
            if status==1:break
            needed=self.written.value
            if status!=2 or not self.capacity<needed<=65536:raise RuntimeError('Invalid native contact result size')
            self.capacity=min(65536,1<<(needed-1).bit_length());self.output=(ContactRow*self.capacity)()
        if self.written.value>self.capacity:raise RuntimeError('Native contact result overflow')
        return memoryview(self.output).cast('B')[:self.written.value*32]
    def close(self):
        with self.lock:
            self.closed=True;self.shapes=();self.pointers=None;self.identities=None;self.lookup.clear();self.output=None

_CONTACTS_DEFAULT=NativeContacts.contacts
