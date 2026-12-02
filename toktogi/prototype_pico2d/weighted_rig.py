"""Weighted projected 2D meshes with authored time, sockets and native surface normals."""
from array import array
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile
import hashlib,json,math,re,struct,sys,mmap
from gpu_rig import NativeSkin,GpuRig,cpu_rig_materials
from rig2d import select_view,solve_two_bone


def _json(data):
    def pairs(items):
        result={}
        for key,value in items:
            if key in result:raise ValueError('Duplicate weighted rig metadata key')
            result[key]=value
        return result
    return json.loads(data,object_pairs_hook=pairs,parse_constant=lambda v:(_ for _ in ()).throw(ValueError('Nonfinite weighted rig metadata')))


def _array(kind,data):
    result=array(kind);result.frombytes(data)
    if sys.byteorder!='little':result.byteswap()
    return result


@dataclass(frozen=True)
class WeightedPose:
    key:tuple
    coefficients:array
    residuals:array
    metadata:dict


@dataclass(frozen=True)
class WeightedSample:
    view:str
    clip:str
    first:WeightedPose
    second:WeightedPose
    blend:float
    metadata:dict


class WeightedRig:
    def __init__(self,folder):
        self.closed=False
        try:self._load(folder)
        except BaseException:self.close();raise
    def _load(self,folder):
        self.folder=Path(folder).resolve();self.closed=False;self.pose_cache=OrderedDict();self.native_cache={};self.io={'member_reads':0,'pose_decodes':0}
        m=self.manifest=_json((self.folder/'manifest.json').read_bytes())
        if m.get('schema')!='toktogi.weighted-rig2d/1' or not re.fullmatch(r'C[0-9]{3}',str(m.get('asset_id'))):raise ValueError('Unsupported weighted rig')
        self.canvas=tuple(m['canvas']);self.pivot=tuple(m['pivot']);self.views=m['views'];self.clips=m['clips'];self.legs=m['legs'];self.style=m['style']
        self.source_count=m['source_count'];self.vertex_count=m['vertex_count'];self.bone_count=m['bone_count'];self.part_count=m['part_count']
        if not 0<self.source_count<=250000 or not 0<self.vertex_count<=250000 or not 0<self.bone_count<=256 or not 0<self.part_count<=256:raise ValueError('Invalid weighted rig counts')
        if len(self.canvas)!=2 or any(type(v) is not int or not 1<=v<=1024 for v in self.canvas):raise ValueError('Invalid weighted rig canvas')
        if len(self.pivot)!=2 or not all(math.isfinite(v) for v in self.pivot):raise ValueError('Invalid weighted rig pivot')
        if not self.views or len(self.views)>16 or len(self.clips)>128:raise ValueError('Invalid weighted rig track count')
        if any(not re.fullmatch('[A-Za-z0-9_]+',n) for n in (*self.views,*self.clips)):raise ValueError('Unsafe weighted rig key')
        for clip in self.clips.values():
            n=clip['count'];times=clip.get('sample_times')
            if type(n) is not int or not 1<=n<=8192 or not math.isfinite(clip['duration']) or clip['duration']<=0 or not math.isfinite(clip['fps']) or clip['fps']<=0:raise ValueError('Invalid weighted rig timing')
            if times is None:clip['sample_times']=[i/clip['fps'] for i in range(n)]
            elif len(times)!=n or times[0]!=0 or any(not math.isfinite(t) or t<0 for t in times) or any(a>=b for a,b in zip(times,times[1:])):raise ValueError('Invalid weighted rig sample times')
        self.texture_path=self._path(m['texture']);bundle_path=self._path(m['bundle'])
        with bundle_path.open('rb') as archive:bundle_hash=hashlib.file_digest(archive,'sha256').hexdigest()
        if hashlib.sha256(self.texture_path.read_bytes()).hexdigest()!=m['texture_sha256'] or bundle_hash!=m['bundle_sha256']:raise ValueError('Weighted rig bundle/texture hash mismatch')
        self.archive_file=bundle_path.open('rb');self.archive_map=mmap.mmap(self.archive_file.fileno(),0,access=mmap.ACCESS_READ)
        class Reader:
            read=self.archive_map.read;seek=self.archive_map.seek;tell=self.archive_map.tell
            @staticmethod
            def seekable():return True
        self.bundle=ZipFile(Reader())
        if len(self.bundle.namelist())!=len(set(self.bundle.namelist())):raise ValueError('Duplicate weighted rig ZIP member')
        self.indices=_array('I',self._read('topology/indices.bin'));self.source_index=_array('I',self._read('topology/source_index.bin'));self.part_ranges=_array('I',self._read('topology/parts.bin'))
        self.bone_ids=_array('H',self._read('topology/bone_ids.bin'));self.weights=_array('H',self._read('topology/weights.bin'))
        self.face_offsets=_array('I',self._read('topology/face_offsets.bin'));self.face_indices=_array('I',self._read('topology/face_indices.bin'))
        if len(self.indices)!=m['index_count'] or len(self.source_index)!=self.vertex_count or len(self.part_ranges)!=self.part_count*4 or len(self.bone_ids)!=self.source_count*4 or len(self.weights)!=len(self.bone_ids) or len(self.face_offsets)!=m['face_count']+1:raise ValueError('Invalid weighted rig topology sizes')
        self.static={};self.bind={};loaded={}
        for view,info in self.views.items():
            if not math.isfinite(info['angle_degrees']):raise ValueError('Invalid weighted view angle')
            for name,field in (('static',self.static),('bind',self.bind)):
                member=info[name]
                if member not in loaded:loaded[member]=_array('f',self._read(member))
                field[view]=loaded[member]
            if len(self.static[view])!=self.vertex_count*7 or len(self.bind[view])!=self.source_count*3:raise ValueError('Invalid weighted rig view size')
        identity=(1,0,0,0,0,1,0,0,1,0,0,0,1,0,0,0,1,0,0,1,0)
        self.draw_coefficients=array('f',identity*self.part_count)
        from rig_bounds import build_projected_boxes,pack_projected_boxes
        self.projected_boxes=build_projected_boxes(self)
        self.projected_box_buffers=pack_projected_boxes(self.projected_boxes)

    def _path(self,name):
        p=(self.folder/name).resolve()
        if not p.is_relative_to(self.folder):raise ValueError('Weighted rig path escapes bundle')
        return p

    def _read(self,name):
        if name not in self.manifest['files']:raise ValueError('Unknown weighted rig member')
        info=self.bundle.getinfo(name)
        if info.file_size>32*1024*1024:raise ValueError('Weighted rig member exceeds budget')
        data=self.bundle.read(name);self.io['member_reads']+=1
        if hashlib.sha256(data).hexdigest()!=self.manifest['files'][name]:raise ValueError('Weighted rig member hash mismatch')
        return data

    def pose(self,view,clip,index):
        if self.closed:raise RuntimeError('Weighted rig is closed')
        if view not in self.views or clip not in self.clips or type(index) is not int or not 0<=index<self.clips[clip]['count']:raise ValueError('Invalid weighted rig pose')
        key=view,clip,index
        if key not in self.pose_cache:
            data=self._read(f'poses/{view}/{clip}/{index:03}.bin')
            if len(data)<12:raise ValueError('Truncated weighted rig pose')
            bones,residual_n,json_n=struct.unpack_from('<3I',data);end=12+self.bone_count*48
            if bones!=self.bone_count or residual_n not in (0,self.source_count*3) or len(data)!=end+residual_n*2+json_n:raise ValueError('Invalid weighted rig pose counts')
            coeff=_array('f',data[12:end]);residual=_array('h',data[end:end+residual_n*2]);meta=_json(data[end+residual_n*2:])
            if len(coeff)!=self.bone_count*12 or not all(math.isfinite(v) for v in coeff) or meta['frame_index']!=index:raise ValueError('Invalid weighted rig coefficients')
            if set(meta['legs'])!=set(self.legs) or not set(meta['support'])<=self.legs.keys():raise ValueError('Invalid weighted rig support IDs')
            for point in meta['markers'].values():
                if len(point)!=2 or not all(math.isfinite(v) for v in point):raise ValueError('Invalid weighted rig marker')
            self.pose_cache[key]=WeightedPose(key,coeff,residual,meta);self.io['pose_decodes']+=1
            # Logic, visual IK and water contact can seek different adjacent pose pairs.
            while len(self.pose_cache)>8:self.pose_cache.popitem(last=False)
        self.pose_cache.move_to_end(key);return self.pose_cache[key]

    def _interval(self,clip,seconds,*,view=None,heading=None,previous_view=None):
        if self.closed:raise RuntimeError('Weighted rig is closed')
        if clip not in self.clips or not math.isfinite(seconds):raise ValueError('Invalid weighted rig time/clip')
        view=view or select_view(self.views,0 if heading is None else heading,previous_view)
        track=self.clips[clip];time=max(0,seconds);times=track['sample_times'];count=track['count']
        if track['loop']:time%=track['duration']
        else:time=min(time,times[-1])
        first=max(0,min(count-1,bisect_right(times,time)-1));second=first+1
        if second>=count:second=0 if track['loop'] else first
        end=times[second] if second>first else track['duration'] if second!=first else times[first]
        u=(time-times[first])/max(1e-12,end-times[first]) if second!=first else 0
        return view,first,second,u

    def prefetch(self,clip,seconds,*,view=None,heading=None,previous_view=None):
        view,first,second,_=self._interval(clip,seconds,view=view,heading=heading,previous_view=previous_view)
        self.pose(view,clip,first);self.pose(view,clip,second)

    def sample(self,clip,seconds,*,view=None,heading=None,previous_view=None):
        view,first,second,u=self._interval(clip,seconds,view=view,heading=heading,previous_view=previous_view)
        a,b=self.pose(view,clip,first),self.pose(view,clip,second)
        mix=lambda x,y:[x[j]+(y[j]-x[j])*u for j in range(2)]
        metadata={'markers':{name:mix(p,b.metadata['markers'][name]) for name,p in a.metadata['markers'].items()},
            'legs':{tag:{joint:mix(p,b.metadata['legs'][tag][joint]) for joint,p in row.items()} for tag,row in a.metadata['legs'].items()},
            'support':tuple(a.metadata['support']),'depth_bounds':(min(a.metadata['depth_bounds'][0],b.metadata['depth_bounds'][0]),max(a.metadata['depth_bounds'][1],b.metadata['depth_bounds'][1]))}
        metadata['highlight_gain']=a.metadata.get('highlight_gain',1)+(b.metadata.get('highlight_gain',1)-a.metadata.get('highlight_gain',1))*u
        return WeightedSample(view,clip,a,b,u,metadata)

    def geometry_sample(self,clip,seconds,*,view=None,heading=None):
        view,first,second,u=self._interval(clip,seconds,view=view,heading=heading)
        return WeightedSample(view,clip,self.pose(view,clip,first),self.pose(view,clip,second),u,{})

    def reconstruct(self,pose,dll,out=None,*,coefficients=None):
        key=id(dll),pose.key[0]
        if key not in self.native_cache:self.native_cache[key]=NativeSkin(dll,self.bind[pose.key[0]],self.bone_ids,self.weights,self.bone_count,self.face_offsets,self.face_indices,self.source_index,self.manifest['xy_bu'])
        return self.native_cache[key](pose.coefficients if coefficients is None else coefficients,pose.residuals,out)

    def leg_corrections(self,sample,targets,*,previous_knees=None):
        a=array('f',sample.first.coefficients);b=array('f',sample.second.coefficients);resolved={};clamped=[]
        angle=lambda x,y:math.atan2(y[1]-x[1],y[0]-x[0])
        def apply(coeff,bones,old,new,theta):
            c,s=math.cos(theta),math.sin(theta);ox,oy=old[0]+self.pivot[0],old[1]+self.pivot[1];nx,ny=new[0]+self.pivot[0],new[1]+self.pivot[1]
            tx,ty=nx-c*ox+s*oy,ny-s*ox-c*oy
            for bone in bones:
                offset=bone*12
                for j in range(4):
                    x,y=coeff[offset+j],coeff[offset+4+j]
                    coeff[offset+j]=c*x-s*y+(tx if j==3 else 0)
                    coeff[offset+4+j]=s*x+c*y+(ty if j==3 else 0)
        for tag,target in targets.items():
            if tag not in self.legs:raise ValueError('Unknown weighted rig leg target')
            leg=sample.metadata['legs'][tag];root,knee,tip=leg['root'],leg['knee'],leg['tip'];l1,l2=math.dist(root,knee),math.dist(knee,tip)
            if min(l1,l2)<1e-5:clamped.append(tag);continue
            new_knee,new_tip,limited=solve_two_bone(root,target,l1,l2,previous_knee=(previous_knees or {}).get(tag,knee));group=self.legs[tag]
            for coeff in (a,b):
                apply(coeff,group['upper_bones'],root,root,angle(root,new_knee)-angle(root,knee))
                apply(coeff,group['lower_bones'],knee,new_knee,angle(new_knee,new_tip)-angle(knee,tip))
            resolved[tag]={'root':root,'knee':new_knee,'tip':new_tip}
            if limited:clamped.append(tag)
        return a,b,resolved,tuple(clamped)

    def close(self):
        if self.closed:return
        for name in ('bundle','archive_map','archive_file'):
            resource=getattr(self,name,None)
            if resource:resource.close()
        for name in ('pose_cache','native_cache','static','bind','projected_boxes','projected_box_buffers'):
            cache=getattr(self,name,None)
            if cache is not None:cache.clear()
        self.closed=True


