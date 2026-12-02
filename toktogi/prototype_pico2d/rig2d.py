"""Source-locked projected 2D mesh animation; no authoring mesh, camera or video API."""
from array import array
from collections import OrderedDict
from dataclasses import dataclass
from io import BytesIO
import hashlib,json,math,re,struct,sys
from pathlib import Path
from zipfile import ZipFile


def _json(blob):
    def pairs(items):
        result={}
        for key,value in items:
            if key in result:raise ValueError('Duplicate rig metadata key')
            result[key]=value
        return result
    def invalid(value):raise ValueError('Nonfinite rig metadata')
    return json.loads(blob,object_pairs_hook=pairs,parse_constant=invalid)


def _typed(kind,blob):
    result=array(kind);result.frombytes(blob)
    if sys.byteorder!='little':result.byteswap()
    return result


def circular_distance(a,b):return abs((a-b+180)%360-180)


def select_view(views,heading,previous=None,hysteresis=3.):
    if not math.isfinite(heading) or not math.isfinite(hysteresis) or hysteresis<0:raise ValueError('Invalid rig heading')
    key=min(views,key=lambda name:(circular_distance(heading,views[name]['angle_degrees']),views[name]['angle_degrees']))
    if previous in views and circular_distance(heading,views[previous]['angle_degrees'])<=circular_distance(heading,views[key]['angle_degrees'])+2*hysteresis:
        return previous
    return key


def unwrap_heading(current,target,*,direction=1):
    if not all(math.isfinite(v) for v in (current,target)):raise ValueError('Invalid heading')
    delta=(target-current+180)%360-180
    if abs(delta+180)<1e-9:delta=180 if direction>=0 else -180
    return current+delta


def solve_two_bone(root,target,l1,l2,*,bend=1,previous_knee=None):
    if not all(math.isfinite(v) for v in (*root,*target,l1,l2)) or min(l1,l2)<=0:raise ValueError('Invalid IK chain')
    dx,dy=target[0]-root[0],target[1]-root[1];distance=math.hypot(dx,dy)
    angle=math.atan2(dy,dx) if distance>1e-9 else (math.atan2(previous_knee[1]-root[1],previous_knee[0]-root[0]) if previous_knee else 0.)
    clamped=max(abs(l1-l2)+1e-6,min(l1+l2-1e-6,distance))
    a=math.acos(max(-1.,min(1.,(l1*l1+clamped*clamped-l2*l2)/(2*l1*clamped))))
    if previous_knee:
        sign=dx*(previous_knee[1]-root[1])-dy*(previous_knee[0]-root[0])
        if abs(sign)>1e-7:bend=1 if sign>0 else -1
    theta=angle+(a if bend>=0 else -a)
    knee=(root[0]+l1*math.cos(theta),root[1]+l1*math.sin(theta))
    tip=(root[0]+clamped*math.cos(angle),root[1]+clamped*math.sin(angle))
    return knee,tip,abs(distance-clamped)>1e-5


@dataclass(frozen=True)
class Pose:
    key: tuple
    coefficients: array
    offsets: array
    residuals: array
    metadata: dict


@dataclass(frozen=True)
class Sample:
    view: str
    clip: str
    first: Pose
    second: Pose
    blend: float
    metadata: dict


