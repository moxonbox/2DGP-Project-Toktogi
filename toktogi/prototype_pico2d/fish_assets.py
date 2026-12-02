"""C261 weighted 2D rig; legacy timing/sockets remain simulation data, never PNG pages."""
from bisect import bisect_right
from pathlib import Path
from math import isfinite
from collections import OrderedDict
from PIL import Image
from rig_assets import selected_folder
from weighted_rig import WeightedRigPlayer
from gpu_device import native_library

ACTIONS=('surface_peek','surface_snap','breach_launch','airborne_arc','surface_fall','water_reentry')
HABITAT_ACTIONS=('hover_or_school','cruise','surface_submerge','turn','surface_rise','surface_gape','swallow','forage_cruise','evade_or_dive','out_of_water')
TRANSITIONS=('surface_rise','surface_submerge','evade_or_dive','swallow')
PASSES=('sprite','base','normal','ao','orm','emissive','depth','watermask')
SIZE=512
MAX_MEMORY=64*1024*1024

def fish_tracks(extra=()):
    for view in ('right','left') if extra else ('right',):
        for action in (*ACTIONS,*extra):
            for phase in ('pre','mid','end') if extra and action in TRANSITIONS else ('mid',):yield action,phase,view

class TurnMarkers:
    def __init__(self,owner):
        self.owner=owner;self.metadata=owner.rig.manifest['legacy_extras'];self.fps=self.metadata['fps'];self.tracks={}
        for action,views in self.metadata['clips'].items():
            for view,track in views.items():self.tracks[action,view]=track
    def markers(self,turn):
        track=self.tracks[turn.action,'arc'];samples=track['samples'];i=round(turn.progress*(len(samples)-1))
        return samples[i]['markers']
    def turn_frame(self,turn):
        self.owner.sample_turn(turn);self.owner.player.prepare()
        return self.owner.player.tile,self.owner.rig.pivot,self.markers(turn)
    def close(self):pass

