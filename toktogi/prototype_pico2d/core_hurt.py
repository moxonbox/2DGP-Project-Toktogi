"""Two body/head capsules fitted to the actual weighted projection, with 1px padding."""
from array import array
from collections import OrderedDict
from math import atan2,cos,sin,hypot,sqrt,isfinite
from functools import lru_cache
import ctypes as C
from vfx_native import skin_xy as _SKIN_XY


@lru_cache(maxsize=1)
def _defer_api():
    from core_hurt_native import library
    try:
        function=library().cpu_core_hurt_can_defer
    except (AttributeError,OSError,RuntimeError):
        return None
    P,U=C.c_void_p,C.c_uint
    function.restype=C.c_int
    function.argtypes=[P,U,P,U,P,U,U,P,U,P,U,P,U,P,U,P,U,P,U,P,U]
    return function

_DEFER_API_DEFAULT=_defer_api

class CoreHurt:
    def __init__(self,rig,groups):
        self.rig=rig;self.cache=OrderedDict();self.fitted=OrderedDict();self.static=None
        self._defer_validated=OrderedDict()
        names=rig.manifest['bone_names'];bones={name:i for i,name in enumerate(names)}
        self.members=[]
        for group,_ in groups:
            ids={bones[name] for name in group};members=[]
            for v in range(rig.source_count):
                j=max(range(4),key=lambda k:rig.weights[v*4+k])
                if rig.bone_ids[v*4+j] in ids:members.append(v)
            if not members:raise ValueError('Empty combat core group')
            self.members.append(members)
        self.mapping=array('I',sorted({v for members in self.members for v in members}))
        indices={v:i for i,v in enumerate(self.mapping)}
        self.members=[[indices[v] for v in members] for members in self.members]
        from core_hurt_native import PackedGroups
        self.packed_members=PackedGroups(self.members,len(self.mapping))

    def _static(self,view):
        from vfx_native import skin_xy,typed
        for data,kind,width in ((self.rig.bind[view],'f',4),(self.rig.bone_ids,'H',2),(self.rig.weights,'H',2),(self.mapping,'I',4)):typed(data,kind,width)
        static=(self.rig.bind[view].tobytes(),self.rig.bone_ids.tobytes(),self.rig.weights.tobytes(),self.mapping.tobytes())
        if self.static!=static:
            self.cache.clear();self.fitted.clear();self._defer_validated.clear();self.static=static
        return self.static

    def _fit(self,view,pose,static=None):
        from vfx_native import skin_xy,typed
        typed(pose.coefficients,'f',4);typed(pose.residuals,'h',2)
        if static is None:static=self._static(view)
        key=(view,pose.coefficients.tobytes(),pose.residuals.tobytes())
        if key not in self.cache:
            xy=skin_xy(*static[:3],self.rig.bone_count,key[1],static[3],key[2])
            while len(self.cache)>=4:self.cache.popitem(last=False)
            self.cache[key]=xy.tobytes()
        self.cache.move_to_end(key);return self.cache[key]

    def rows(self,sample,offset):
        static=self._static(sample.view)
        first=self._fit(sample.view,sample.first,static);second=self._fit(sample.view,sample.second,static);u=sample.blend
        return self._rows(sample.view,first,second,u,offset,self.packed_members)

    def snapshot_rows(self,sample,offset):
        """Own validated skin inputs; an unobserved passive sensor does not skin its vertices."""
        static=self._static(sample.view)
        captured=self._capture_deferred(sample,offset,static)
        if captured is not None:
            bone_count,a,ra,b,rb,view,u,origin,groups=captured
            rows=self._rows;endpoints=None
            def observe():
                nonlocal endpoints
                if endpoints is None:
                    first=_SKIN_XY(*static[:3],bone_count,a,static[3],ra).tobytes()
                    second=first if a==b and ra==rb else _SKIN_XY(*static[:3],bone_count,b,static[3],rb).tobytes()
                    endpoints=first,second
                return rows(view,*endpoints,u,origin,groups)
            return observe
        return self._snapshot_eager(sample,offset,static)

    def _snapshot_eager(self,sample,offset,static):
        # Unsupported data follows the original validation order and early failure path.
        first=self._fit(sample.view,sample.first,static)
        second=self._fit(sample.view,sample.second,static)
        view,u,origin,groups=sample.view,sample.blend,tuple(offset),self.packed_members
        return lambda:self._rows(view,first,second,u,origin,groups)

    def _capture_deferred(self,sample,offset,static):
        from vfx_native import skin_xy,typed
        from core_hurt_native import PackedGroups
        if skin_xy is not _SKIN_XY:return None
        try:
            bone_count,source_count=self.rig.bone_count,self.rig.source_count
            if type(bone_count) is not int or not 1<=bone_count<=256 or type(source_count) is not int or not 1<=source_count<=250000:return None
            if type(sample.view) is not str or type(sample.blend) not in (int,float) or not isfinite(sample.blend) or not 0<=sample.blend<=1:return None
            if type(offset) not in (tuple,list) or len(offset)!=2 or any(type(v) not in (int,float) or not isfinite(v) for v in offset):return None
            values=(sample.first.coefficients,sample.first.residuals,sample.second.coefficients,sample.second.residuals)
            if any(type(value) not in (array,memoryview) for value in values):return None
            for value,kind,width in zip(values,('f','h','f','h'),(4,2,4,2)):typed(value,kind,width)
            a,ra,b,rb=(value.tobytes() for value in values)
            if (len(static[0])!=source_count*12 or len(static[1])!=source_count*8 or len(static[2])!=source_count*8
                    or len(a)!=bone_count*48 or len(b)!=len(a) or len(ra) not in (0,source_count*6) or len(rb) not in (0,source_count*6)
                    or not static[3] or len(static[3])%4 or len(static[3])>1000000):return None
            original=self.packed_members
            if type(original) is not PackedGroups:return None
            fields={name:getattr(original,name) for name in ('count','ids','starts','n','groups')}
            if (any(type(fields[name]) is not int for name in ('count','n','groups')) or type(fields['ids']) is not bytes or type(fields['starts']) is not bytes
                    or fields['count']!=len(static[3])//4 or not 1<=fields['count']<=100000 or not 1<=fields['n']<=2000000 or not 1<=fields['groups']<=48
                    or len(fields['ids'])!=fields['n']*4 or len(fields['starts'])!=(fields['groups']+1)*4):return None
            if not self._safe_to_defer(static,bone_count,a,ra,b,rb,fields):return None
            groups=object.__new__(PackedGroups)
            for name,value in fields.items():object.__setattr__(groups,name,value)
            return bone_count,a,ra,b,rb,sample.view,sample.blend,tuple(offset),groups
        except (AttributeError,TypeError,ValueError,BufferError,OverflowError):
            return None

    def _safe_to_defer(self,static,bone_count,a,ra,b,rb,groups):
        function=_defer_api()
        if function is None:return False
        # Only immutable input bytes prove a repeated native validation; custom APIs remain eager.
        cache=(self._defer_validated if type(self) is CoreHurt and _defer_api is _DEFER_API_DEFAULT
            and type(static) is tuple and all(type(v) is bytes for v in (*static,a,ra,b,rb,groups['ids'],groups['starts']))
            and all(type(v) is int for v in (bone_count,groups['n'],groups['groups']))
            and sum(map(len,(a,ra,b,rb)))<=65536 else None)
        key=(static,bone_count,a,ra,b,rb,groups['ids'],groups['starts'],groups['n'],groups['groups'])
        if cache is not None and key in cache:
            cache.move_to_end(key);return True
        valid=bool(function(static[0],len(static[0])//4,static[1],len(static[1])//2,static[2],len(static[2])//2,bone_count,
            a,len(a)//4,b,len(b)//4,static[3],len(static[3])//4,ra,len(ra)//2,rb,len(rb)//2,
            groups['ids'],groups['n'],groups['starts'],groups['groups']+1))
        if valid and cache is not None:
            while len(cache)>=2:cache.popitem(last=False)
            cache[key]=True
        return valid

    def _rows(self,view,first,second,u,offset,groups):
        a=first if type(first) is bytes else first.tobytes()
        b=second if type(second) is bytes else second.tobytes()
        # Identical core endpoints have the same exact interpolation at every blend.
        if a==b:u=0.
        key=(view,u,a,b,groups.count,groups.ids,groups.starts,groups.n,groups.groups)
        if key not in self.fitted:
            from core_hurt_native import fit_core
            fitted=fit_core(a,b,u,groups)
            while len(self.fitted)>=2:self.fitted.popitem(last=False)
            self.fitted[key]=fitted
        rows=[]
        for i,(a,b,radius) in enumerate(self.fitted[key]):
            shift=lambda v:tuple(v[j]-offset[j] for j in (0,1))
            rows.append({'part_id':'Core_'+str(i),'role':'Hurt','kind':'capsule','a':shift(a),'b':shift(b),'radius':radius})
        return rows

_SNAPSHOT_METHODS=tuple((name,getattr(CoreHurt,name)) for name in ('rows','_static','_fit','_rows','snapshot_rows','_snapshot_eager','_capture_deferred','_safe_to_defer'))