class Rig2D:
    def __init__(self,folder,*,source_sha256=None):
        self.folder=Path(folder).resolve();self.closed=False;self.pose_cache=OrderedDict();self.io={'member_reads':0,'pose_decodes':0}
        self.manifest=_json((self.folder/'manifest.json').read_bytes());m=self.manifest
        if m.get('schema')!='toktogi.rig2d/2' or m.get('asset_id')!='C211' or m.get('coefficient_stride') not in (19,21):raise ValueError('Unsupported projected rig schema')
        if source_sha256 is not None and m['source_sha256']!=source_sha256:raise ValueError('Rig source mismatch')
        self.coefficient_stride=m['coefficient_stride'];self.source_count=m['source_count'];self.vertex_count=m['vertex_count'];self.part_count=m['part_count'];self.index_count=m['index_count']
        if not (0<self.source_count<=100000 and 0<self.vertex_count<=200000 and 0<self.part_count<=256 and 0<self.index_count<=1000000):raise ValueError('Excessive or empty rig geometry')
        self.canvas=tuple(m['canvas']);self.pivot=tuple(m['pivot']);self.parts=m['parts'];self.views=m['views'];self.clips=m['clips'];self.legs=m['legs']
        if len(self.parts)!=self.part_count or len({p['name'] for p in self.parts})!=self.part_count:raise ValueError('Invalid rig part IDs')
        if not 4<=len(self.views)<=16 or not self.clips or len(self.clips)>64:raise ValueError('Invalid rig view/clip count')
        if any(not re.fullmatch('[A-Za-z0-9_]+',key) for key in (*self.views,*self.clips)):raise ValueError('Unsafe rig identifier')
        if len(self.canvas)!=2 or any(type(v) is not int or not 1<=v<=2048 for v in self.canvas) or len(self.pivot)!=2 or not all(math.isfinite(v) for v in self.pivot):raise ValueError('Invalid rig canvas')
        for view in self.views.values():
            if not math.isfinite(view['angle_degrees']):raise ValueError('Invalid view angle')
        for clip in self.clips.values():
            if type(clip['count']) is not int or not 1<=clip['count']<=4096 or not math.isfinite(clip['fps']) or clip['fps']<=0 or abs(clip['duration']-clip['count']/clip['fps'])>1e-7:raise ValueError('Invalid rig timing')
            if clip['event'] is not None and (type(clip['event']) is not int or not 0<=clip['event']<clip['count']):raise ValueError('Invalid rig event')
        texture=self.folder/m['texture'];bundle=self.folder/m['bundle']
        if not texture.resolve().is_relative_to(self.folder) or not bundle.resolve().is_relative_to(self.folder):raise ValueError('Rig source path escapes bundle')
        self.texture_path=texture
        if hashlib.sha256(texture.read_bytes()).hexdigest()!=m['texture_sha256']:raise ValueError('Rig texture hash mismatch')
        blob=bundle.read_bytes()
        if hashlib.sha256(blob).hexdigest()!=m['bundle_sha256']:raise ValueError('Rig bundle hash mismatch')
        self.compressed_bytes=len(blob);self._bytes=BytesIO(blob);self.bundle=ZipFile(self._bytes)
        entries=self.bundle.infolist()
        if len(entries)!=len({e.filename for e in entries}) or set(self.bundle.namelist())!=set(m['files']):raise ValueError('Rig entries differ from source lock')
        for entry in entries:
            if entry.is_dir() or entry.flag_bits&1 or entry.file_size>16*1024*1024 or entry.filename.startswith('/') or '..' in entry.filename.split('/'):raise ValueError('Invalid rig member')
            if hashlib.sha256(self.bundle.read(entry.filename)).hexdigest()!=m['files'][entry.filename]:raise ValueError('Rig member hash mismatch')
        self.indices=_typed('I',self._read('topology/indices.bin'));self.source_index=_typed('I',self._read('topology/source_index.bin'));self.part_ranges=_typed('I',self._read('topology/parts.bin'))
        if len(self.indices)!=self.index_count or self.index_count%3 or len(self.source_index)!=self.vertex_count or len(self.part_ranges)!=4*self.part_count or max(self.indices)>=self.vertex_count or max(self.source_index)>=self.source_count:raise ValueError('Invalid rig topology bounds')
        source_end=index_end=0
        for pi,part in enumerate(self.parts):
            a,n,b,count=self.part_ranges[pi*4:pi*4+4]
            if list((a,n,b,count))!=part['ranges'] or a!=source_end or b!=index_end or not n or not count or count%3:raise ValueError('Noncontiguous rig part ranges')
            if any(not a<=self.source_index[i]<a+n for i in self.indices[b:b+count]):raise ValueError('Triangle references a different rig part')
            source_end=a+n;index_end=b+count
        if source_end!=self.source_count or index_end!=self.index_count:raise ValueError('Incomplete rig part ranges')
        self.static={};self.bind={}
        for key,row in self.views.items():
            self.static[key]=_typed('f',self._read(row['static']));self.bind[key]=_typed('f',self._read(row['bind']))
            if len(self.static[key])!=self.vertex_count*7 or len(self.bind[key])!=self.source_count*3 or not all(math.isfinite(v) for v in (*self.static[key],*self.bind[key])):raise ValueError('Invalid rig view streams')
            for start in range(0,len(self.static[key]),7):
                u,v,_,_,_,rough,eye=self.static[key][start:start+7]
                if not (0<=u<=1 and 0<=v<=1 and 0<=rough<=1 and eye in (0,1)):raise ValueError('Invalid UV/material data')
        self.io={'member_reads':0,'pose_decodes':0}

    def _read(self,name):
        if self.closed:raise RuntimeError('Rig is closed')
        self.io['member_reads']+=1
        return self.bundle.read(name)

    def pose(self,view,clip,index):
        if view not in self.views or clip not in self.clips or type(index) is not int or not 0<=index<self.clips[clip]['count']:raise ValueError('Unknown rig pose')
        key=(view,clip,index)
        if key not in self.pose_cache:
            data=self._read(f'poses/{view}/{clip}/{index:03}.bin')
            if len(data)<12:raise ValueError('Truncated rig pose')
            parts,residual_count,metadata_bytes=struct.unpack_from('<3I',data)
            n=self.part_count;stride=self.coefficient_stride;start=12
            if parts!=n or residual_count>2*self.source_count:raise ValueError('Invalid rig pose counts')
            end=start+n*stride*4;coefs=_typed('f',data[start:end]);start=end
            end=start+n*4;offsets=_typed('i',data[start:end]);start=end
            end=start+residual_count*2;residuals=_typed('h',data[start:end]);start=end
            if len(data)!=start+metadata_bytes or len(coefs)!=n*stride or len(offsets)!=n or len(residuals)!=residual_count or not all(math.isfinite(v) for v in coefs):raise ValueError('Malformed rig pose streams')
            if stride==21 and (residual_count or any(o!=-1 for o in offsets)):raise ValueError('Depth-weight rig must not retain vertex residuals')
            for pi,offset in enumerate(offsets):
                if offset<0:
                    if offset!=-1:raise ValueError('Invalid rig correction offset')
                elif offset+2*self.part_ranges[4*pi+1]>len(residuals):raise ValueError('Rig correction outside stream')
            metadata=_json(data[start:])
            if metadata['frame_index']!=index or set(metadata['legs'])!=set(self.legs) or not set(metadata['support'])<=self.legs.keys():raise ValueError('Invalid rig contact metadata')
            for point in metadata['markers'].values():
                if len(point)!=2 or not all(math.isfinite(v) for v in point):raise ValueError('Invalid rig marker')
            for leg in metadata['legs'].values():
                if set(leg)!= {'root','knee','tip'} or any(len(p)!=2 or not all(math.isfinite(v) for v in p) for p in leg.values()):raise ValueError('Invalid rig joint metadata')
            self.pose_cache[key]=Pose(key,coefs,offsets,residuals,metadata);self.io['pose_decodes']+=1
            while len(self.pose_cache)>2:self.pose_cache.popitem(last=False)
        self.pose_cache.move_to_end(key)
        return self.pose_cache[key]

    def sample(self,clip,seconds,*,view=None,heading=None,previous_view=None):
        if clip not in self.clips or not math.isfinite(seconds):raise ValueError('Invalid rig sample time/clip')
        view=view if view is not None else select_view(self.views,0. if heading is None else heading,previous_view)
        track=self.clips[clip];frame=max(0.,seconds)*track['fps'];count=track['count']
        if track['loop']:frame%=count
        else:frame=min(frame,count-1)
        first=int(frame);second=(first+1)%count if track['loop'] else min(first+1,count-1);u=frame-first
        a,b=self.pose(view,clip,first),self.pose(view,clip,second)
        mix=lambda x,y:[x[i]+(y[i]-x[i])*u for i in range(2)]
        metadata={'markers':{name:mix(p,b.metadata['markers'][name]) for name,p in a.metadata['markers'].items()},
                  'legs':{tag:{joint:mix(p,b.metadata['legs'][tag][joint]) for joint,p in row.items()} for tag,row in a.metadata['legs'].items()},
                  'support':tuple(a.metadata['support']),'depth_bounds':(min(a.metadata['depth_bounds'][0],b.metadata['depth_bounds'][0]),max(a.metadata['depth_bounds'][1],b.metadata['depth_bounds'][1]))}
        return Sample(view,clip,a,b,u,metadata)

    def reconstruct(self,pose,native=None):
        bind=self.bind[pose.key[0]]
        if native is not None:return native(bind,self.part_ranges,pose.coefficients,pose.offsets,pose.residuals,self.source_index)
        sources=array('f',[0.])*(self.source_count*3);stride=self.coefficient_stride
        for pi in range(self.part_count):
            start,count,_,_=self.part_ranges[pi*4:pi*4+4];c=pose.coefficients[pi*stride:(pi+1)*stride];offset=pose.offsets[pi]
            for vertex in range(start,start+count):
                x,y,z=bind[vertex*3:vertex*3+3]
                if stride==21:px=c[0]*x+c[1]*y+c[2]*z+c[3];py=c[4]*x+c[5]*y+c[6]*z+c[7]
                else:
                    px=c[0]*x+c[1]*y+c[2];py=c[3]*x+c[4]*y+c[5]
                    if offset>=0:
                        px+=pose.residuals[offset+2*(vertex-start)]/64;py+=pose.residuals[offset+2*(vertex-start)+1]/64
                d=stride-4;pz=c[d]*x+c[d+1]*y+c[d+2]*z+c[d+3]
                sources[vertex*3:vertex*3+3]=array('f',(px,py,pz))
        output=array('f')
        for index in self.source_index:output.extend(sources[index*3:index*3+3])
        return output

    def leg_corrections(self,sample,targets,*,previous_knees=None):
        post=array('f',(v for _ in self.parts for v in (1,0,0,0,1,0)));resolved={};clamped=[]
        def angle(a,b):return math.atan2(b[1]-a[1],b[0]-a[0])
        def transform(old,new,theta):
            c,s=math.cos(theta),math.sin(theta);ox,oy=old[0]+self.pivot[0],old[1]+self.pivot[1];nx,ny=new[0]+self.pivot[0],new[1]+self.pivot[1]
            return array('f',(c,-s,nx-c*ox+s*oy,s,c,ny-s*ox-c*oy))
        for tag,target in targets.items():
            if tag not in self.legs:raise ValueError('Unknown rig leg target')
            leg=sample.metadata['legs'][tag];root,knee,tip=leg['root'],leg['knee'],leg['tip']
            l1=math.dist(root,knee);l2=math.dist(knee,tip)
            if min(l1,l2)<1e-5:clamped.append(tag);continue
            new_knee,new_tip,limited=solve_two_bone(root,target,l1,l2,previous_knee=(previous_knees or {}).get(tag,knee))
            upper=transform(root,root,angle(root,new_knee)-angle(root,knee));lower=transform(knee,new_knee,angle(new_knee,new_tip)-angle(knee,tip))
            for pi in self.legs[tag]['upper']:post[pi*6:pi*6+6]=upper
            for pi in self.legs[tag]['lower']:post[pi*6:pi*6+6]=lower
            resolved[tag]={'root':root,'knee':new_knee,'tip':new_tip}
            if limited:clamped.append(tag)
        return post,resolved,tuple(clamped)

    def close(self):
        if not self.closed:
            self.bundle.close();self._bytes.close();self.pose_cache.clear();self.static.clear();self.bind.clear();self.closed=True
