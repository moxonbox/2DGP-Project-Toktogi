"""Load the C221/C281 five-pass movement bundles used by the pond verification scene."""
from bisect import bisect_right
from collections import OrderedDict
import hashlib
from io import BytesIO
import json
from math import isfinite
from pathlib import Path
from zipfile import ZipFile

from PIL import Image

FOLDERS = {'C221': 'C221_hydrometra_stagnorum', 'C281': 'C281_rana_temporaria'}
VIEWS = {'left','right','front','top'}
PASSES = {'sprite','base','normal','rm','emissive'}

def motion_files(asset_root, code):
    root = Path(asset_root)/'C'/FOLDERS[code]/'2D/motion-r02'
    bundle = root/f'{code}_motion_r02.zip'
    return bundle, bundle.with_suffix('.source.json')

def require(condition, key):
    if not condition:
        raise ValueError(f'Motion bundle: {key}')

class PredatorAssets:
    def __init__(self, asset_root, code):
        bundle,lock_path = motion_files(asset_root,code)
        lock=json.loads(lock_path.read_bytes())
        with bundle.open('rb') as stream:
            require(hashlib.file_digest(stream,'sha256').hexdigest()==lock['zip_sha256'],bundle)
        signature=json.loads((Path(asset_root)/'C/C011_toktogi/2D/integrated-r5/playable_manifest.json').read_bytes())['bundle_contract_signature']
        self.cache=OrderedDict()
        self.archive=ZipFile(bundle)
        try:
            raw=self.archive.read('manifest.json')
            require(hashlib.sha256(raw).hexdigest()==lock['manifest_sha256'], bundle)
            self.manifest=json.loads(raw)
            require(self.manifest['asset_id']==lock['asset_id']==code and
                    self.manifest['revision']==lock['revision']=='motion-r02' and
                    self.manifest['schema']=='toktogi.motion-atlas/2' and lock['schema']==2 and
                    self.manifest['base_signature']==lock['base_signature']==signature and
                    self.manifest['blend_sha256']==lock['blend_sha256'],bundle)
            self.fps=self.manifest['fps']
            self.body_px=self.manifest['body_bu']/self.manifest['unit_per_pixel']
            self.clips=self.manifest['clips']
            self.pages=self.manifest['pages']
            self.validate()
        except BaseException:
            self.close()
            raise

    def validate(self):
        require(self.fps==24 and isfinite(self.body_px) and self.body_px>0,'time and size')
        require(set(self.manifest['passes'])==PASSES and len(self.clips)==9,'clip and pass counts')
        names=self.archive.namelist()
        require(len(names)==len(set(names)) and set(names)=={'manifest.json',*self.pages},'archive entries')
        used_pages=set()
        for name,clip in self.clips.items():
            mid,end,total=clip['boundaries']
            require(0<=mid<end<=total==clip['frames'] and
                    len(clip['path'])==total+1 and all(len(point)==2 and all(map(isfinite,point)) for point in clip['path']) and
                    clip['return_clip'] in self.clips and self.clips[clip['return_clip']]['loop'],name)
            event=clip['event']
            require(not event or mid<=event['sample']<end,name+' event')
            require(set(clip['views'])==VIEWS,name)
            for view,track in clip['views'].items():
                key=f'{name}/{view}'
                w,h=track['size']
                require(len(track['samples'])==total and min(w,h)>0 and
                        len(track['pivot'])==2 and all(map(isfinite,track['pivot'])),key)
                used_cells=set()
                for index,sample in enumerate(track['samples']):
                    require(sample['index']==index and sample['duration_s']==1/self.fps and sample['time_s']==index/self.fps,key)
                    require(sample['phase']==('pre' if index<mid else 'mid' if index<end else 'end'),key+' phase')
                    require(sample['event']==(event['name'] if event and index==event['sample'] else None),key+' marker timing')
                    if event and event['marker']:
                        require(event['marker'] in sample['markers'],key+' event socket')
                    require(set(sample['support']).issubset(sample['markers']) and all(
                        len(marker['xy'])==2 and len(marker['world'])==3 and
                        all(map(isfinite,marker['xy']+marker['world'])) for marker in sample['markers'].values()),key+' sockets')
                    x,y,rw,rh=sample['rect']
                    require(w==rw and h==rh and min(x,y)>=2 and set(sample['pages'])==PASSES,key+' rect')
                    for role,page in sample['pages'].items():
                        require(page.startswith(f'{key}/{role}_'),page)
                        pw,ph=self.pages[page]['size']
                        require(x+w+2<=pw<=4096 and y+h+2<=ph<=4096 and (page,x,y) not in used_cells,page)
                        used_cells.add((page,x,y));used_pages.add(page)
        require(used_pages==set(self.pages),'unused pages')

    def frame(self, clip, view, index, role='sprite'):
        sample=self.clips[clip]['views'][view]['samples'][index]
        name=sample['pages'][role]
        if name not in self.cache:
            encoded=self.archive.read(name)
            page=self.pages[name]
            require(hashlib.sha256(encoded).hexdigest()==page['sha256'],name)
            with Image.open(BytesIO(encoded)) as image:
                require(image.format=='PNG' and image.mode=='RGBA' and list(image.size)==page['size'],name)
                self.cache[name]=image.copy()
            if len(self.cache)>2:
                self.cache.popitem(last=False)[1].close()
        self.cache.move_to_end(name)
        x,y,w,h=sample['rect']
        return self.cache[name].crop((x,y,x+w,y+h)),sample

    def close(self):
        for image in self.cache.values():image.close()
        self.cache.clear()
        self.archive.close()

class MotionSequence:
    """Shared fixed-sample clock. Draw and seek have no effects."""
    def __init__(self, assets):
        self.assets=assets
        self.starts=[]
        self.segments=[]
        self.events=[]
        x=y=0.
        self.length=0
        idle=next(name for name,clip in assets.clips.items() if clip['loop'])
        order=list(assets.clips)
        for name in (order+[idle]):
            clip=assets.clips[name]
            self.starts.append(self.length)
            self.segments.append((name,x,y))
            if clip['event']:
                self.events.append((self.length+clip['event']['sample'],name,clip['event']))
            self.length+=clip['frames']
            dx,dy=clip['path'][-1]
            x+=dx;y+=dy

    def at(self, tick, view):
        local=tick%self.length
        segment=bisect_right(self.starts,local)-1
        name,x,y=self.segments[segment]
        i=local-self.starts[segment]
        clip=self.assets.clips[name]
        dx,dz=clip['path'][i]
        a,b,_=clip['views'][view]['axes']
        body=self.assets.body_px
        return name,i,(-a[0]*(x+dx)+a[2]*(y+dz))*body,(b[0]*(x+dx)-b[2]*(y+dz))*body

    def crossed(self, previous, current):
        if current<=previous:
            return []
        return [(cycle,name,event) for cycle in range(max(0,previous//self.length),current//self.length+1)
                for when,name,event in self.events if previous<cycle*self.length+when<=current]