class FishAssets:
    def __init__(self,asset_root=None,extra_actions=()):
        root=Path(asset_root) if asset_root is not None else Path(__file__).resolve().parents[2]/'asset'
        self.contact_geometry=OrderedDict();self.contact_generation=None;self.contact_had_previous=False;self.contact_static=()
        self.closed=False;self.player=None;self.frames=OrderedDict();self.tracks={};self.periods={};self.samples={};self.body_offsets={};self.memory_bytes=0
        try:
            self.player=WeightedRigPlayer(selected_folder(root,'C261'),native_library());self.rig=self.player.rig
            self.contact_indices=self.rig.indices.tobytes()
            from core_hurt import CoreHurt
            self.core_hurt=CoreHurt(self.rig,[(('head','spine_01','spine_02'),'spine_01'),(('spine_03','spine_04','tail_peduncle'),'spine_04')])
            inputs_bound=self.rig.source_count*34+self.rig.bone_count*48+self.rig.vertex_count*4
            self.contact_scratch_bytes=2*inputs_bound+self.rig.source_count*12+self.rig.vertex_count*88+65536
            self.manifest=m=self.rig.manifest['legacy_fish'];self.pivot=self.rig.pivot;self.base_signature=m['base_signature']
            for action,phase,view in fish_tracks(extra_actions):
                clip=m['clips'][f'male/{action}/{phase}'];rows=clip['views'][view]['samples'];key=action,phase,view
                self.periods[action,phase]=clip['duration'];self.samples[key]=[r['u'] for r in rows];self.tracks[key]=rows
                self.body_offsets[key]=[tuple(a-b for a,b in zip(r['markers']['body_ref']['xy'],r['markers']['mouth_tip']['xy'])) for r in rows]
            self.turns=TurnMarkers(self)
            self.metadata={k:m[k] for k in ('asset_id','revision','signature','base_signature','source_blend_sha256')}
            self.metadata.update(renderer='weighted 2D rig / D3D11 materials',draw_png_decodes=0)
        except BaseException:self.close();raise
    def enable_gpu(self,device):self.player.enable_gpu(device)
    def _index(self,action,u,direction,phase):
        if self.closed:raise RuntimeError('Fish assets are closed')
        key=action,phase,'right' if direction>0 else 'left'
        if key not in self.tracks or not isfinite(u):raise ValueError('Invalid fish action/progress')
        return key,max(0,bisect_right(self.samples[key],u)-1)
    def body_delta(self,action,u,direction=1,phase='mid'):
        key,i=self._index(action,u,direction,phase);return self.body_offsets[key][i]
    def body_offset(self,action,u):return self.body_delta(action,u)[1]
    def sample(self,action,u,direction=1,phase='mid'):
        self._index(action,u,direction,phase)
        clip=action+'__'+phase;track=self.rig.clips[clip]
        # An exact u=1 is the held final pose, including looped clips.
        seconds=min(max(0.,u),1.-1e-9)*track['duration']
        return self.player.kinematics(clip,seconds,view='compat_right' if direction>0 else 'yaw_000')
    def sample_turn(self,turn):
        clip=turn.action;end=self.rig.clips[clip]['sample_times'][-1]
        return self.player.kinematics(clip,turn.progress*end,view='yaw_000')
    def sample_actor(self,actor):
        if getattr(actor,'turn',None) and actor.turn.origin:return self.sample_turn(actor.turn)
        phase,u=actor.display_phase(actor.action,actor.clip_u) if hasattr(actor,'display_phase') else ('mid',actor.clip_u)
        return self.sample(actor.action,u,getattr(actor,'facing',1),phase)
    def anchor(self):
        px,py=self.pivot;p=self.player.sampled.metadata['markers']['mouth_tip'];return p[0]+px,p[1]+py
    def hurt_rows(self,actor):
        sample=self.sample_actor(actor)
        mouth=sample.metadata['markers']['mouth_tip']
        return self.core_hurt.rows(sample,(self.pivot[0]+mouth[0],self.pivot[1]+mouth[1]))

    def collision_rows(self,actor=None,*,detailed=False):
        from combat_shapes import FISH_HURT,FISH_REACH,hurt_row,attack_row
        if not detailed:
            rows=self.hurt_rows(actor) if actor is not None else [hurt_row(FISH_HURT)]
            if actor is not None and actor.phase=='attack' and not actor.struck:
                rows.append(attack_row((0.,0.),FISH_REACH))
            return rows
        sample=self.player.sampled;mouth=sample.metadata['markers']['mouth_tip']
        from rig_collision import RigSensors
        if not hasattr(self,'sensors'):self.sensors=RigSensors(self.rig,self.player.dll)
        a,b=self._contact_streams(sample)
        rows=self.sensors.rows(a,b,sample.blend,(self.pivot[0]+mouth[0],self.pivot[1]+mouth[1]))
        rows.extend(self.hurt_rows(actor) if actor is not None else [hurt_row(FISH_HURT)])
        if actor is not None and actor.phase=='attack' and not actor.struck:rows.append(attack_row((0.,0.),FISH_REACH))
        from collision_primitives import compact_rows
        return compact_rows(rows)
    def surface_contact_pose(self,actor):
        """Same weighted skin and pivot as drawing; no material pass or GPU readback."""
        from vfx import canonical
        sample=self.sample_actor(actor)
        generation=(id(actor),getattr(actor,'run_epoch',None),getattr(actor,'pose_generation',None))
        previous=getattr(actor,'fx_previous_pose',None)
        if generation!=self.contact_generation or previous is None and self.contact_had_previous:self.contact_geometry.clear()
        self.contact_generation=generation;self.contact_had_previous=previous is not None
        streams=self._contact_streams(sample)
        a,b=streams;u=sample.blend;mx,my=sample.metadata['markers']['mouth_tip'];px,py=self.rig.pivot
        from vfx_native import pose
        vertices=pose(a,b,u,(*actor.mouth,px,py,mx,my),stride=2)
        return {'geometry':canonical((self.rig.manifest['bundle_sha256'],sample.view)),
                'pose':(sample.first.key,sample.second.key,u),'vertices':vertices,'mouth':tuple(actor.mouth),'indices':self.contact_indices,
                'continuity':(getattr(actor,'run_epoch',None),getattr(actor,'pose_generation',None))}

    def _contact_streams(self,sample):
        streams=[]
        ca,cb=self.player.coefficient_corrections or (sample.first.coefficients,sample.second.coefficients)
        from vfx_native import skin_xy
        static=(self.rig.bind[sample.view],self.rig.bone_ids,self.rig.weights,self.rig.source_index)
        # Compare caller-visible buffers without copying; snapshot again only on mutation.
        if len(self.contact_static)!=4 or any(memoryview(value).cast('B')!=saved for value,saved in zip(static,self.contact_static)):
            self.contact_static=tuple(value.tobytes() for value in static)
        bind,bones,weights,mapping=self.contact_static
        for source,coefficients in ((sample.first,ca),(sample.second,cb)):
            inputs=(bind,bones,weights,coefficients.tobytes(),mapping,source.residuals.tobytes())
            key=(sample.view,self.rig.bone_count,*inputs)
            if key not in self.contact_geometry:
                value=skin_xy(*inputs[:3],self.rig.bone_count,*inputs[3:])
                while len(self.contact_geometry)>=2:self.contact_geometry.popitem(last=False)
                self.contact_geometry[key]=value
            self.contact_geometry.move_to_end(key);streams.append(self.contact_geometry[key])
        while len(self.contact_geometry)>2:self.contact_geometry.popitem(last=False)
        return streams

    def frame(self,action,u,direction=1,phase='mid'):
        self._index(action,u,direction,phase);u=max(0.,min(1.,u));key=action,u,direction,phase
        if key not in self.frames:
            self.sample(action,u,direction,phase);self.player.prepare()
            tile=Image.frombytes('RGBA',self.rig.canvas,self.player.gpu.read()) if self.player.gpu else self.player.tile.copy()
            self.frames[key]=(tile,self.anchor())
            while len(self.frames)>2:self.frames.popitem(last=False)[1][0].close()
            self.memory_bytes=sum(image.width*image.height*4 for image,_ in self.frames.values())
        self.frames.move_to_end(key);return self.frames[key]
    def close(self):
        if self.closed:return
        self.closed=True
        self.contact_geometry.clear();self.contact_generation=None;self.contact_had_previous=False;self.contact_static=()
        if self.player:self.player.close()
        for image,_ in self.frames.values():image.close()
        self.tracks.clear();self.frames.clear();self.memory_bytes=0
