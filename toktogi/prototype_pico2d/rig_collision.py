"""Projected weighted sensor boxes from the same normal-free skin used by FX."""
from array import array
import ctypes as C
from math import isfinite

class RigSensors:
    def __init__(self,rig,dll):
        self.dll=dll;self.vertex_count=len(rig.source_index);groups={}
        for mapped,source in enumerate(rig.source_index):
            for j in range(4):
                off=source*4+j
                if rig.weights[off]:groups.setdefault(rig.bone_ids[off],[]).append(mapped)
        names={r['bone_index']:n for n,r in rig.manifest['bone_segments'].items()}
        merged={};self.aliases={}
        head={'head','operculum_L','operculum_R','eye_L','eye_R','jaw_upper_ctrl','jaw_lower_ctrl'}
        for bone,vertices in sorted(groups.items()):
            original=names.get(bone,rig.manifest['bone_names'][bone]);name='head' if original in head else original
            merged.setdefault(name,set()).update(vertices);self.aliases.setdefault(name,[]).append(original)
        self.names=list(merged);offsets=[0];indices=[]
        for name in self.names:
            indices.extend(sorted(merged[name]));offsets.append(len(indices))
        self.offsets=array('I',offsets);self.indices=array('I',indices)
        self.output=array('d',[0.]*(len(self.names)*4))
        dll.cpu_sensor_boxes.restype=C.c_int
        dll.cpu_sensor_boxes.argtypes=[C.c_void_p,C.c_void_p,C.c_uint,C.c_double,C.c_double,C.c_double,C.c_void_p,C.c_void_p,C.c_uint,C.c_void_p]

    def rows(self,a,b,blend,offset):
        if not isinstance(a,array) or not isinstance(b,array) or a.typecode!='f' or b.typecode!='f' or len(a)!=len(b) or len(a)%2:raise ValueError('Invalid skin XY buffers')
        if len(a)//2!=self.vertex_count or not isfinite(blend) or not 0<=blend<=1 or len(offset)!=2 or not all(map(isfinite,offset)):raise ValueError('Invalid sensor pose')
        if (self.offsets.typecode!='I' or self.indices.typecode!='I' or self.output.typecode!='d' or len(self.offsets)!=len(self.names)+1 or len(self.output)!=4*len(self.names) or self.offsets[-1]!=len(self.indices) or any(a>=b for a,b in zip(self.offsets,self.offsets[1:]))):raise ValueError('Invalid sensor group storage')
        ptr=lambda v:v.buffer_info()[0]
        if not self.dll.cpu_sensor_boxes(ptr(a),ptr(b),len(a)//2,blend,*offset,ptr(self.offsets),ptr(self.indices),len(self.names),ptr(self.output)):
            raise ValueError('Invalid projected sensor input')
        rows=[]
        for i,name in enumerate(self.names):
            x0,y0,x1,y1=self.output[i*4:i*4+4]
            rows.append({'part_id':name,'role':'Sense','kind':'poly','vertices':[(x0,y0),(x1,y0),(x1,y1),(x0,y1)]})
        return rows