class WeightedRigPlayer:
    """Explicit sampling adapter; the caller owns action selection, fixed ticks and game effects."""
    def __init__(self,folder,dll,*,rig=None):
        from PIL import Image
        self.owns_rig=rig is None;self.rig=WeightedRig(folder) if rig is None else rig
        if self.rig.closed:raise RuntimeError('Shared weighted rig is closed')
        self.dll=dll;self.gpu=None;self.tile=None;self.prepared=False
        self.previous_knees={};self.geometry=OrderedDict();self.view=None;self.sampled=None;self.coefficient_corrections=None;self.resolved={};self.clamped=()
        self.projected_bounders={};self.projected_key=None;self.projected_result=None
        if not hasattr(self.rig,'texture_rgba'):
            with Image.open(self.rig.texture_path) as image:self.rig.texture_rgba=image.convert('RGBA').tobytes();self.rig.texture_size=image.size
        self.base=self.rig.texture_rgba;self.base_size=self.rig.texture_size
    def enable_gpu(self,device):
        if self.gpu:return
        first=next(iter(self.rig.views));self.gpu=GpuRig(device,self.rig.canvas,self.base,self.base_size,self.rig.static[first],self.rig.indices,self.rig.part_ranges,style=self.rig.style)
        self.view_ids={first:0};resident={id(self.rig.static[first]):0}
        for view in self.rig.views:
            if view!=first:
                key=id(self.rig.static[view])
                if key not in resident:resident[key]=self.gpu.add_view(self.rig.static[view])
                self.view_ids[view]=resident[key]
    def kinematics(self,clip,seconds,*,view=None,heading=None,targets=None):
        sample=self.rig.sample(clip,seconds,view=view,heading=heading,previous_view=self.view)
        return self.apply_sample(sample,targets=targets)

    def apply_sample(self,sample,*,targets=None):
        self.view=sample.view;self.sampled=sample
        if targets:
            ca,cb,resolved,clamped=self.rig.leg_corrections(sample,targets,previous_knees=self.previous_knees);self.previous_knees={tag:p['knee'] for tag,p in resolved.items()}
            self.resolved,self.clamped=resolved,clamped
            self.coefficient_corrections=ca,cb
        else:self.coefficient_corrections=None;self.resolved=sample.metadata['legs'];self.clamped=()
        return sample
    def prepare(self,**lighting):
        self.prepared=False
        if self.sampled is None:raise RuntimeError('Weighted rig kinematics must run before prepare')
        sample=self.sampled;coeff=self.rig.draw_coefficients
        lighting.setdefault('highlight_gain',sample.metadata.get('highlight_gain',1.))
        lighting.setdefault('outline',self.rig.manifest['outline']['px'])
        # Geometry/normal assembly is render work; logic-only fixed ticks only update sockets and IK.
        ca,cb=self.coefficient_corrections or (sample.first.coefficients,sample.second.coefficients)
        keys=[]
        for pose,coefficients in ((sample.first,ca),(sample.second,cb)):
            # Pose arrays remain caller-visible; compare their actual bytes, never object IDs.
            key=(pose.key[0],coefficients.tobytes(),pose.residuals.tobytes());keys.append(key)
            if key not in self.geometry:self.geometry[key]=self.rig.reconstruct(pose,self.dll,coefficients=coefficients)
            self.geometry.move_to_end(key)
        self.a,self.b=(self.geometry[key] for key in keys)
        while len(self.geometry)>2:self.geometry.popitem(last=False)
        if self.gpu:self.gpu.prepare(self.view_ids[sample.view],self.a,self.b,sample.blend,coeff,coeff,**lighting)
        else:
            from PIL import Image
            raw=cpu_rig_materials(self.dll,self.rig.canvas,self.base,self.base_size,self.rig.static[sample.view],self.rig.indices,self.rig.part_ranges,self.a,self.b,sample.blend,coeff,coeff,outline=lighting['outline'],style=self.rig.style,highlight_gain=lighting['highlight_gain'])
            if self.tile:self.tile.close()
            self.tile=Image.frombytes('RGBA',self.rig.canvas,raw[:self.rig.canvas[0]*self.rig.canvas[1]*4])
        self.prepared=True
    def projected_bounds(self,padding=0.):
        """Conservative canvas-pixel bounds after current IK, before skinning.

        Includes max(authored outline, six-pixel Bloom), raster/float margin and any
        signed-int16 residual. padding adds extra nonnegative pixels. None forbids culling.
        Caller must use the same rounded paint origin; logic/colliders continue offscreen.
        """
        if self.sampled is None or self.rig.closed:return None
        from rig_bounds import NativeProjectedBounds
        sample=self.sampled;ca,cb=self.coefficient_corrections or (sample.first.coefficients,sample.second.coefficients)
        packed=self.rig.projected_box_buffers.get(sample.view)
        if not packed:return None
        try:
            views=tuple(memoryview(v) for v in (ca,cb,sample.first.residuals,sample.second.residuals))
            if any(not v.c_contiguous or v.ndim!=1 or v.itemsize!=width or v.format not in kinds
                   for v,width,kinds in zip(views,(4,4,2,2),(('f','<f','=f'),('f','<f','=f'),('h','<h','=h'),('h','<h','=h')))):return None
            streams=tuple(v.tobytes() for v in views)
        except (TypeError,ValueError):return None
        signature=(packed,*streams,sample.blend,self.rig.bone_count,self.rig.source_count,self.rig.manifest['outline']['px'],padding)
        if signature==self.projected_key:return self.projected_result
        key=(packed,self.rig.bone_count,self.rig.source_count,self.rig.manifest['outline']['px'])
        if key not in self.projected_bounders:
            if len(self.projected_bounders)>=16:self.projected_bounders.pop(next(iter(self.projected_bounders)))
            try:self.projected_bounders[key]=NativeProjectedBounds(self.dll,packed,self.rig.bone_count,self.rig.source_count,self.rig.manifest['outline']['px'])
            except (ValueError,TypeError,BufferError):return None
        # The cache key and calculation own the same snapshots, including mutable caller arrays.
        a,b,ra,rb=(array(kind,data) for kind,data in zip(('f','f','h','h'),streams))
        result=self.projected_bounders[key](a,b,sample.blend,ra,rb,padding)
        self.projected_key=signature;self.projected_result=result
        return result
    def paint(self,frame,origin):
        if not self.prepared:raise RuntimeError('Weighted rig prepare must run before paint')
        if self.gpu:self.gpu.paint(frame,origin)
        else:frame.alpha_composite(self.tile,tuple(map(round,origin)))
    def close(self):
        if self.gpu:self.gpu.close();self.gpu=None
        if self.tile:self.tile.close();self.tile=None
        self.geometry.clear();self.projected_bounders.clear();self.projected_key=None;self.projected_result=None;self.base=b''
        if self.owns_rig:self.rig.close()
