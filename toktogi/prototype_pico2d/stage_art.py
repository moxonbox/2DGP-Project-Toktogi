"""Prepare the habitat from authored A/B resources and the shared five-pass BRDF."""
from environment_revision import background_revision, environment_revision
import importlib.util
from pathlib import Path
from math import cos, isfinite, pi, radians, sin, tan
from PIL import Image, ImageDraw, ImageFilter, ImageChops
from environment import confined, fit_support, read_png
from materials import _json, PASSES
from lighting import fields, shade
from sprite_renderer import SRGB
from stage_world import LIGHTS, POND_SPAN, WATER_Y, world_light
from fungus_art import load_fungi
from leaf_variants import CODES as LEAF_CODES, LeafArt

ANCHORS = {'A01':'frond_top','A02':'waterline','A03':'slope_path',
           'A04':'walk_top','A05':'top_surface','A06':'leaf_center','A07':'food_point',
           'A08':'frond_top'}

# (asset, centre x, bottom y, height, authored yaw, stem lean in degrees).
# Rows follow the shore, open pond, lotus basin and reed bed across all level boundaries.
FAR_PLANTS = (
    ('B09',190,410,86,315,0), ('B09',610,415,95,90,0), ('B09',1120,412,90,180,0),
    ('B09',1590,411,72,270,0), ('B09',2110,414,68,135,0), ('B09',2640,414,76,0,0),
    ('B09',3180,413,80,45,0), ('B09',3740,414,82,225,0), ('B09',4340,416,96,270,0),
    ('B09',4920,418,100,90,0), ('B09',5520,412,92,315,0), ('B09',5890,410,88,180,0),
    ('B07',104,374,206,315,-9), ('B06',160,383,137,45,4), ('B07',205,380,169,90,7),
    ('B06',470,387,145,180,-4), ('B07',563,377,210,45,6), ('B07',608,380,151,225,-2), ('B06',674,380,130,315,10),
    ('B07',1030,380,192,135,-7), ('B06',1180,384,142,0,5), ('B07',1410,378,198,225,-4),
    ('B07',1640,393,140,135,-8), ('B06',1705,393,104,90,3), ('B06',2180,397,106,225,-5), ('B07',2240,392,136,270,4),
    ('B06',2690,394,112,135,6), ('B07',2780,391,148,180,-5),
    ('B06',3190,386,138,45,5), ('B07',3280,383,174,315,-6), ('B06',3690,390,122,90,-4), ('B07',3820,384,186,180,6),
    ('B07',4290,377,208,315,8), ('B06',4360,378,154,0,4), ('B07',4560,381,230,90,-3),
    ('B06',4870,380,175,270,-8), ('B07',5040,376,220,135,6), ('B06',5310,382,162,45,-5),
    ('B07',5540,378,216,180,5), ('B07',5720,380,195,315,-6), ('B06',5880,384,150,0,2),
)
MID_PLANTS = (
    ('B07',-10,418,344,135,11), ('B06',70,415,255,270,-5), ('B08',325,422,62,90,0),
    ('B06',710,417,308,45,-7), ('B07',769,418,372,270,8), ('B08',805,414,84,90,0),
    ('B06',1150,417,276,180,-6), ('B07',1340,416,320,45,7), ('B08',1490,419,74,270,0),
    ('B06',1620,417,222,135,6), ('B04',1830,424,65,90,0), ('B04',2260,426,52,315,0),
    ('B04',2690,428,60,180,0), ('B06',3090,418,205,90,4), ('B04',3330,427,64,45,0),
    ('B04',3680,430,58,225,0), ('B07',3980,416,260,180,-8), ('B06',4060,418,210,315,5),
    ('B07',4295,416,341,45,8), ('B06',4375,416,261,225,-4), ('B07',4660,418,300,315,-11),
    ('B07',4960,415,355,90,5), ('B06',5060,416,285,180,9), ('B07',5380,416,335,270,-8),
    ('B06',5610,415,290,45,6), ('B07',5960,415,345,135,-7),
)
FRONT_GAIN = .26
# These sit in front of the platform skirts; the upper silhouette leaves the
# contact lines, targets and the pond warning at y=400 visible.
FRONT_PLANTS = (
    ('B08',32,547,140,0,0), ('B08',540,464,101,270,0), ('B06',933,748,309,315,-9),
    ('B08',1170,540,140,45,0), ('B06',1480,735,305,90,6),
    ('B05',1730,660,210,135,0), ('B05',2280,688,216,45,0), ('B05',2620,665,208,270,0), ('B05',2980,680,210,180,0),
    ('B05',3280,668,212,135,0), ('B05',3620,690,216,315,0), ('B05',3920,672,210,225,0), ('B05',4160,682,212,45,0),
    ('B06',4420,710,290,90,7), ('B08',4810,555,165,45,0), ('B08',5130,548,168,270,0),
    ('B06',5410,715,295,315,-8), ('B07',5780,720,331,225,-10), ('B08',6010,560,120,135,0),
)

