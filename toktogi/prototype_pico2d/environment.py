"""Validated environment art, prepared once in world coordinates."""
from environment_revision import environment_revision
from io import BytesIO
from math import ceil, floor, isfinite
from pathlib import Path
import hashlib
import re

from PIL import Image
from materials import PASSES, _json

MAX_MEMORY = 32 * 1024 * 1024
ASSET_DIRECTORY = 'A/A01_plant_lemna_minor'
LOTUS_DIRECTORY = 'A/A08_plant_nelumbo_nucifera'


class DistantLeaves:
    """Small, low-contrast copies of a course's own leaf on the distant plane."""
    def __init__(self,sprites,placements):
        self.tiles=[]
        lut=list(range(256))*3+[round(i*.32) for i in range(256)]
        for i,(x,y,width) in enumerate(placements):
            sprite=sprites[i%len(sprites)]
            with sprite.crop(sprite.getbbox()) as source:
                height=max(1,round(source.height*width/source.width))
                with source.resize((width,height),Image.Resampling.NEAREST) as tile:
                    self.tiles.append((tile.point(lut),(x,y)))

    def draw(self,frame,camera,offset=(0,0)):
        for tile,(wx,wy) in self.tiles:
            x,y=camera.parallax_point(wx,wy,.85)
            frame.alpha_composite(tile,(x+offset[0],y+offset[1]))

    def close(self):
        for tile,_ in self.tiles:tile.close()
        self.tiles.clear()


def confined(root, relative):
    """Resolve metadata paths without allowing absolute paths or directory escape."""
    relative = Path(relative)
    if relative.is_absolute():
        raise ValueError('Environment paths must be relative.')
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Environment path escapes its asset directory.')
    return path


def read_png(root, record, size):
    path = confined(root, record['file'])
    if path.stat().st_size > size[0]*size[1]*4 + 65536:
        raise ValueError(f'Environment PNG exceeds its size budget: {record["file"]}')
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != record['sha256']:
        raise ValueError(f'Environment PNG checksum mismatch: {record["file"]}')
    try:
        with Image.open(BytesIO(blob)) as image:
            if image.format != 'PNG' or image.mode != 'RGBA' or image.size != size:
                raise ValueError(f'Invalid environment PNG format or dimensions: {record["file"]}')
            image.verify()
        with Image.open(BytesIO(blob)) as image:
            image.load()
            return image.copy()
    except (OSError, SyntaxError) as error:
        raise ValueError(f'Invalid environment PNG: {record["file"]}') from error


def fit_support(tile,origin,platform,slope):
    """Level the log grain, then fit the painted contact span around the authored anchor."""
    ox,oy=origin
    mid=round((platform.x0+platform.x1)/2)
    cx,cy=mid-ox,platform.y-oy
    pad=ceil(max(cx,tile.width-cx)*abs(slope))
    with tile.transform((tile.width,tile.height+2*pad),Image.Transform.AFFINE,
                        (1,0,0,slope,1,-pad-slope*cx),Image.Resampling.NEAREST) as level:
        with level.crop((0,cy+pad,level.width,cy+pad+1)) as strip:
            row=strip.getchannel('A').tobytes()
        if not row[cx]:raise ValueError('Support anchor is transparent')
        lo=row.rfind(b'\0',0,cx)+1
        hi=row.find(b'\0',cx)
        if hi<0:hi=level.width
        # Bound the curved tips so decorative overhang cannot bridge a physical gap.
        left=platform.x0-min(lo,9)
        right=platform.x1+1+min(level.width-hi,9)
        src=(0,lo,cx,hi,level.width)
        dst=(left,platform.x0,mid,platform.x1+1,right)
        result=Image.new('RGBA',(right-left,level.height))
        for a,b,x,z in zip(src,src[1:],dst,dst[1:]):
            if z>x:
                with level.resize((z-x,level.height),Image.Resampling.NEAREST,box=(a,0,b,level.height)) as part:
                    result.paste(part,(x-left,0))
        with result:
            box=result.getbbox()
            return result.crop(box),(left+box[0],oy-pad+box[1])


