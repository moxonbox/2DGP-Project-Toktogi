"""Effect-free F2 sampling with game timing and a separate mutable preview pose."""
from types import SimpleNamespace
from pathlib import Path
import json
from PIL import Image,ImageChops,ImageFilter
from motion import Track
from rig_player import RigPlayer


class RigPreview:
    def __init__(self,renderer,models=None):
        self.models=models or {};self.renderer=renderer;self.players={};self.tracks={};self.views={};self.rows={};self.catalog={};self.info={};self.last_samples={};self.collision_samples={}
        selection=json.loads(Path(__file__).with_name('enhance.source.json').read_bytes())
        for code,row in {**selection['rigs'],**selection.get('procedural_rigs',{})}.items():
            folder=(Path(__file__).parent/row['path']).resolve();m=self.models[code].manifest if code in self.models else json.loads((folder/'manifest.json').read_bytes())
            self.rows[code]=folder;self.views[code]=list(m['views'])
            self.info[code]={key:m[key] for key in ('schema','canvas','pivot','clips','views')}
            aliases={'surface_walk':'surface_walk_cycle'} if code=='C221' else {'swim':'swim_cycle'} if code=='C281' else {}
            for original,track in m['clips'].items():
                clip=aliases.get(original,original);self.add(code,original,clip,m['clips'][clip])
                if original in aliases:self.add(code,'source_'+original,original,track)

    def add(self,code,label,clip,track):
        name=f'rig/{code}/{label}';n=track['count'];times=track.get('sample_times',[i/track['fps'] for i in range(n)])
        duration=.55 if clip.startswith('turn_') else .65 if clip=='bank_exit' else track['duration']
        if clip.startswith('turn_'):
            points=[t/max(1e-9,times[-1])*.55 for t in times]
            ends=[(a+b)/2 for a,b in zip(points,points[1:])]+[.55]
            durations=[a-b for a,b in zip(ends,[0.,*ends[:-1]])]
        elif clip=='bank_exit':
            points=[t*24/16*.65 for t in times]
            ends=[(a+b)/2 for a,b in zip(points,points[1:])]+[.65]
            durations=[b-a for a,b in zip([0.,*ends[:-1]],ends)]
        else:
            points=times
            ends=([(.5*(a+b)) for a,b in zip(times,times[1:])]+[duration]) if times[-1]>=duration-1e-9 else [*times[1:],duration]
            durations=[b-a for a,b in zip([0.,*ends[:-1]],ends)]
        self.catalog[name]={'code':code,'clip':clip,'times':points,'duration':duration}
        for view in self.views[code]:self.tracks[name,view]=Track([(name,view,i) for i in range(n)],durations,track['loop'])

    @property
    def names(self):return list(self.catalog)
    def canvas(self,code):return tuple(self.info[code]['canvas'])
    def pivot(self,code):return tuple(self.info[code]['pivot'])
    def key_time(self,name,index):return self.catalog[name]['times'][index]

    def player(self,code):
        if code not in self.players:
            schema=self.info[code]['schema']
            if schema=='toktogi.rig2d/2':player=RigPlayer(self.rows[code],rig=self.models.get(code))
            elif schema=='toktogi.weighted-rig2d/1':
                from gpu_device import native_library
                from weighted_rig import WeightedRigPlayer
                player=WeightedRigPlayer(self.rows[code],native_library(),rig=self.models.get(code))
            else:
                from procedural_rig import ProceduralRig
                player=ProceduralRig(self.actor(code,None,0.,0.))
            if hasattr(self.renderer,'device'):player.enable_gpu(self.renderer.device)
            self.players[code]=player
        return self.players[code]

    @staticmethod
    def actor(code,clip,seconds,yaw):
        return SimpleNamespace(code=code,action=clip,age=seconds,x=96.,y=128.,direction=1,camera_yaw=yaw,
            turn=SimpleNamespace(origin=0,progress=0.),platform=SimpleNamespace(y=128.),web='ready',web_x=96.,web_y=128.,
            vy=0.,in_water=False,bank_entry=None,retraction=None,landing_clip=False)

    def render(self,key,seconds,mode,light,power,ambient=.115,*,emission=True,bloom=False,roughness=None,metallic=None,flat_normal=False,direct=False):
        name,view,index=key;row=self.catalog[name];code,clip=row['code'],row['clip'];p=self.player(code);schema=self.info[code]['schema']
        if clip.startswith('turn_'):
            track=self.info[code]['clips'][clip];times=track.get('sample_times',[i/track['fps'] for i in range(track['count'])]);seconds=min(1.,seconds/.55)*times[-1]
        elif clip=='bank_exit':seconds=min(.65,seconds)*16/.65/24
        options=dict(light=light,power=power,ambient=ambient,lit=mode=='lit',emission=emission,bloom=bloom,
            roughness=-1 if roughness is None else roughness,metallic=-1 if metallic is None else metallic,flat_normal=flat_normal)
        if schema=='toktogi.rig2d/2':
            sample=p.rig.sample(clip,seconds,view=view);a,b=sample.first,sample.second
            self.last_samples[code]=sample.metadata;self.collision_samples[code]=sample
            aa=p.native[view](a.coefficients,a.offsets,a.residuals,p.output_a);bb=p.native[view](b.coefficients,b.offsets,b.residuals,p.output_b)
            if p.gpu:p.gpu.prepare(p.view_ids[view],aa,bb,sample.blend,a.coefficients,b.coefficients,**options)
            else:
                from gpu_rig import cpu_rig_materials
                raw=cpu_rig_materials(p.dll,p.rig.canvas,p.base,p.base_size,p.rig.static[view],p.rig.indices,p.rig.part_ranges,aa,bb,sample.blend,a.coefficients,b.coefficients)
        elif schema=='toktogi.weighted-rig2d/1':
            sample=p.kinematics(clip,seconds,view=view);self.last_samples[code]=sample.metadata;self.collision_samples[code]=sample;p.prepare(**options)
        else:
            actor=self.actor(code,clip,seconds,self.info[code]['views'][view]['angle_degrees']);p.prepare(actor,light=(light[0]-96,light[1]+128),power=power,ambient=ambient);self.collision_samples[code]=actor
            if not p.gpu:
                from gpu_device import native_library
                from gpu_rig import cpu_rig_materials
                p.prepare_geometry()
                raw=cpu_rig_materials(native_library(),(192,192),p.base,(len(p.palette),1),p.static,p.indices,p.ranges,p.positions,p.positions,0,p.coeff,p.coeff,outline=0)
        gpu=getattr(p,'gpu',None);size=self.canvas(code)
        if gpu:
            if direct and mode=='lit':return gpu
            if mode=='lit':result=Image.frombytes('RGBA',size,gpu.read())
            else:
                maps=gpu.materials();coverage=maps['base'].getchannel('A');result=maps.pop(mode if mode!='outline' else 'sprite')
                for image in maps.values():image.close()
        elif schema=='toktogi.weighted-rig2d/1' and mode in ('lit','sprite'):result=p.tile.copy()
        else:
            if schema=='toktogi.weighted-rig2d/1':
                from gpu_rig import cpu_rig_materials
                raw=cpu_rig_materials(p.dll,size,p.base,p.base_size,p.rig.static[view],p.rig.indices,p.rig.part_ranges,p.a,p.b,p.sampled.blend,p.rig.draw_coefficients,p.rig.draw_coefficients,outline=p.rig.manifest['outline']['px'],style=p.rig.style)
            channel={'lit':0,'sprite':0,'base':1,'normal':2,'rm':3,'emissive':4,'outline':0}[mode];n=size[0]*size[1]*4
            result=Image.frombytes('RGBA',size,raw[channel*n:(channel+1)*n])
            with Image.frombytes('RGBA',size,raw[n:2*n]) as base:coverage=base.getchannel('A')
        if mode in ('normal','rm','emissive'):result.putalpha(coverage)
        if 'coverage' in locals():coverage.close()
        if mode=='outline':
            with result.getchannel('A') as alpha:
                with alpha.filter(ImageFilter.MinFilter(3)) as inside:edge=ImageChops.subtract(alpha,inside)
            result.close();result=Image.new('RGBA',size,(34,49,59,0));result.putalpha(edge);edge.close()
        return result

    def draw_overlay(self,frame,key,origin,scale):
        from PIL import ImageDraw
        code=self.catalog[key[0]]['code'];px,py=self.pivot(code);draw=ImageDraw.Draw(frame)
        def screen(point):return (round(origin[0]+point[0]*scale),round(origin[1]+point[1]*scale))
        meta=self.last_samples.get(code,{})
        for tag,leg in meta.get('legs',{}).items():
            point=screen((px+leg['tip'][0],py+leg['tip'][1]));r=max(1,scale)
            draw.ellipse((point[0]-r,point[1]-r,point[0]+r,point[1]+r),fill=(212,238,163) if tag in meta.get('support',()) else (245,156,125))
        for name,point in meta.get('markers',{}).items():
            if name in ('mouth','mouth_tip','attack_socket','tongue_tip'):
                x,y=screen((px+point[0],py+point[1]));r=2*scale;draw.ellipse((x-r,y-r,x+r,y+r),outline=(142,213,235),width=1)
        if code!='C261':
            a,b=screen((px-14,py-27)),screen((px+14,py+1));draw.rectangle((*a,*b),outline=(245,170,150),width=1)

    def close(self):
        for player in self.players.values():player.close()
        self.players.clear()