# These decals use the waterline or fixed wet-litter support as their visual pivot.
HABITAT_DECALS = (
    ('B13', 1120, 358, 90, .48, 'substrate_binding'),
    ('B12', 1750, WATER_Y, 30, .35, 'frond_center'),
    ('B12', 2050, WATER_Y, 210, .28, 'frond_center'),
    ('B12', 2360, WATER_Y, 90, .37, 'frond_center'),
    ('B12', 2650, WATER_Y, 150, .32, 'frond_center'),
    ('B12', 3285, WATER_Y, 30, .34, 'frond_center'),
    ('B12', 3600, WATER_Y, 270, .30, 'frond_center'),
    ('B12', 4120, WATER_Y, 120, .33, 'frond_center'),
    ('B13', 4755, 355, 60, .50, 'substrate_binding'),
    ('B13', 5060, 341, 180, .52, 'substrate_binding'),
    ('B13', 5145, 341, 240, .45, 'substrate_binding'),
)



def game_view(yaw):
    return f'yaw_{yaw:03}' if yaw else 'left'


class StageArt:
    def __init__(self, world, asset_root=None):
        self.root = Path(asset_root) if asset_root else Path(__file__).resolve().parents[2]/'asset'
        self.maps, self.anchors, self.records = {}, {}, []
        self.catalog={}
        self.image = None
        self.distant = None
        self.platform_frames=[]
        self.dynamic_leaves={}
        self.leaf_platforms={}
        self.food_tiles=[]
        self.food_stock_tiles=[]
        self.fungi=[]
        self.front_tiles=[]
        self.closed = False
        self.fx_static_medium=(Image.new('L',(POND_SPAN[1]-POND_SPAN[0],560-int(WATER_Y))) if getattr(world,'fx_placement_stamp',None) else None)
        self._fx_static_capture=False
        try:
            for code in ANCHORS:
                folders = sorted((self.root/'A').glob(code+'_*'))
                if len(folders)!=1: raise ValueError('Missing or ambiguous stage asset '+code)
                folder = confined(self.root,folders[0].relative_to(self.root))
                revision = environment_revision(folder)
                m = _json((folder/'2D'/revision/'manifest.json').read_bytes())
                w,h = m['cell_size']
                if (m['schema']!='toktogi_environment/1' or m['revision']!=revision
                        or tuple(m['pass_order'])!=PASSES or not (0<w<=1024 and 0<h<=1024)
                        or m['normal_space']!='camera_R_right_G_up_B_toward_camera'
                        or m['filter']!='nearest' or m['coverage_channel']!='base.alpha'):
                    raise ValueError('Unsupported stage material '+code)
                self.catalog[code]=(folder/'2D'/revision,m)
            left,top,width,height=world.camera_bounds
            if left!=0 or top!=0:raise ValueError('Habitat art requires a zero-origin world.')
            self.image = Image.new('RGBA',(width,height))
            draw = ImageDraw.Draw(self.image)
            for y in range(height):
                t=y/height
                draw.line((0,y,width,y),fill=(round(15+13*t),round(30+22*t),round(37+17*t),255))
            from polish_art import paint_backdrop
            paint_backdrop(self.image, self.root)
            shafts=Image.new('RGBA',self.image.size)
            ink=ImageDraw.Draw(shafts)
            for lx,ly in LIGHTS:
                ink.polygon(((lx-170,0),(lx-100,0),(lx+200,470),(lx-80,470)),fill=(178,209,132,18))
                ink.ellipse((lx-170,ly-120,lx+170,ly+160),fill=(113,175,149,15))
            glow=shafts.filter(ImageFilter.GaussianBlur(24));shafts.close()
            self.image.alpha_composite(glow);glow.close()
            self.distant=self.image
            self.image=Image.new('RGBA',self.distant.size)
            # The authored water tile is repeated below one shared gameplay waterline.
            draw = ImageDraw.Draw(self.image)
            draw.rectangle((0,400,width,height),fill=(25,62,70,255))
            for i,x in enumerate(range(-120,width+180,390)):
                self.place('A02',(x,568),540,(135,0,315,90)[i%4])
            # Submerge the repeated water tiles, keeping their edges quieter than landing cues.
            with Image.new('RGBA',(self.image.width,160),(25,62,70,158)) as water:
                self.image.alpha_composite(water,(0,400))
            self.background_plants()
            self._bake_leaf_stems(world)
            from static_fungi import bake as bake_static_fungi
            self.static_fungal_records=bake_static_fungi(self,world)
            self.fungi=load_fungi(self.root,world)
            self._fx_static_capture=True
            for x,y,width,yaw in ((150,488,124,45),(233,507,80,315),(563,484,145,135),(885,472,78,90),
                                  (1170,432,125,180),(1455,468,96,270),(1710,524,68,225),(2450,536,92,0),
                                  (3780,520,84,45),(4345,468,78,270),(4810,428,125,180),(5110,420,125,45),
                                  (5410,462,108,315),(5820,468,142,90)):
                self.place('A06',(x,y),width,yaw)
            self._fx_static_capture=False
            self.bindings=[]
            for p in world.course.platforms:
                binding=world.surface_art.get(world.platform_ids[id(p)])
                if binding is None:raise ValueError('Missing platform art: '+str(world.platform_ids[id(p)]))
                code,yaw=binding['asset'],binding['yaw']
                if code in LEAF_CODES:
                    index=len(self.platform_frames)
                    leaf=LeafArt(self.root,code,p,world.platform_ids[id(p)],yaw)
                    self.leaf_platforms[index]=leaf
                    if leaf.host:self.image.alpha_composite(*leaf.host)
                    tile,origin=leaf.frames['rest',0]
                    self.platform_frames.append([(tile.copy(),origin) for _ in range(5)])
                    self.bindings.append(leaf.binding)
                    continue
                if code not in ANCHORS or type(yaw) is not int or yaw not in range(0,360,45):
                    raise ValueError('Unsupported platform art: '+str(binding))
                frames=[]
                self.platform_frames.append(frames)
                view = self.asset_view(code,yaw)
                slope = {('A04',0):-.24,('A04',135):.09}.get((code,yaw),0.)
                if code == 'A04':
                    manifest = self.catalog[code][1]
                    if 'rotation_step_degrees' in manifest:
                        cell = next(c for c in manifest['cells'] if c['view']==view)
                        direction = cell['yaw_radians']
                        camera = cell['camera_matrix_world']
                        x,y = cos(direction),sin(direction)
                        screen_x = camera[0][0]*x+camera[1][0]*y
                        screen_y = camera[0][1]*x+camera[1][1]*y
                        if abs(screen_x) > .1:
                            slope = -screen_y/screen_x
                for dx in (-40,-20,0,20,40):
                    tile,origin=self.place(code,((p.x0+p.x1)/2,p.y),p.x1-p.x0,yaw,capture=True,light_offset=dx)
                    with tile:fitted,position=fit_support(tile,origin,p,slope)
                    frames.append((fitted,position))
                    if p.kind=='elastic':
                        x=round((p.x0+p.x1)/2)-position[0]
                        y=p.y-position[1]
                        draw=ImageDraw.Draw(fitted)
                        for dx_mark in (-8,0,8):
                            mark=x+dx_mark
                            draw.line((mark-3,y+8,mark,y+5,mark+3,y+8),fill=(180,227,136,255))
                self.bindings.append({'asset':code,'view':view,'anchor':ANCHORS[code],
                                      'source_origin':origin,'source_size':tile.size,
                                      'support':[p.x0,p.x1,p.y],
                                      'scale':(p.x1-p.x0)/self.maps[code,view]['sprite'].width})
                if code=='A01':
                    raw=self.material(code,view);scale=(p.x1-p.x0)/raw['sprite'].width
                    size=(round(p.x1-p.x0),max(1,round(raw['sprite'].height*scale)))
                    anchor=self.anchors[code,view]
                    raw_origin=(round((p.x0+p.x1)/2-anchor[0]*size[0]/raw['sprite'].width),
                                round(p.y-anchor[1]*size[1]/raw['sprite'].height))
                    scaled={name:im.resize(size,Image.Resampling.NEAREST) for name,im in raw.items()}
                    fitted={}
                    try:
                        coverage=scaled['sprite'].getchannel('A')
                        for name,image in scaled.items():
                            alpha=image.getchannel('A') if name=='base' else None
                            image.putalpha(coverage)
                            fitted[name],fitted_origin=fit_support(image,raw_origin,p,0.)
                            if alpha is not None:
                                with Image.merge('RGBA',(alpha,alpha,alpha,coverage)) as carrier:
                                    fitted_alpha,_=fit_support(carrier,raw_origin,p,0.)
                                with fitted_alpha:fitted[name].putalpha(fitted_alpha.getchannel('R'))
                                alpha.close()
                        coverage.close()
                        self.dynamic_leaves[world.platform_ids[id(p)]]=(fitted,fitted_origin)
                    finally:
                        for image in scaled.values():image.close()
            for index,e in enumerate(world.targets('food')):
                yaw=(0,135,270)[index%3]
                tile,origin=self.place('A07',(e.point[0],e.point[1]+4),65,yaw,capture=True)
                # Exaggerate only the food display height; its base stays on the support.
                height=max(32,tile.height)
                with tile:raised=tile.resize((tile.width,height),Image.Resampling.NEAREST)
                origin=(origin[0],round(e.point[1]+6-raised.getbbox()[3]))
                self.food_tiles.append((e.key,(raised,origin)))
                initial=world.food.placements[e.key].resource_amount
                stages={}
                for stock in range(1,initial+1):
                    remaining=raised.copy()
                    half=max(8,round(raised.width*(.35+.65*stock/initial)/2))
                    centre=round(e.point[0]-origin[0])
                    alpha=remaining.getchannel('A')
                    draw=ImageDraw.Draw(alpha)
                    if centre-half>0:draw.rectangle((0,0,centre-half-1,height),fill=0)
                    if centre+half<raised.width:draw.rectangle((centre+half,0,raised.width,height),fill=0)
                    remaining.putalpha(alpha);alpha.close()
                    stages[stock]=remaining
                self.food_stock_tiles.append(stages)
            from scene_atmosphere import prepare_distant
            with self.distant as original:self.distant=prepare_distant(original)
            for maps in self.maps.values():
                for image in maps.values(): image.close()
            self.maps.clear()
            self.catalog.clear()
        except BaseException:
            self.close(); raise

    def material(self,code,view):
        key=code,view
        if key not in self.maps:
            path,manifest=self.catalog[code]
            cell=next(c for c in manifest['cells'] if c['view']==view and c['sample']==0)
            anchor=cell['anchors'][ANCHORS[code]]['xy']
            if view not in manifest['game_views'] or cell['mirrored'] or len(anchor)!=2 or not all(map(isfinite,anchor)):
                raise ValueError(f'Invalid stage view or anchor: {code}/{view}')
            w,h=manifest['cell_size']
            with read_png(path,cell,(w,h*5)) as packed:
                with packed.crop((0,0,w,h)) as sprite:box=sprite.getbbox()
                if box!=tuple(cell['bbox']['sprite']):raise ValueError('Stage coverage mismatch')
                self.maps[key]={name:packed.crop((box[0],i*h+box[1],box[2],i*h+box[3]))
                                for i,name in enumerate(PASSES)}
            self.anchors[key]=anchor[0]-box[0],anchor[1]-box[1]
            self.records.append({'asset':code,'revision':manifest['revision'],'view':view,'sha256':cell['sha256']})
        return self.maps[key]

    def asset_view(self, code, yaw):
        manifest = self.catalog[code][1]
        step = manifest.get('rotation_step_degrees')
        if step is not None:
            yaw = ((yaw+step//2)//step*step)%360
        return game_view(yaw)

    def place(self, code, point, width, yaw, *, relight=True, capture=False, light_offset=0):
        view=self.asset_view(code,yaw)
        maps=self.material(code,view)
        scale = width/maps['sprite'].width
        size = (round(width),max(1,round(maps['sprite'].height*scale)))
        images = {name:im.resize(size,Image.Resampling.NEAREST) for name,im in maps.items()}
        origin = tuple(round(point[i]-self.anchors[code,view][i]*size[i]/maps['sprite'].size[i]) for i in (0,1))
        try:
            if relight:
                light = world_light(point[0])
                surface = fields(images,(),SRGB)
                tile = shade(surface,light[0]+light_offset-origin[0],origin[1]-light[1],None,None,1.12,True,.24,1.)
                if capture:return tile,origin
                try:
                    self.image.alpha_composite(tile,origin)
                    if self._fx_static_capture and self.fx_static_medium is not None:
                        x,y=origin;water_y=int(WATER_Y)
                        box=(max(x,POND_SPAN[0]),max(y,water_y),min(x+tile.width,POND_SPAN[1]),min(y+tile.height,560))
                        if box[0]<box[2] and box[1]<box[3]:
                            dest=(box[0]-POND_SPAN[0],box[1]-water_y,box[2]-POND_SPAN[0],box[3]-water_y)
                            with tile.getchannel('A') as alpha:
                                with alpha.crop((box[0]-x,box[1]-y,box[2]-x,box[3]-y)) as coverage:
                                    with self.fx_static_medium.crop(dest) as old:
                                        with ImageChops.lighter(old,coverage) as merged:self.fx_static_medium.paste(merged,dest[:2])
                finally: tile.close()
            else: self.image.alpha_composite(images['sprite'],origin)
        finally:
            for im in images.values(): im.close()

    def background_plants(self):
        revision = background_revision(self.root)
        tools = confined(self.root,f'B/_production/{revision}/tools/background_bundle.py')
        spec = importlib.util.spec_from_file_location('habitat_background_bundle',tools)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        select_view = getattr(module, 'rotation_view', game_view)
        bundle = module.BackgroundBundle(tools.parent.parent/f'backgrounds_{revision}.zip')
        try:
            names={v['folder'].split('_',1)[0]:k for k,v in bundle.manifest['assets'].items()}
            for plane,placements,opacity,gain in (
                    (self.distant,FAR_PLANTS,.28,1.), (self.image,MID_PLANTS,.68,.87),
                    (None,FRONT_PLANTS,1.,FRONT_GAIN)):
                lut=[round(i*gain) for i in range(256)]*3+[round(i*opacity) for i in range(256)]
                for code,x,y,height,yaw,lean in placements:
                    source=bundle.maps(names[code],select_view(yaw))['sprite']
                    with source.crop(source.getbbox()) as tile:
                        size=(max(1,round(tile.width*height/tile.height)),height)
                        with tile.resize(size,Image.Resampling.NEAREST) as resized:
                            colored=resized.point(lut)
                    from depth_fog import shade as depth_shade
                    depth=.82 if plane is self.distant else .28 if plane is self.image else .06
                    with colored as ungraded:colored=depth_shade(ungraded,depth,x)
                    origin=(x-colored.width//2,y-height)
                    if code=='B04' and plane is None:
                        asset=bundle.manifest['assets'][names[code]]
                        anchor=asset['views'][select_view(yaw)]['anchors']['floating_pair']
                        box=source.getbbox()
                        origin=(origin[0],round(WATER_Y-(anchor[1]-box[1])*height/(box[3]-box[1])))
                    if lean:
                        # Offset each row toward the tip; the root stays planted.
                        shift=round(height*tan(radians(lean)))
                        with colored as upright:
                            colored=upright.transform((upright.width+abs(shift),height),Image.Transform.AFFINE,
                                (1,shift/height,min(0,shift)-shift,0,1,0),Image.Resampling.NEAREST)
                        origin=(origin[0]+min(0,shift),origin[1])
                    if plane is None:
                        self.front_tiles.append((colored,origin))
                    else:
                        plane.alpha_composite(colored,origin)
                        colored.close()
            self.records.append({'asset':'B04/B05/B06/B07/B08/B09','revision':f'background-{revision}',
                                 'role':'distant bank, middle vegetation, foreground plants'})
            for code,x,y,angle,scale,anchor in HABITAT_DECALS:
                name=names[code]
                view=select_view(angle)
                cell=bundle.manifest['assets'][name]['views'][view]
                source=bundle.maps(name,view)['sprite']
                dx,dy=cell['anchors'][anchor]
                size=tuple(max(1,round(extent*scale)) for extent in source.size)
                position=(round(x-dx*size[0]/source.width),round(y-dy*size[1]/source.height))
                # Static B decals stay behind gameplay surfaces and water warning cues.
                with source.resize(size,Image.Resampling.NEAREST) as decal:
                    self.image.alpha_composite(decal,position)
                self.records.append({'asset':code,'revision':f'background-{revision}',
                                     'view':view,'anchor':anchor,'world':[x,y]})
        finally: bundle.close()

    def _bake_leaf_stems(self, world):
        """Connect elevated A08 lotus/canopy leaves with shaded curved petioles down into water."""
        water_y = round(WATER_Y)
        water_rgb = (25, 62, 70)
        curves = {10: -8, 11: 16, 13: 7, 18: -9, 19: 8}
        overlay = Image.new('RGBA', self.image.size)
        pixels = overlay.load()
        width, height = self.image.size
        for index, p in enumerate(world.course.platforms):
            binding = world.surface_art.get(world.platform_ids[id(p)], {})
            if binding.get('asset') != 'A08':
                continue
            cx = (p.x0 + p.x1) / 2
            top_y = max(0, round(p.y + 4))
            bottom_y = min(height - 1, water_y + 118)
            span = max(1, bottom_y - top_y)
            base_half = max(3, min(5, round((p.x1 - p.x0) / 48)))
            curve = curves.get(index, -7 if index % 2 == 0 else 7)
            lit_sign = 1 if world_light(cx)[0] >= cx else -1
            for y in range(top_y, bottom_y + 1):
                u = (y - top_y) / span
                sx = round(cx + curve * sin(u * pi * .88))
                collar = 1 if y - top_y < 10 else 0
                half = base_half + collar
                node = ((y - top_y) % 44) in (0, 1) and y > top_y + 14 and y < water_y - 4
                sub = max(0., (y - water_y) / 118.)
                alpha = 255 if sub <= 0. else round(255 * max(0., 1. - .82 * sub * sub))
                if alpha <= 0:
                    continue
                for dx in range(-half, half + 1):
                    px = sx + dx
                    if not 0 <= px < width:
                        continue
                    if dx in (-half, half):
                        rgb = (26, 36, 22)
                    else:
                        shade_u = (dx * lit_sign) / max(1, half - 1)
                        if shade_u > .35:
                            rgb = (102, 126, 68)
                        elif shade_u > -.25:
                            rgb = (74, 98, 50)
                        else:
                            rgb = (48, 66, 36)
                        if node:
                            rgb = tuple(max(0, round(c * .78)) for c in rgb)
                    if sub > 0.:
                        mix = min(.82, .30 + .55 * sub)
                        rgb = tuple(round(c * (1. - mix) + w * mix) for c, w in zip(rgb, water_rgb))
                    pixels[px, y] = (*rgb, alpha)
                if y in (water_y, water_y + 1):
                    for dx in range(-half - 3, half + 4):
                        px = sx + dx
                        if 0 <= px < width and pixels[px, y][3] == 0:
                            pixels[px, y] = (118, 160, 152, 145 if y == water_y else 80)
        self.image.alpha_composite(overlay)
        overlay.close()

    def close(self):
        if self.closed:return
        self.closed=True
        if self.fx_static_medium is not None:self.fx_static_medium.close();self.fx_static_medium=None
        for maps,_ in self.dynamic_leaves.values():
            for image in maps.values():image.close()
        self.dynamic_leaves.clear()
        for leaf in self.leaf_platforms.values():leaf.close()
        self.leaf_platforms.clear()
        for maps in self.maps.values():
            for image in maps.values():image.close()
        self.maps.clear()
        for frames in self.platform_frames:
            for image,_ in frames:image.close()
        self.platform_frames.clear()
        for _,(image,_) in self.food_tiles:image.close()
        self.food_tiles.clear()
        for stages in self.food_stock_tiles:
            for image in stages.values():image.close()
        self.food_stock_tiles.clear()
        for fungus in self.fungi:fungus.close()
        self.fungi.clear()
        for image,_ in self.front_tiles:image.close()
        self.front_tiles.clear()
        if self.image:self.image.close();self.image=None
        if self.distant:self.distant.close();self.distant=None
