"""Metadata compatibility and effect-free actors over source-locked weighted 2D rigs."""
from pathlib import Path
import copy,hashlib,json,math
from PIL import Image
from weighted_rig import WeightedRigPlayer
from rig2d import unwrap_heading


class RigMetadata:
    def __init__(self,player):
        self.manifest=player.rig.manifest;self.clips=self.manifest['legacy_clips']
        self.fps=24;self.body_px=self.manifest['legacy_body_px'];self.cache={}
    def close(self):pass


class RigExtras:
    """Only timing and contacts survive the flipbook transition; no atlas is decoded."""
    def __init__(self,player):
        self.player=player;m=player.rig.manifest['legacy_extras'];self.fps=m['fps']
        self.stride=m['stride_bu'];self.scale=player.rig.manifest['scale']
        self.tracks={(action,view):track for action,views in m['clips'].items() for view,track in views.items()}
    def _sample(self,action,view,age):
        track=self.tracks[action,view];count=len(track['samples']);i=max(0,int(age*self.fps+1e-9))
        return track,i%count if track['loop'] else min(i,count-1)
    def duration(self,action,view):return len(self.tracks[action,view]['samples'])/self.fps
    def close(self):pass

class GalleryRig:
    """The old gallery clock and events, using the exact game-scale weighted pose."""
    def __init__(self,root,code,dll,device=None):
        self.player=WeightedRigPlayer(selected_folder(root,code),dll);self.rig=self.player.rig
        if device:self.player.enable_gpu(device)
        self.fps=24;self.body_px=self.rig.manifest['legacy_body_px']*self.rig.manifest['scale']
        self.clips=copy.deepcopy(self.rig.manifest['legacy_clips']);self.cache={}
        scale=self.rig.manifest['scale'];px,py=self.rig.pivot
        for clip in self.clips.values():
            for view,track in clip['views'].items():
                old=track['pivot'];track['pivot']=[px,py];track['size']=list(self.rig.canvas)
                for sample in track['samples']:
                    x0,y0,x1,y1=sample['bbox'];sample['bbox']=[(x0-old[0])*scale+px,(y0-old[1])*scale+py,(x1-old[0])*scale+px,(y1-old[1])*scale+py]
                    for marker in sample['markers'].values():marker['xy']=[(marker['xy'][0]-old[0])*scale+px,(marker['xy'][1]-old[1])*scale+py]
    def frame(self,clip,view,index,role='sprite'):
        if view not in ('left','right'):raise ValueError('Front/top authoring pitch is not a game yaw view')
        self.player.kinematics(clip,index/24,view='compat_right' if view=='right' else 'yaw_000');self.player.prepare()
        if self.player.gpu:
            with Image.frombytes('RGBA',self.rig.canvas,self.player.gpu.read()) as tile:image=tile.copy()
        else:image=self.player.tile.copy()
        return image,self.clips[clip]['views'][view]['samples'][index]
    def close(self):self.player.close()


def selected_folder(root,code):
    selection=json.loads(Path(__file__).with_name('enhance.source.json').read_bytes());row=selection['rigs'][code]
    relative=Path(row['path']);parts=relative.parts
    try:offset=parts.index('asset')
    except ValueError:raise ValueError('Rig selection must name an asset path')
    folder=(Path(root)/Path(*parts[offset+1:])).resolve()
    if not folder.is_relative_to(Path(root).resolve()):raise ValueError('Rig selection escapes mounted assets')
    if hashlib.sha256((folder/'manifest.json').read_bytes()).hexdigest()!=row['sha256']:raise ValueError('Rig selection checksum mismatch: '+code)
    return folder


