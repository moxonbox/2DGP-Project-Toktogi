"""Five-pass fungal art and commit-only, isolated presentation requests."""
from PIL import Image
from environment import read_png
from lighting import fields, shade
from materials import PASSES
from sprite_renderer import SRGB
from stage_world import world_light
from gpu_frame import draw as draw_frame


class InteractiveFungusArt:
    def __init__(self, world):
        self.frames = {}
        self.glow = getattr(world,'fungal_glow_slots',{})
        bindings = list(getattr(world,'fungal_bindings',()))+list(self.glow.values())
        try:
            for binding in bindings:
                manifest = binding.manifest
                w,h = manifest['cell_size'];size = (round(w*binding.scale),round(h*binding.scale))
                light = world_light(binding.point[0])
                for row in manifest['cells']:
                    if row['view'] != manifest['rotation_views'][str(binding.yaw)]:continue
                    pivot = row['anchors']['projectile_center']['xy'] if row['component']=='projectile' else row['pivot']
                    offset = tuple(-round(p*binding.scale) for p in pivot)
                    origin = tuple(binding.point[i]+offset[i] for i in range(2))
                    with read_png(binding.directory,row,(w,h*len(PASSES))) as packed:
                        maps = {name:packed.crop((0,i*h,w,(i+1)*h)).resize(size,Image.Resampling.NEAREST)
                                for i,name in enumerate(PASSES)}
                    try:
                        inputs = fields(maps,(),SRGB)
                        with shade(inputs,light[0]-origin[0],origin[1]-light[1],None,None,.82,True,.34,1.) as tile:
                            box = tile.getbbox()
                            if not box:raise ValueError('Empty fungal runtime tile')
                            self.frames[binding.key,row['clip']] = (tile.crop(box),(offset[0]+box[0],offset[1]+box[1]))
                    finally:
                        for image in maps.values():image.close()
        except BaseException:
            self.close();raise

    def frame(self, binding, clip, point=None):
        clip = binding.manifest.get('aliases',{}).get(clip,clip)
        tile, offset = self.frames[binding.key,clip]
        point = point or binding.point
        return tile,(round(point[0]+offset[0]),round(point[1]+offset[1]))

    def glow_frame(self, slot, gain):
        return self.frame(self.glow[slot],'glow_pulse' if gain>=3.2 else 'glow_near' if gain>=1.6 else 'ready')

    def bodies(self, game):
        controller = game.fungal_launch
        for instance in controller.instances.values():
            if instance.enabled:
                yield instance.binding.key,self.frame(instance.binding,controller.body_clip(instance,game.time))
        for packet in controller.projectiles.values():
            binding = packet['binding']
            yield packet['instance_id'],self.frame(binding,'peridiole',packet['position'])

    def presentation(self, frame, game, camera, *, plan, painter, light, power, ambient,
                     protection=None, occlusion=None):
        controller = game.fungal_launch
        draw = draw_frame(frame)
        for packet in controller.projectiles.values():
            if packet['anchor']:
                draw.line((*camera.point(*packet['anchor']),*camera.point(*packet['position'])),fill=(148,133,99,255),width=1)
        from fungal_fx_render import paint
        paint(frame,plan,painter,light,power,ambient,protection=protection,occlusion=occlusion,
              waters=game.water.waters if game.water else ())

    def close(self):
        for tile,_ in self.frames.values():tile.close()
        self.frames.clear()