class Environment:
    """Authored platform art with independent horizontal support geometry."""
    def __init__(self, asset_root=None, directory=ASSET_DIRECTORY):
        self.asset_root = Path(asset_root) if asset_root is not None else Path(__file__).resolve().parents[2] / 'asset'
        self.asset_root = self.asset_root.resolve()
        self.directory = confined(self.asset_root, directory)
        revision = environment_revision(self.directory)
        manifest_path = confined(self.directory, f'2D/{revision}/manifest.json')
        blob = manifest_path.read_bytes()
        self.manifest = manifest = _json(blob)
        self.root = manifest_path.parent
        if (manifest['schema'] != 'toktogi_environment/1' or manifest['revision'] != revision
                or manifest['asset_id'] != self.directory.name.split('_',1)[1] or manifest['cell_size'] != [384,384]
                or tuple(manifest['pass_order']) != PASSES or manifest['data_alpha'] != 255
                or manifest['coverage_channel'] != 'base.alpha' or manifest['filter'] != 'nearest'
                or manifest['normal_space'] != 'camera_R_right_G_up_B_toward_camera'
                or manifest['display_scale'] != 1 or manifest['mirror_allowed'] is not False):
            raise ValueError('Unsupported environment material/coordinate contract.')
        if (not isfinite(manifest['world_units_per_pixel']) or manifest['world_units_per_pixel'] <= 0
                or not isfinite(manifest['duration_s']) or manifest['duration_s'] <= 0):
            raise ValueError('Invalid environment scale or duration.')
        source = confined(self.directory, manifest['source_blend'])
        source_hash = manifest['source_blend_sha256']
        if not isinstance(source_hash, str) or len(source_hash) != 64 or any(c not in '0123456789abcdef' for c in source_hash):
            raise ValueError('Invalid environment source Blend checksum.')
        source_verified = source.is_file()
        # r06 release maps carry their own hashes and do not require an authoring file.
        if source_verified or revision != 'environment-r06':
            with source.open('rb') as stream:
                installed_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
            if installed_hash != source_hash:
                raise ValueError('Environment source Blend checksum mismatch.')
        self.cells = {}
        files = set()
        for cell in manifest['cells']:
            key = cell['view'], cell['sample']
            if key in self.cells or cell['file'] in files or type(cell['sample']) is not int or cell['sample'] < 0:
                raise ValueError('Duplicate or invalid environment cell.')
            if (cell['mirrored'] is not False or not isfinite(cell['duration_s']) or cell['duration_s'] <= 0
                    or not isfinite(cell['time_s']) or not isfinite(cell['yaw_radians'])):
                raise ValueError('Invalid environment cell timing/view.')
            for point in (cell['pivot'], *(anchor['xy'] for anchor in cell['anchors'].values())):
                if len(point) != 2 or not all(map(isfinite, point)):
                    raise ValueError('Invalid environment anchor or pivot.')
            for anchor in cell['anchors'].values():
                if len(anchor['world']) != 3 or not all(map(isfinite, anchor['world'])):
                    raise ValueError('Invalid environment world anchor.')
            if cell['view_kind'] == 'game' and (cell['view'] not in manifest['game_views']
                                              or cell['pivot'] != manifest['game_pivot']):
                raise ValueError('Environment game view/pivot mismatch.')
            for bbox in cell['bbox'].values():
                if (len(bbox) != 4 or any(type(value) is not int for value in bbox)
                        or not 0 <= bbox[0] < bbox[2] <= 384 or not 0 <= bbox[1] < bbox[3] <= 384):
                    raise ValueError('Invalid environment sprite bounds.')
            confined(self.root, cell['file'])
            self.cells[key] = cell
            files.add(cell['file'])
        if {cell['view'] for cell in self.cells.values() if cell['view_kind'] == 'game'} != set(manifest['game_views']):
            raise ValueError('Incomplete environment game views.')
        self.cell = self.cells['left',0]
        self.anchor = tuple(self.cell['anchors']['frond_top']['xy'])
        self.variants={}
        views = manifest['game_views'] if 'rotation_step_degrees' in manifest else (
            'left','yaw_135','yaw_180','yaw_315','yaw_090')
        for view in views:
            cell=self.cells[view,0]
            box=tuple(cell['bbox']['sprite'])
            with read_png(self.root,cell,(384,384*5)) as packed, packed.crop((0,0,384,384)) as sprite:
                if sprite.getbbox()!=box:
                    raise ValueError('Environment sprite coverage differs from its declared bounds.')
                self.variants[view]=sprite.crop(box)
        self.sprite=self.variants['left']
        self.bbox=tuple(self.cell['bbox']['sprite'])
        self.image = None
        self.origin = (0,0)
        self.bindings = ()
        self.sprite_bytes=sum(im.width*im.height*4 for im in self.variants.values())
        self.memory_bytes=self.sprite_bytes
        lotus_root = confined(self.asset_root,LOTUS_DIRECTORY)
        lotus_manifest = lotus_root/'2D'/environment_revision(lotus_root)/'manifest.json'
        self.lotus = None
        self.lotus_asset_present = lotus_manifest.is_file()
        self.metadata = {
            'asset_id':manifest['asset_id'], 'revision':manifest['revision'],
            'manifest':manifest_path.relative_to(self.asset_root).as_posix(),
            'manifest_sha256':hashlib.sha256(blob).hexdigest(),
            'source_blend':source.relative_to(self.asset_root).as_posix(), 'source_blend_sha256':source_hash, 'source_blend_verified':source_verified,
            'production_export_allowed':manifest['production_export_allowed'],
            'game_integration':manifest['game_integration'], 'collision_status':manifest['collision_status'],
            'lotus_asset_present':self.lotus_asset_present,
            'stage_02_art_status':'authored_lotus' if self.lotus_asset_present else 'lotus_asset_missing',
        }

    def terrain(self, world):
        """Prepare all platforms before play; repeated draws require only image/origin."""
        bounds = world.camera_bounds
        if len(bounds) != 4 or not all(map(isfinite, bounds)) or bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
            raise ValueError('Invalid terrain world bounds.')
        left, top, right, bottom = bounds
        bindings = []
        levels = {level.level_id:level for level in world.levels}
        if 'lotus_leaf' in levels and self.lotus_asset_present and self.lotus is None:
            self.lotus = Environment(self.asset_root,LOTUS_DIRECTORY)
        sprites = []
        for index,platform in enumerate(world.course.platforms):
            key = world.platform_ids[id(platform)]
            if key[1] not in levels:
                raise ValueError('Platform references an unknown level.')
            is_lotus = key[1] == 'lotus_leaf'
            art = self.lotus if is_lotus and self.lotus is not None else self
            views = tuple(art.variants)
            width = max(1, round(platform.x1-platform.x0))
            view=views[index%len(views)]
            sprite=art.variants[view]
            sprites.append(sprite)
            cell=art.cells[view,0]
            ax,ay=cell['anchors']['frond_top']['xy']
            bx,by,*_=cell['bbox']['sprite']
            height=max(1,round(sprite.height*width/sprite.width))
            scale_x,scale_y=width/sprite.width,height/sprite.height
            target = ((platform.x0+platform.x1)/2, platform.y)
            anchor=((ax-bx)*scale_x,(ay-by)*scale_y)
            x, y = round(target[0]-anchor[0]), round(target[1]-anchor[1])
            left, top = min(left,x), min(top,y)
            right, bottom = max(right,x+width), max(bottom,y+height)
            status = 'prototype_duckweed'
            if is_lotus:
                status = 'authored_lotus' if art is self.lotus else 'provisional_duckweed_for_lotus'
            if status == 'authored_lotus':
                left = min(left,platform.x0-9)
                right = max(right,platform.x1+10)
            bindings.append({'platform_key':key, 'stage_id':levels[key[1]].stage_id, 'asset_id':art.manifest['asset_id'],
                             'revision':art.manifest['revision'], 'view':view, 'sample':0,
                             'anchor':'frond_top', 'anchor_world':target, 'sprite_origin':(x,y),
                             'sprite_size':(width,height), 'scale':(scale_x,scale_y),
                             'anchor_rounding_error':(x+anchor[0]-target[0],y+anchor[1]-target[1]),
                             'horizontal_support':(platform.x0,platform.x1,platform.y),
                             'production_export_allowed':art.manifest['production_export_allowed'],
                             'status':status,
                             'collision_binding':'existing_horizontal_platform; DEC-06 pending'})
        origin = floor(left), floor(top)
        size = ceil(right)-origin[0], ceil(bottom)-origin[1]
        memory = size[0]*size[1]*4 + self.sprite_bytes
        if self.lotus is not None:
            memory += self.lotus.sprite_bytes
        if memory > MAX_MEMORY:
            raise ValueError('Prepared environment exceeds the 32 MiB image budget.')
        if self.image is not None:
            self.image.close()
        self.image = Image.new('RGBA', size, (0,0,0,0))
        for binding,sprite,platform in zip(bindings,sprites,world.course.platforms,strict=True):
            tile = sprite.resize(binding['sprite_size'], Image.Resampling.NEAREST)
            position = binding['sprite_origin']
            if binding['status'] == 'authored_lotus':
                with tile:
                    tile,position = fit_support(tile,position,platform,0.)
                binding['fitted_origin'] = position
                binding['fitted_size'] = tile.size
            try:
                x, y = position
                self.image.alpha_composite(tile, (x-origin[0],y-origin[1]))
            finally:
                tile.close()
        self.origin, self.bindings, self.memory_bytes = origin, tuple(bindings), memory
        return self.image

    def close(self):
        if self.lotus is not None:
            self.lotus.close()
            self.lotus = None
        if self.image is not None:
            self.image.close()
            self.image = None
        for sprite in self.variants.values():sprite.close()
        self.variants.clear()
        self.memory_bytes = 0
