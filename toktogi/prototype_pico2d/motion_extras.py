"""Supplemental authored motion. Keep turn intent and the contact-facing endpoint in sync."""
import hashlib
import json
from io import BytesIO
from zipfile import ZipFile

from PIL import Image


MOTION_FOLDERS = {
    'C211': 'C211_spider_paradosa', 'C221': 'C221_hydrometra_stagnorum',
    'C261': 'C261_gambusia_holbrooki', 'C281': 'C281_rana_temporaria',
}


def motion_path(root, code):
    return root / 'C' / MOTION_FOLDERS[code] / '2D/motion-r03/motion.zip'


class HalfTurn:
    duration = .55

    def __init__(self):
        self.origin = 0
        self.progress = 0.

    def step(self, facing, target, dt):
        if not self.origin:
            if facing == target:
                return facing, False
            self.origin = facing
            self.progress = 0.
        direction = -1 if target == self.origin else 1
        self.progress = max(0., min(1., self.progress + direction * dt / self.duration))
        if (direction > 0 and self.progress >= 1.-1e-9) or self.progress <= 0.:
            facing = target
            self.origin = 0
        return facing, True

    @property
    def action(self):
        return 'turn_rl' if self.origin > 0 else 'turn_lr'


class MotionExtras:
    def __init__(self, root, code, scale=1.):
        self.tracks = {}
        self.tiles = {}
        with ZipFile(motion_path(root, code)) as archive:
            manifest = json.loads(archive.read('manifest.json'))
            if (manifest['asset_id'] != MOTION_FOLDERS[code] or manifest['revision'] != 'motion-r03'
                    or manifest['fps'] != 24 or manifest['mirror_allowed']):
                raise ValueError('Invalid supplemental motion contract: ' + code)
            self.fps = manifest['fps']
            self.stride = manifest.get('stride_bu',{})
            try:
                for action, views in manifest['clips'].items():
                    for view, track in views.items():
                        key = action, view
                        self.tracks[key] = track
                        page = archive.read(track['page'])
                        if hashlib.sha256(page).hexdigest() != manifest['files'][track['page']]:
                            raise ValueError('Supplemental motion checksum mismatch: ' + track['page'])
                        frames = self.tiles[key] = []
                        with Image.open(BytesIO(page)) as atlas:
                            for sample in track['samples']:
                                x,y,w,h = sample['rect']
                                if not (0 <= x < x+w <= atlas.width and 0 <= y < y+h <= atlas.height):
                                    raise ValueError('Supplemental motion crop outside atlas')
                                with atlas.crop((x,y,x+w,y+h)) as tile:
                                    frames.append(tile.resize((round(w*scale),round(h*scale)),Image.Resampling.NEAREST))
            except BaseException:
                self.close()
                raise
        self.scale = scale

    def _sample(self, action, view, age):
        track = self.tracks[action,view]
        count = len(track['samples'])
        index = int(age * self.fps + 1.e-9)
        return track, index % count if track['loop'] else min(index,count-1)

    def duration(self, action, view):
        return len(self.tracks[action,view]['samples']) / self.fps

    def frame(self, action, view, age):
        track,index = self._sample(action,view,age)
        return self.tiles[action,view][index], tuple(p*self.scale for p in track['pivot'])

    def turn_frame(self, turn):
        key = turn.action, 'arc'
        track = self.tracks[key]
        index = round(turn.progress * (len(track['samples'])-1))
        return self.tiles[key][index], tuple(p*self.scale for p in track['pivot']), track['samples'][index]['markers']

    def contact(self, action, view, marker):
        track = self.tracks[action,view]
        index = track['contact']
        px,py = track['pivot']
        x,y = track['samples'][index]['markers'][marker]['xy']
        return index/self.fps, ((x-px)*self.scale,(y-py)*self.scale)

    def close(self):
        for frames in self.tiles.values():
            for tile in frames:
                tile.close()
        self.tiles.clear()
