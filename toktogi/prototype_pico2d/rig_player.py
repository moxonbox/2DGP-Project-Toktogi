"""C211 animation adapter: phase stays simulation-owned; camera yaw only selects a view."""
from array import array
from pathlib import Path
import hashlib,json,math
from collections import OrderedDict
from PIL import Image
from rig2d import Rig2D,unwrap_heading,select_view
from gpu_rig import NativeReconstructor,GpuRig,cpu_rig_materials


class RigPlayer:
    def __init__(self,folder,*,rig=None):
        self.owns_rig=rig is None;self.rig=rig if rig is not None else Rig2D(folder);self.device=None;self.gpu=None;self.view=None
        self.prepared=None;self.pose_key=None;self.tile=None;self.targets={};self.last_actor=None;self.io_draw=0
        self.camera_yaw=0.;self.heading=0.;self.previous_direction=None;self.corrections={}
        from gpu_device import native_library
        self.dll=native_library()
        self.native={key:NativeReconstructor(self.dll,bind,self.rig.part_ranges,self.rig.source_index) for key,bind in self.rig.bind.items()}
        with Image.open(self.rig.texture_path) as image:
            with image.convert('RGBA') as rgba:self.base=rgba.tobytes();self.base_size=rgba.size
        self.marker_cache={};self.geometry=OrderedDict();self.geometry_static=()
        self.output_a=array('f',[0.])*(self.rig.vertex_count*3);self.output_b=array('f',self.output_a)
        self.stats={'renderer':'CPU rig reference','prepared':0,'draw_file_reads':0,'draw_png_decodes':0,'ik_clamped':0,'view_changes':0}

    def enable_gpu(self,device):
        if self.gpu:return
        self.device=device;first=next(iter(self.rig.views))
        self.gpu=GpuRig(device,self.rig.canvas,self.base,self.base_size,self.rig.static[first],self.rig.indices,self.rig.part_ranges)
        self.view_ids={first:0}
        for key in self.rig.views:
            if key!=first:self.view_ids[key]=self.gpu.add_view(self.rig.static[key])
        self.stats['renderer']='D3D11 projected 2D rig';self.prepared=None

    def timing(self,action):return self.rig.clips[action]['duration']

    def contact(self,action,side,marker='attack_socket'):
        clip=self.rig.clips[action];index=clip['event'] or 0
        key=(action,side,marker)
        if key not in self.marker_cache:
            pose=self.rig.pose('compat_right' if side=='right' else 'yaw_000',action,index)
            self.marker_cache[key]=(index/clip['fps'],tuple(pose.metadata['markers'][marker]))
        return self.marker_cache[key]

    def sample_actor(self,actor):
        clip=actor.action or 'idle_scan';age=actor.age
        if actor.turn.origin:
            clip=actor.turn.action;track=self.rig.clips[clip]
            age=actor.turn.progress*(track['count']-1)/track['fps'];angle=self.camera_yaw
            logical=(0. if actor.turn.origin>0 else 180.)+(180. if actor.turn.origin>0 else -180.)*actor.turn.progress
        else:
            angle=(self.rig.manifest['compat_yaw_degrees'] if actor.direction>0 else 0.)+self.camera_yaw
            logical=0. if actor.direction>0 else 180.
        self.heading=unwrap_heading(self.heading,logical,direction=actor.direction)
        actor.visual_heading=self.heading
        if clip not in self.rig.clips:raise ValueError('C211 action missing from rig: '+clip)
        key=select_view(self.rig.views,angle,self.view)
        if key!=self.view:self.stats['view_changes']+=1
        self.view=key
        return self.rig.sample(clip,age,view=key)

    def update_pose(self,actor):
        generation=getattr(actor,'pose_generation',0)
        if generation!=getattr(self,'actor_generation',None):self.reset();self.actor_generation=generation
        if self.last_root is not None and math.dist(self.last_root,(actor.x,actor.y))>4.:
            self.targets.clear();self.corrections.clear()
        self.last_root=(actor.x,actor.y)
        pose_key=(actor.action,actor.age,actor.direction,actor.turn.origin,getattr(actor.turn,'progress',0.),actor.x,actor.y,self.camera_yaw)
        if pose_key==self.pose_key:return
        sample=self.sample_actor(actor)
        pose=getattr(getattr(actor,'world',None),'physics',None)
        support=set(sample.metadata['support']) if pose and not getattr(actor,'vy',0.) and not getattr(actor,'in_water',False) else set()
        surface=pose._surface(actor.platform) if pose else None
        targets={}
        for tag in list(self.targets):
            if tag not in support:self.targets.pop(tag,None)
        for tag in support:
            foot=sample.metadata['legs'][tag]['tip']
            if tag not in self.targets:
                world=(actor.x+foot[0],actor.y+foot[1])
                self.targets[tag]=(actor.platform,surface.from_world(world) if surface else world)
            platform,point=self.targets[tag]
            if platform is not actor.platform:
                self.targets.pop(tag,None);continue
            world=surface.to_world(point) if surface else point
            targets[tag]=(world[0]-actor.x,world[1]-actor.y)
        post,resolved,clamped=self.rig.leg_corrections(sample,targets,previous_knees=self.corrections)
        # A target beyond the chain starts a new step; it never stretches a joint.
        for tag in clamped:self.targets.pop(tag,None)
        self.stats['ik_clamped']+=len(clamped);self.corrections={tag:row['knee'] for tag,row in resolved.items()}
        self.contact_sample=sample;self.resolved=resolved
        a,b=sample.first,sample.second
        self.pose_key=pose_key;self.pose_value=(sample,a,b,post)

    def prepare(self,actor,*,light=(-45.,87.),power=1.15,ambient=.25):
        request_key=(getattr(actor,'pose_generation',0),actor.action,actor.age,actor.direction,actor.turn.origin,getattr(actor.turn,'progress',0.),actor.x,actor.y,self.camera_yaw,light,power,ambient,bool(self.gpu))
        self.update_pose(actor)
        sample,a,b,post=self.pose_value;native=self.native[sample.view]
        static=(self.rig.bind[sample.view],self.rig.part_ranges,self.rig.source_index)
        if len(self.geometry_static)!=3 or any(memoryview(v).cast('B')!=saved for v,saved in zip(static,self.geometry_static)):
            self.geometry_static=tuple(v.tobytes() for v in static)
        keys=[(sample.view,self.geometry_static,p.coefficients.tobytes(),p.offsets.tobytes(),p.residuals.tobytes()) for p in (a,b)]
        request_key=(*request_key,tuple(keys),bytes(memoryview(post)) if post is not None else None)
        if request_key==self.prepared and (not self.gpu or self.gpu.prepared):return
        for key in list(self.geometry):
            if key not in keys:self.geometry.pop(key)
        for key,pose in zip(keys,(a,b)):
            if key not in self.geometry:
                out=next(v for v in (self.output_a,self.output_b) if all(v is not used for used in self.geometry.values()))
                self.geometry[key]=native(pose.coefficients,pose.offsets,pose.residuals,out)
        aa,bb=(self.geometry[k] for k in keys)
        if self.gpu:
            self.gpu.prepare(self.view_ids[sample.view],aa,bb,sample.blend,a.coefficients,b.coefficients,post_xy=post,
                             light=(light[0]+self.rig.pivot[0],light[1]-self.rig.pivot[1]),power=power,ambient=ambient,outline=1,emission=True,bloom=True)
        else:
            raw=cpu_rig_materials(self.dll,self.rig.canvas,self.base,self.base_size,self.rig.static[sample.view],
                                 self.rig.indices,self.rig.part_ranges,aa,bb,sample.blend,a.coefficients,b.coefficients,post_xy=post)
            if self.tile:self.tile.close()
            self.tile=Image.frombytes('RGBA',self.rig.canvas,raw[:self.rig.canvas[0]*self.rig.canvas[1]*4])
        self.prepared=request_key;self.stats['prepared']+=1

    def paint(self,frame,actor,camera):
        if self.prepared is None:raise RuntimeError('Rig pose must be prepared before draw')
        x,y=camera.point(actor.x,actor.y);origin=(round(x-self.rig.pivot[0]),round(y-self.rig.pivot[1]))
        if self.gpu:self.gpu.paint(frame,origin)
        else:frame.alpha_composite(self.tile,origin)

    def reset(self):
        self.targets.clear();self.corrections.clear();self.prepared=None;self.pose_key=None;self.view=None;self.heading=0.
        self.last_root=None;self.geometry.clear()

    def close(self):
        self.marker_cache.clear();self.geometry.clear();self.geometry_static=()
        if self.gpu:self.gpu.close();self.gpu=None
        if self.tile:self.tile.close();self.tile=None
        if self.owns_rig:self.rig.close()
