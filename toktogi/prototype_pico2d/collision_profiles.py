"""Locked, all-cell semantic alpha masks; bounded native broad phase and exact RLE contacts."""
from array import array
from collections import OrderedDict
from pathlib import Path
import gzip,hashlib,json,math,struct,sys


class CollisionProfiles:
    def __init__(self,path,*,base_sha256,runtime_sha256):
        self.folder=Path(path).parent;m=json.loads(Path(path).read_bytes());self.manifest=m
        if m['schema']!=2 or m['status']!='approved' or m['coordinate_space']!='source_xy_root_px':raise ValueError('Unsupported collision schema')
        if m['base_bundle_sha256']!=base_sha256 or m['runtime_bundle_sha256']!=runtime_sha256:raise ValueError('Collision pose source mismatch')
        if m['maximum_marker_error_px']>.05:raise ValueError('Collision marker source differs')
        self.parts=m['parts'];self.cells={tuple(key):i for i,key in enumerate(m['cells'])};self.cache=OrderedDict()
        if len(self.cells)!=3159 or len(self.parts)>40 or len(self.parts)!=len(set(self.parts)):raise ValueError('Incomplete collision coverage')
        def read(name,kind):
            p=(self.folder/name).resolve()
            if not p.is_relative_to(self.folder.resolve()) or p.stat().st_size>16*1024*1024:raise ValueError('Invalid collider path/size')
            blob=p.read_bytes()
            if hashlib.sha256(blob).hexdigest()!=m['files'][name]:raise ValueError('Collision binary hash mismatch')
            with gzip.GzipFile(fileobj=__import__('io').BytesIO(blob)) as stream:data=stream.read(32*1024*1024+1)
            if len(data)>32*1024*1024:raise ValueError('Excessive collision data')
            a=array(kind);a.frombytes(data)
            if sys.byteorder!='little':a.byteswap()
            return a
        self.caps=read('capsules.f32.gz','f');self.markers=read('critical.f32.gz','f');self.flags=read('flags.u8.gz','B')
        self.offsets=read('mask_offsets.u32.gz','I');self.rle=read('masks.rle.gz','B')
        n=len(self.cells);p=len(self.parts)
        if len(self.caps)!=n*p*5 or len(self.markers)!=n*36 or len(self.flags)!=n*2 or len(self.offsets)!=n*p+1:raise ValueError('Malformed collision streams')
        if self.offsets[0] or self.offsets[-1]!=len(self.rle) or any(a>b or (b-a)%3 for a,b in zip(self.offsets,self.offsets[1:])):raise ValueError('Invalid RLE offsets')
        if not all(math.isfinite(v) for v in (*self.caps,*self.markers)):raise ValueError('Nonfinite collision geometry')

    def __len__(self):return len(self.cells)

    def _index(self,key):
        if isinstance(key,str):
            clip,view,index=key.rsplit(':',2);key=clip,view,int(index)
        if tuple(key) not in self.cells:raise ValueError('Missing collision pose: '+str(key))
        return self.cells[tuple(key)]

    def mask(self,index,part):
        i=index*len(self.parts)+self.parts.index(part);a,b=self.offsets[i:i+2]
        return memoryview(self.rle)[a:b]

    def overlap(self,key,a,b):
        index=self._index(key);aa=self.mask(index,a);bb=self.mask(index,b);i=j=0
        while i<len(aa) and j<len(bb):
            ya,xa,ea=aa[i:i+3];yb,xb,eb=bb[j:j+3]
            if ya==yb and max(xa,xb)<min(ea,eb):return True
            if ya<yb or ya==yb and ea<=eb:i+=3
            else:j+=3
        return False

    def foot_probes(self,key,root):
        index=self._index(key);support=self.flags[index*2]
        result=[]
        for i,tag in enumerate(('LF','LM','LH','RF','RM','RH')):
            if support&(1<<i):
                x,screen_y,ground_y=self.markers[index*36+i*3:index*36+i*3+3]
                result.append((tag,(root[0]+x,root[1]+ground_y)))
        return tuple(result)

    def get(self,key,default=None):
        index=self._index(key)
        if index not in self.cache:
            rows=[{'shape_id':'stable:'+name,'part_id':name,'role':'Hurt','kind':'capsule','a':(0,a),'b':(0,b),'radius':14.}
                  for name,a,b in [('Body',-30.,-14.),('Head',-38.,-30.)]]
            for pi,name in enumerate(self.parts):
                if name in ('Body','Head'):continue
                off=(index*len(self.parts)+pi)*5;x,y,u,v,r=self.caps[off:off+5]
                if not r:continue
                role='Work' if name.endswith('_Claw') or name=='Prop_saliva' else 'Sense'
                rows.append({'shape_id':name,'part_id':name,'role':role,'kind':'capsule','a':(x,y),'b':(u,v),'radius':r})
            if len(rows)>48:raise ValueError('Actor collider budget exceeded')
            from collision_primitives import compact_rows
            self.cache[index]=compact_rows(rows)
            while len(self.cache)>16:self.cache.popitem(last=False)
        self.cache.move_to_end(index);return self.cache[index]
