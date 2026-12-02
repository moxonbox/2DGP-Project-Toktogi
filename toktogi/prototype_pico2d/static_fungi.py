"""Verified B fungi, baked behind gameplay once; no collider, clock or live material."""
import importlib.util
import json
from dataclasses import dataclass
from math import isfinite
from environment import confined
from PIL import Image

REVISION='habitat-v1_2-r01'
BUNDLE='fungi_B14_B22_habitat_v1_2_r01.zip'

@dataclass(frozen=True)
class Placement:
    code: str
    support_index: int
    along: float
    below: int
    yaw: int
    display_scale: float

# All parents are existing fixed A04 dead wood. These are display choices, not mm measurements.
PLACEMENTS=(
    Placement('B14',4,.24,10,60,.28),
    Placement('B15',2,.40,6,30,.25),
    Placement('B16',2,.54,12,120,.30),
    Placement('B17',4,.76,8,210,.22),
    Placement('B18',2,.70,10,300,.19),
    Placement('B19',21,.89,13,330,.22),
    Placement('B20',21,.48,10,240,.13),
    Placement('B21',21,.12,12,150,.08),
    Placement('B22',0,.20,12,90,.19),
)


def inputs(asset_root):
    folder=confined(asset_root,f'B/_production/{REVISION}')
    return tuple(folder/name for name in (BUNDLE,BUNDLE.replace('.zip','.source.json'),
                 'production_manifest.json','tools/background_bundle.py'))


def runtime_inputs(asset_root):
    """Same selected bytes for release hashing and packaging; original editor files stay separate."""
    paths=list(inputs(asset_root))
    source=confined(asset_root,'A/_pipeline_fungi_r02/runtime_source.json')
    if source.exists():
        data=json.loads(source.read_text(encoding='utf8'))
        if data.get('schema')!='toktogi_fungal_source/1':raise ValueError('Invalid fungal selection')
        paths.append(source)
        for row in data['assets'].values():
            folder=confined(asset_root,row['directory'])
            manifest=folder/'manifest.json';paths.append(manifest)
            paths.extend(confined(folder,cell['file']) for cell in json.loads(manifest.read_text(encoding='utf8'))['cells'])
    return tuple(sorted(set(paths)))


def bake(art,world):
    """Use the producer's checked loader; retain only the existing world background RGBA."""
    archive,lock,manifest_path,tools=inputs(art.root)
    production=json.loads(manifest_path.read_text(encoding='utf8'))
    if (production.get('revision')!=REVISION or production.get('production_complete') is not True
            or {a['id'] for a in production.get('assets',())}!={p.code for p in PLACEMENTS}):
        raise ValueError('Static fungal production is incomplete')
    if len({p.code for p in PLACEMENTS})!=9:raise ValueError('Duplicate static fungal placement')
    spec=importlib.util.spec_from_file_location('habitat_static_fungal_bundle',tools)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    bundle=module.BackgroundBundle(archive)
    records=[]
    try:
        by_code={a['folder'].split('_',1)[0]:name for name,a in bundle.manifest['assets'].items()}
        # Same colour/coverage policy as the existing middle-plane B vegetation.
        table=[round(i*.87) for i in range(256)]*3+[round(i*.68) for i in range(256)]
        for row in PLACEMENTS:
            if (not 0<=row.along<=1 or not isfinite(row.display_scale) or not 0<row.display_scale<=1
                    or row.yaw not in range(0,360,30)):raise ValueError('Invalid static fungal display placement')
            platform=world.course.platforms[row.support_index]
            support=world.platform_ids[id(platform)]
            if world.surface_art[support]['asset']!='A04':raise ValueError('Fungal parent must be fixed dead wood')
            key=by_code[row.code];view=module.rotation_view(row.yaw)
            asset=bundle.manifest['assets'][key];cell=asset['views'][view]
            if not asset['static'] or asset.get('events'):raise ValueError('B fungus cannot animate')
            maps=bundle.maps(key,view)
            try:
                with maps['emissive'].convert('RGB') as emission:
                    if emission.getbbox():raise ValueError('Unapproved B emission')
                source=maps['sprite'];box=source.getbbox()
                if box is None:raise ValueError('Empty static fungal sprite')
                with source.crop(box) as cropped:
                    size=tuple(max(1,round(n*row.display_scale)) for n in cropped.size)
                    with cropped.resize(size,Image.Resampling.NEAREST) as scaled:tile=scaled.point(table)
                anchor=cell['anchors']['substrate_attach']
                local=((anchor[0]-box[0])*size[0]/(box[2]-box[0]),
                       (anchor[1]-box[1])*size[1]/(box[3]-box[1]))
                point=(platform.x0+(platform.x1-platform.x0)*row.along,platform.y+row.below)
                at=tuple(round(a-b) for a,b in zip(point,local))
                try:art.image.alpha_composite(tile,at)
                finally:tile.close()
                record=dict(asset=row.code,instance_id=row.code+'/'+'/'.join(map(str,support)),
                    revision=REVISION,view=view,anchor='substrate_attach',
                    source_sha256=bundle.manifest['files'][asset['folder']+'/'+cell['file']],
                    support=list(support),substrate='env_wet_wood',world=point,origin=at,size=size,
                    source_bbox=box,applied_scale=(size[0]/(box[2]-box[0]),size[1]/(box[3]-box[1])),
                    anchor_error_px=tuple(at[i]+local[i]-point[i] for i in range(2)),
                    display_scale=row.display_scale,alpha=.68,rgb_gain=.87,depth_role='baked_middle',
                    animation_enabled=False,collision=False,food=False,damage=False)
                records.append(record);art.records.append(record)
            finally:
                # Each selected cell is used once. Release large source maps before the next species.
                for cached in bundle.cache.values():
                    for image in cached.values():image.close()
                bundle.cache.clear()
    finally:bundle.close()
    return tuple(records)
