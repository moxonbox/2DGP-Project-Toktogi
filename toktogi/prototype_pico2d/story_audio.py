"""Low-volume zone forest/pond/reeds ambience using the existing Pico2D mixer."""
from array import array
import ctypes
from hashlib import sha256
import json
from math import sin, pi
from pathlib import Path
from random import Random

AMB_CHANNEL = 0
DEFAULT_SFX_DIR = Path(__file__).resolve().parents[2] / "asset" / "E" / "SFX"


def ambient_pcm(rate, channels):
    samples = array('h')
    random = Random(11)
    wind = 0.
    duration = 4
    for index in range(rate*duration):
        time = index/rate
        wind = .985*wind+.015*random.uniform(-1,1)
        edge = min(1.,time/.04,(duration-time)/.04)
        chirp = max(0.,sin(2*pi*2*time))**12
        value = round(32767*edge*(.10*wind+.013*chirp*sin(2*pi*3100*time)))
        samples.extend([value]*channels)
    return samples.tobytes()


class StoryAudio:
    def __init__(self, backend, sfx_dir=None):
        self.mixer = backend.pico
        self.sfx_dir = Path(sfx_dir) if sfx_dir is not None else DEFAULT_SFX_DIR
        self.chunk = None
        self.buffer = None
        self.zone_chunks = {}
        self.zone_gains = {}
        self.zone = None
        self.channel = -1
        self.playing = False
        self.error = ''
        self.ready = bool(backend.pico.audio_on)
        if not self.ready:
            self.error = ' · 환경음 장치 사용 불가'
        else:
            self._preload_zones()

    def _preload_zones(self):
        manifest_path = self.sfx_dir / "sfx_manifest.json"
        if not manifest_path.is_file():
            return
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            amb = data.get("ambience")
            if not isinstance(amb, dict):
                return
            base = self.sfx_dir.resolve()
            for zone, row in amb.items():
                wav = (base / row["path"]).resolve()
                if base not in wav.parents or not wav.is_file():
                    continue
                if sha256(wav.read_bytes()).hexdigest() != row["sha256"]:
                    continue
                chunk = self.mixer.Mix_LoadWAV(str(wav).encode("utf-8"))
                if chunk:
                    self.zone_chunks[zone] = chunk
                    self.zone_gains[zone] = max(0., min(1., float(row.get("base_gain", 0.36))))
        except Exception:
            for chunk in self.zone_chunks.values():
                self.mixer.Mix_FreeChunk(chunk)
            self.zone_chunks.clear()
            self.zone_gains.clear()

    def _select_zone(self, zone):
        zone = {'lotus': 'pond'}.get(zone, zone)
        if zone in self.zone_chunks:
            return zone
        return 'shore' if 'shore' in self.zone_chunks else None

    def sync(self, active, zone='shore'):
        if not self.ready:
            return
        target_zone = self._select_zone(zone)
        zone_changed = active and target_zone is not None and target_zone != self.zone
        if active == self.playing and not zone_changed:
            return
        mixer = self.mixer
        if active:
            if target_zone is not None:
                if self.channel < 0 or target_zone != self.zone:
                    if self.channel >= 0:
                        mixer.Mix_HaltChannel(self.channel)
                    ch = mixer.Mix_PlayChannelTimed(AMB_CHANNEL, self.zone_chunks[target_zone], -1, -1)
                    if ch < 0:
                        self.ready = False
                        self.error = ' · 환경음 재생 실패'
                        return
                    self.channel = ch
                    self.zone = target_zone
                    mixer.Mix_Volume(self.channel, max(0, min(128, round(self.zone_gains[target_zone] * 128))))
                else:
                    mixer.Mix_Resume(self.channel)
            elif self.chunk is None:
                rate, fmt, channels = ctypes.c_int(), ctypes.c_uint16(), ctypes.c_int()
                if (not mixer.Mix_QuerySpec(ctypes.byref(rate),ctypes.byref(fmt),ctypes.byref(channels))
                        or fmt.value != mixer.AUDIO_S16SYS or not 8000 <= rate.value <= 192000
                        or channels.value not in (1,2)):
                    self.ready = False
                    self.error = ' · 환경음 형식 사용 불가'
                    return
                data = ambient_pcm(rate.value,channels.value)
                self.buffer = (ctypes.c_ubyte*len(data)).from_buffer_copy(data)
                self.chunk = mixer.Mix_QuickLoad_RAW(self.buffer,len(data))
                if not self.chunk:
                    self.ready = False
                    self.error = ' · 환경음 생성 실패'
                    return
                self.channel = mixer.Mix_PlayChannelTimed(AMB_CHANNEL,self.chunk,-1,-1)
                if self.channel < 0:
                    self.ready = False
                    self.error = ' · 환경음 재생 실패'
                    return
                mixer.Mix_Volume(self.channel,64)
            else:
                mixer.Mix_Resume(self.channel)
        elif self.channel >= 0:
            mixer.Mix_Pause(self.channel)
        self.playing = active

    def close(self):
        if self.channel >= 0 and (self.chunk is not None or self.zone_chunks):
            self.mixer.Mix_HaltChannel(self.channel)
        if self.chunk is not None:
            self.mixer.Mix_FreeChunk(self.chunk)
            self.chunk = None
        for chunk in self.zone_chunks.values():
            self.mixer.Mix_FreeChunk(chunk)
        self.zone_chunks.clear()
        self.zone_gains.clear()
        self.zone = None
        self.channel = -1
        self.buffer = None
        self.playing = False
        self.ready = False
