"""Verified sprite sequences pinned to their authored host surface anchors."""
from dataclasses import dataclass
from PIL import Image, ImageDraw
from environment import confined, read_png
from fungi import REVISION, asset_directories, sprite_sample
from lighting import fields, shade
from materials import _json, PASSES
from sprite_renderer import SRGB
from stage_world import world_light

@dataclass
class FungusArt:
    placement: object
    times: tuple
    frames: dict
    positive_screen: str
    host: tuple | None

    def frame(self,game):
        direction,sample=sprite_sample(game,self.placement.code,self.times)
        if not sample:
            return self.frames['static_attached',0]
        positive=self.positive_screen
        negative='contact_negative' if positive=='contact_positive' else 'contact_positive'
        return self.frames[positive if direction>0 else negative,sample]

    def close(self):
        for image,_ in self.frames.values():
            image.close()
        if self.host is not None:
            self.host[0].close()

def host_tile(placement):
    x,y=placement.point
    if placement.substrate=='fallen_dead_reed_leaf':
        tile=Image.new('RGBA',(70,12))
        draw=ImageDraw.Draw(tile)
        draw.polygon([(1,5),(22,1),(56,3),(67,6),(52,8),(21,9)],fill='#77603d',outline='#43382c')
        draw.line((12,6,58,6),fill='#a58c59')
        return tile,(x-37,y-6)
    if placement.substrate=='standing_dead_reed_culm':
        tile=Image.new('RGBA',(18,145))
        draw=ImageDraw.Draw(tile)
        draw.polygon([(1,6),(7,1),(14,142),(3,142)],fill='#635138',outline='#39352b')
        draw.line((5,14,9,139),fill='#9b8053',width=2)
        for row in (30,57,87,114):
            draw.line((4,row,10,row),fill='#444332',width=2)
        return tile,(x-8,y-115)
    return None

def load_fungi(asset_root,world):
    paths={p.name.split('_',1)[0]:p for p in asset_directories(asset_root)}
    result=[]
    try:
        for placement in getattr(world,'fungi_attachments',()):
            if placement.code not in paths:
                continue
            folder=paths[placement.code]
            directory=confined(asset_root,(folder/'2D'/REVISION).relative_to(asset_root))
            metadata=_json((directory/'manifest.json').read_bytes())
            result.append(load_fungus(directory,metadata,placement))
        return result
    except BaseException:
        for art in result:
            art.close()
        raise

def load_fungus(directory,metadata,placement):
    if (metadata['schema']!='toktogi_fungi/1' or metadata['folder_id']!=placement.code
            or metadata['revision']!=REVISION or tuple(metadata['pass_order'])!=PASSES
            or metadata['food_enabled'] is not False or metadata['mirror_allowed'] is not False
            or metadata['normal_space']!='camera_R_right_G_up_B_toward_camera'
            or metadata['coverage_channel']!='base.alpha'):
        raise ValueError(f'Unsupported fungus data for {placement.code}')
    view=metadata['rotation_views'][str(placement.yaw)]
    rows={ (cell['clip'],cell['sample']):cell for cell in metadata['cells'] if cell['view']==view }
    start=rows['static_attached',0]
    anchor=start['anchors']['substrate_attach']['xy']
    times=tuple(s[0] for s in metadata['motion_samples'])
    w,h=metadata['cell_size']
    size=round(w*placement.scale),round(h*placement.scale)
    ratios=size[0]/w,size[1]/h
    origin=tuple(round(placement.point[i]-anchor[i]*ratios[i]) for i in range(2))
    light=world_light(placement.point[0])
    frames={}
    try:
        for key,row in rows.items():
            if row['anchors']['substrate_attach']['xy']!=anchor:
                raise ValueError('Fungus response would move the substrate attachment')
            with read_png(directory,row,(w,h*len(PASSES))) as packed:
                maps={name:packed.crop((0,i*h,w,(i+1)*h)).resize(size,Image.Resampling.NEAREST)
                      for i,name in enumerate(PASSES)}
            try:
                inputs=fields(maps,(),SRGB)
                with shade(inputs,light[0]-origin[0],origin[1]-light[1],None,None,1.12,True,.24,1.) as tile:
                    bbox=tile.getbbox()
                    if not bbox:
                        raise ValueError(f'Empty attached sprite for {placement.code}')
                    frames[key]=tile.crop(bbox),(origin[0]+bbox[0],origin[1]+bbox[1])
            finally:
                for image in maps.values():
                    image.close()
        peak=max(range(len(times)),key=lambda i:metadata['motion_samples'][i][1])
        clips=('contact_negative','contact_positive')
        x_caps=[rows[clip,peak]['anchors']['cap_center']['xy'][0] for clip in clips]
        positive=clips[int(x_caps[1]>=x_caps[0])]
        return FungusArt(placement,times,frames,positive,host_tile(placement))
    except BaseException:
        for image,_ in frames.values():
            image.close()
        raise
