"""Authored leaf responses on fixed gameplay support lines."""
from pathlib import Path
from math import isfinite
from PIL import Image
from environment import read_png
from materials import _json,PASSES
from lighting import fields,shade
from sprite_renderer import SRGB

REVISION='leaf-r01'
CODES=('A13','A14','A15')
DURATION=20/60

def asset_directories(root):
    for code in CODES:
        folders=sorted((root/'A').glob(code+'_*'))
        if len(folders)!=1:raise ValueError('Missing or ambiguous leaf asset '+code)
        yield folders[0]

def step_contacts(game):
    for platform in game.world.course.platforms:
        key=game.world.platform_ids[id(platform)]
        if getattr(game.world,'surface_art',{}).get(key,{}).get('asset') not in CODES:continue
        held,start,direction=game.leaf_contacts.get(key,(False,None,1))
        if start is not None and game.time-start>=DURATION:start=None
        inside=game.support is platform
        if inside and not held and start is None:
            start=game.time;direction=-1 if game.x<(platform.x0+platform.x1)/2 else 1
        game.leaf_contacts[key]=(inside,start,direction)

class LeafArt:
    def __init__(self,root,code,platform,key,yaw):
        from stage_world import world_light
        folder,=tuple(f for f in asset_directories(root) if f.name.startswith(code+'_'))
        directory=folder/'2D'/REVISION
        m=_json((directory/'manifest.json').read_bytes())
        if (m['schema']!='toktogi_leaf/1' or m['revision']!=REVISION or m['folder_id']!=code
                or tuple(m['pass_order'])!=PASSES or m['filter']!='nearest' or m['mirror_allowed'] is not False
                or m['food_enabled'] is not False or m['normal_space']!='camera_R_right_G_up_B_toward_camera'
                or m['coverage_channel']!='base.alpha' or type(yaw) is not int or yaw not in range(0,360,30)):
            raise ValueError('Unsupported leaf contract '+code)
        w,h=m['cell_size']
        if not all(type(v)is int and 0<v<=1024 for v in (w,h)):raise ValueError('Invalid leaf cell size')
        self.code,self.key,self.frames=code,key,{}
        self.host=None
        self.times=tuple(row[0] for row in m['motion_samples'])
        if (len(self.times)!=5 or self.times[0]!=0 or self.times[-1]!=DURATION
                or not all(isfinite(t) for t in self.times) or not all(a<b for a,b in zip(self.times,self.times[1:]))):
            raise ValueError('Invalid leaf motion times')
        view=m['rotation_views'][str(yaw)]
        rows={(c['clip'],c['sample']):c for c in m['cells'] if c['view']==view}
        expected={('rest',0)}|{(clip,n) for clip in ('contact_negative','contact_positive') for n in (1,2,3)}
        if set(rows)!=expected:raise ValueError('Missing leaf response cells')
        start=rows['rest',0];anchor=start['anchors']['support_center']['xy']
        size=(round(platform.x1-platform.x0),max(1,round(h*(platform.x1-platform.x0)/w)))
        ratio=size[0]/w,size[1]/h
        origin=(round((platform.x0+platform.x1)/2-anchor[0]*ratio[0]),round(platform.y-anchor[1]*ratio[1]))
        cx=round((platform.x0+platform.x1)/2)-origin[0]
        cy=platform.y-origin[1]
        requested_cy=cy
        self.positive_right=start['anchors']['support_right']['xy'][0]>=start['anchors']['support_left']['xy'][0]
        # One rest-derived transform applies to every response. Frame selection cannot move support geometry.
        with read_png(directory,start,(w,h*5)) as packed:
            with packed.crop((0,0,w,h)).resize(size,Image.Resampling.NEAREST) as rest:
                nearest=next((y for d in range(16) for y in (cy+d,cy-d) if 0<=y<rest.height and rest.getpixel((cx,y))[3]),None)
                if nearest is None:raise ValueError('Leaf support anchor is transparent')
                origin=(origin[0],origin[1]+cy-nearest);cy=nearest
                with rest.crop((0,cy,rest.width,cy+1)) as strip:alpha=strip.getchannel('A').tobytes()
        lo=alpha.rfind(b'\0',0,cx)+1;hi=alpha.find(b'\0',cx)
        if hi<0:hi=size[0]
        left=platform.x0-min(lo,9);right=platform.x1+1+min(size[0]-hi,9)
        src=(0,lo,cx,hi,size[0]);dst=(left,platform.x0,round((platform.x0+platform.x1)/2),platform.x1+1,right)
        self.binding={'asset':code,'view':view,'anchor':'support_center','anchor_pixel_adjust':cy-requested_cy,'support':[platform.x0,platform.x1,platform.y],'support_policy':m['support_policy']}
        light=world_light((platform.x0+platform.x1)/2)
        try:
            for key,row in rows.items():
                if row['anchors']['support_center']['xy']!=anchor:raise ValueError('Leaf support moved in authored pose')
                with read_png(directory,row,(w,h*5)) as packed:
                    maps={name:packed.crop((0,i*h,w,(i+1)*h)).resize(size,Image.Resampling.NEAREST) for i,name in enumerate(PASSES)}
                try:
                    inputs=fields(maps,(),SRGB)
                    with shade(inputs,light[0]-origin[0],origin[1]-light[1],None,None,1.12,True,.24,1.) as tile:
                        result=Image.new('RGBA',(right-left,tile.height))
                        for a,b,x,z in zip(src,src[1:],dst,dst[1:]):
                            if z>x:
                                with tile.resize((z-x,tile.height),Image.Resampling.NEAREST,box=(a,0,b,tile.height)) as part:result.paste(part,(x-left,0))
                        self.frames[key]=(result,(left,origin[1]))
                finally:
                    for image in maps.values():image.close()
            if code=='A15':
                from stage_world import WATER_Y
                # Extend the rendered culm crop to the fixed wet-bank parent; the leaf is attached, not free-floating.
                tile,at=self.frames['rest',0]
                box=tile.getbbox();bottom=box[3]
                with tile.crop((0,bottom-2,tile.width,bottom-1)) as row:
                    alpha=row.getchannel('A').tobytes()
                columns=[i for i,v in enumerate(alpha) if v]
                stem_x=round(sum(columns)/len(columns));top=at[1]+bottom-2;ground=round(WATER_Y+20)
                if top<ground:
                    with tile.crop((max(0,stem_x-2),max(0,bottom-10),min(tile.width,stem_x+3),bottom-1)) as segment:
                        host=segment.resize((segment.width,ground-top),Image.Resampling.NEAREST)
                    self.host=(host,(at[0]+max(0,stem_x-2),top))
                    self.binding['parent_culm_root']=[at[0]+stem_x,ground]
        except BaseException:self.close();raise

    def frame(self,game):
        _,start,direction=game.leaf_contacts.get(self.key,(False,None,1))
        if start is None:return self.frames['rest',0]
        age=game.time-start
        if not 0<=age<DURATION:return self.frames['rest',0]
        sample=min(range(5),key=lambda i:abs(self.times[i]-age))
        if sample in (0,4):return self.frames['rest',0]
        clip='contact_positive' if (direction>0)==self.positive_right else 'contact_negative'
        return self.frames[clip,sample]

    def close(self):
        if self.host:self.host[0].close();self.host=None
        for image,_ in self.frames.values():image.close()
        self.frames.clear()