class NpcRig:
    def __init__(self,root,code,dll):
        self.player=WeightedRigPlayer(selected_folder(root,code),dll);self.rig=self.player.rig
        self.code=code;self.camera_yaw=0.;self.heading=0.;self.targets={};self.pose_key=None;self.prepared_key=None
        self.metadata=self.extras=None
        self.contacts={}
        try:
            if self.rig.manifest['asset_id']!=code:raise ValueError('Selected NPC rig ID mismatch: '+code)
            if 'legacy_clips' in self.rig.manifest:
                self.metadata=RigMetadata(self.player);self.extras=RigExtras(self.player)
            else:
                for clip,track in self.rig.clips.items():
                    event=track['event']
                    if event is None:continue
                    for side,view in (('left','yaw_000'),('right','compat_right')):
                        pose=self.rig.pose(view,clip,event['sample'])
                        point=pose.metadata['markers'][event['marker']]
                        self.contacts[clip,side]=(event['time_s'],tuple(point))
            if code=='C221' or code in ('C212','C213','C222','C231','C241','C251','C271'):
                from core_hurt import CoreHurt
                groups=[(('thorax','abdomen'),'thorax'),(('head',),'head')] if code=='C221' else [(('body',),'body')]
                self.core_hurt=CoreHurt(self.rig,groups)
        except BaseException:
            self.player.close()
            raise
        self.stats={'renderer':'CPU weighted rig reference','draw_file_reads':0,'draw_png_decodes':0}

    def enable_gpu(self,device):
        self.player.enable_gpu(device);self.stats['renderer']='D3D11 weighted 2D rig';self.prepared_key=None

    def coordinates(self,actor,sample_index):
        default='rest_crouch' if self.code=='C281' else 'rest_on_surface'
        clip=actor.action or self.rig.manifest.get('idle',default);seconds=actor.age
        if actor.turn.origin:
            clip=actor.turn.action;seconds=actor.turn.progress*self.rig.clips[clip]['sample_times'][-1];angle=self.camera_yaw
            logical=(0 if actor.turn.origin>0 else 180)+(180 if actor.turn.origin>0 else -180)*actor.turn.progress
        else:
            angle=(self.rig.manifest['compat_yaw_degrees'] if actor.direction>0 else 0.)+self.camera_yaw
            logical=0 if actor.direction>0 else 180
            if self.code=='C221' and clip=='surface_walk':clip='surface_walk_cycle'
            elif self.code=='C221' and actor.action is not None:
                seconds=(sample_index(actor)+(actor.age*24)%1)/24
            if self.code=='C281':
                if getattr(actor,'bank_entry',None):clip='bank_exit';seconds=actor.bank_entry[-1]*16/.65/24
                elif clip=='swim':clip='swim_cycle'
                elif actor.action is not None:seconds=sample_index(actor)/24
            elif self.metadata is None and getattr(actor,'bank_entry',None):
                clip='bank_exit';seconds=actor.bank_entry[-1]
            if getattr(actor,'retraction',None):
                clip,first,last,elapsed=actor.retraction;seconds=round(first+(last-first)*min(1.,elapsed/.125))/24
        self.heading=unwrap_heading(self.heading,logical,direction=actor.direction);actor.visual_heading=self.heading
        return clip,seconds,angle

    def kinematics(self,actor,sample_index):
        generation=getattr(actor,'pose_generation',0)
        if generation!=getattr(self,'actor_generation',None):self.reset();self.actor_generation=generation
        if self.last_root is not None and math.dist(self.last_root,(actor.x,actor.y))>4.:
            self.targets.clear();self.player.previous_knees.clear()
        self.last_root=(actor.x,actor.y)
        key=(actor.action,actor.age,actor.direction,actor.turn.origin,actor.turn.progress,actor.x,actor.y,
             getattr(actor,'vy',0.),getattr(actor,'in_water',False),getattr(actor,'bank_entry',None),getattr(actor,'retraction',None),self.camera_yaw)
        if key==self.pose_key:return
        clip,seconds,angle=self.coordinates(actor,sample_index)
        sample=self.rig.sample(clip,seconds,heading=angle,previous_view=self.player.view)
        physics=getattr(getattr(actor,'world',None),'physics',None)
        support=set(sample.metadata['support']) if physics and not actor.vy and not actor.in_water and not actor.bank_entry else set()
        for name in list(self.targets):
            if name not in support:self.targets.pop(name,None)
        targets={}
        if support:
            surface=physics._surface(actor.platform)
            for name in support:
                foot=sample.metadata['legs'][name]['tip']
                if name not in self.targets:self.targets[name]=(actor.platform,surface.from_world((actor.x+foot[0],actor.y+foot[1])))
                platform,local=self.targets[name]
                if platform is not actor.platform:self.targets.pop(name,None);continue
                point=surface.to_world(local);targets[name]=(point[0]-actor.x,point[1]-actor.y)
        self.player.apply_sample(sample,targets=targets)
        for name in self.player.clamped:self.targets.pop(name,None)
        self.pose_key=key

    def prepare(self,actor,sample_index,*,light=(-45.,87.),power=1.15,ambient=.25):
        self.kinematics(actor,sample_index);key=(self.pose_key,light,power,ambient,bool(self.player.gpu))
        if key==self.prepared_key and (not self.player.gpu or self.player.gpu.prepared):return
        px,py=self.rig.pivot
        self.player.prepare(light=(light[0]+px,light[1]-py),power=power,ambient=ambient,emission=True,bloom=True)
        self.prepared_key=key

    def paint(self,frame,actor,camera):
        if self.prepared_key is None:raise RuntimeError('NPC rig must be prepared before drawing')
        x,y=camera.point(actor.x,actor.y);px,py=self.rig.pivot;self.player.paint(frame,(round(x-px),round(y-py)))

    def hurt_rows(self,actor,sample_index):
        from combat_shapes import NPC_HURT,hurt_row
        if not hasattr(self,'core_hurt'):return [hurt_row(NPC_HURT)]
        clip,seconds,angle=self.coordinates(actor,sample_index)
        # Logical turn belongs to the simulation; editor camera yaw never changes hits.
        sample=self.rig.geometry_sample(clip,seconds,heading=angle-self.camera_yaw)
        return self.core_hurt.rows(sample,self.rig.pivot)

    def collision_rows(self):
        result=[]
        for name,leg in getattr(self.player,'resolved',{}).items():
            for i,(a,b) in enumerate((('root','knee'),('knee','tip'))):
                result.append({'part_id':'Leg_'+name+'_'+str(i),'role':'Sense','kind':'capsule','a':leg[a],'b':leg[b],'radius':1.})
        sample=self.player.sampled
        if sample:
            ca,cb=self.player.coefficient_corrections or (sample.first.coefficients,sample.second.coefficients)
            u=sample.blend;px,py=self.rig.pivot
            for name,segment in self.rig.manifest.get('bone_segments',{}).items():
                off=segment['bone_index']*12
                c=[ca[off+i]+(cb[off+i]-ca[off+i])*u for i in range(12)]
                def point(p):return (sum(c[i]*p[i] for i in range(3))+c[3]-px,sum(c[4+i]*p[i] for i in range(3))+c[7]-py)
                result.append({'part_id':name,'role':'Sense','kind':'capsule','a':point(segment['a']),'b':point(segment['b']),
                    'radius':max(.5,segment['radius_px'])})
        return result

    def reset(self):
        self.targets.clear();self.player.previous_knees.clear();self.player.geometry.clear();self.player.sampled=None
        self.player.view=None;self.pose_key=None;self.prepared_key=None;self.heading=0.;self.last_root=None
    def close(self):self.player.close()

_SNAPSHOT_METHODS=tuple((name,getattr(NpcRig,name)) for name in ('hurt_rows','coordinates'))
