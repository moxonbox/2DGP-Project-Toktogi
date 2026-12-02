"""A17/A18 own stock, commits and motion. Presentation never drives gameplay."""
from dataclasses import dataclass, field
from hashlib import sha256
from math import hypot, isfinite, sqrt
from pathlib import Path
import json
from environment import confined
from physics import CAP_HEIGHT, CAP_RADIUS, GRAVITY
from growth import launch_velocity, flight_plan

REVISION = 'fungi-r02'
PREPARE_SECONDS = .20
REUSE_SECONDS = .75


def configure_world(world, asset_root):
    root = Path(asset_root)
    source = root/'A/_pipeline_fungi_r02/runtime_source.json'
    world.fungal_bindings = ()
    world.fungal_glow_slots = {}
    if not source.exists():
        return
    data = json.loads(source.read_text(encoding='utf-8'))
    if data['schema'] != 'toktogi_fungal_source/1' or data['revision'] != REVISION:
        raise ValueError('Unsupported fungal source')
    assets = {}
    for code, row in data['assets'].items():
        directory = confined(root, row['directory'])
        payload = (directory/'manifest.json').read_bytes()
        manifest = json.loads(payload)
        if (sha256(payload).hexdigest() != row['sha256']
                or manifest['schema'] != 'toktogi_interactive_fungi/1'
                or manifest['folder_id'] != code or manifest['revision'] != REVISION
                or manifest['pass_order'] != ['sprite','base','normal','rm','emissive']
                or manifest['food_enabled'] or manifest['damage_enabled']
                or manifest['mirror_allowed']
                or manifest['normal_space'] != 'camera_R_right_G_up_B_toward_camera'
                or manifest['coverage_channel'] != 'base.alpha'):
            raise ValueError('Invalid fungal asset contract: '+code)
        for cell in manifest['cells']:
            if sha256(confined(directory, cell['file']).read_bytes()).hexdigest() != cell['sha256']:
                raise ValueError('Fungal sprite digest mismatch: '+code)
        assets[code] = (directory, manifest)
    bindings = []
    for row in getattr(world, 'fungal_layout', None) or data['bindings']:
        code = row['code']
        directory, manifest = assets[code]
        index = row['host_platform']
        platform = world.course.platforms[index]
        host = world.platform_ids[id(platform)]
        x, y = row['point']
        if (world.surface_art[host]['asset'] != 'A04' or not platform.x0 <= x <= platform.x1
                or y != platform.y or y >= data['water_y'] or not 0 < row['scale'] <= 1
                or row['yaw'] % 30 or not 0 <= row['yaw'] <= 360):
            raise ValueError('Invalid exposed deadwood attachment: '+row['instance_id'])
        binding = Binding(row['instance_id'], code, tuple(row['point']), row['scale'],
                          row['yaw'], host, directory, manifest, index,
                          tuple(row.get('projectile_velocity', ())))
        if code == 'A18' and (len(binding.projectile_velocity) != 2
                or not all(isfinite(v) for v in binding.projectile_velocity)
                or binding.projectile_velocity[1] >= 0):
            raise ValueError('A18 requires an upward game trajectory')
        if code in ('A17','A18'):
            binding.anchor('ostiole_center' if code == 'A17' else 'cup_opening_center')
            if code == 'A18':
                binding.cell('peridiole')
            bindings.append(binding)
        elif code == 'A16':
            slot = row['story_slot']
            if slot != index or tuple(row['point']) != (platform.x1-35, platform.y):
                raise ValueError('A16 must preserve Story substrate anchor')
            world.fungal_glow_slots[slot] = binding
        else:
            raise ValueError('Unsupported fungal binding')
    if len({b.key for b in bindings}) != len(bindings):
        raise ValueError('Duplicate fungal source identity')
    world.fungal_bindings = tuple(bindings)


@dataclass(frozen=True)
class Binding:
    key: str
    code: str
    point: tuple
    scale: float
    yaw: int
    host: tuple
    directory: Path
    manifest: dict = field(compare=False)
    host_index: int = 0
    projectile_velocity: tuple = ()

    def cell(self, clip='ready'):
        clip = self.manifest.get('aliases', {}).get(clip, clip)
        view = self.manifest['rotation_views'][str(self.yaw)]
        return next(c for c in self.manifest['cells'] if c['clip'] == clip and c['view'] == view)

    def anchor(self, name, clip='ready'):
        row = self.cell(clip)
        anchor = row['anchors'][name]['xy']
        return tuple(self.point[i]+(anchor[i]-row['pivot'][i])*self.scale for i in range(2))


def capsule_overlaps(x, foot_y, rect):
    """Strict capsule/rectangle overlap. A tangent has zero area and is rejected."""
    left, top, right, bottom = rect
    a, b = foot_y-CAP_HEIGHT+CAP_RADIUS, foot_y-CAP_RADIUS
    dx = max(left-x, 0., x-right)
    dy = max(top-b, 0., a-bottom)
    return dx*dx+dy*dy < CAP_RADIUS*CAP_RADIUS-1e-8


@dataclass
class Instance:
    binding: Binding
    stock: int = 1
    mature: bool = True
    opened: bool = True
    enabled: bool = True
    committed_at: float | None = None


class FungalLaunch:
    def __init__(self, world):
        self.world = world
        self.reset()

    def reset(self):
        self.generation = self.world.run_epoch
        self.instances = {b.key: Instance(b) for b in getattr(self.world,'fungal_bindings',())}
        self.pending = None
        self.sequence = 0
        self.ledger = {}
        self.projectiles = {}
        self.presentation = []
        self.launch_count = 0
        self.intro = False
        self.air_jump_ready = False

    def cancel(self):
        self.pending = None
        self.air_jump_ready = False

    def directional_jump(self, game, direction):
        """Spend one mushroom lift on a fresh A/D ballistic launch."""
        if (not self.air_jump_ready or game.support is not None or game.run != 'Playing'
                or game.time < game.hurt_until or game.prep or game.work):
            return False
        vx, vy = launch_velocity(game.growth_level, 0., False, False, 0, direction)
        velocity = vx, min(game.vy, vy)
        token = ('fungal_direction', self.generation, self.launch_count)
        if not game.physics.external_velocity('C011', velocity, token):
            return False
        self.air_jump_ready = False
        game.vx, game.vy = velocity
        game.view = 'right' if direction > 0 else 'left'
        game.yaw_angle = 0. if direction > 0 else 180.
        game.action = 'Jump'
        game.flight_started = game.time
        game.set_clip('jump_release')
        game.flight_delay = game.duration('jump_release', 'air_rise')
        plan = flight_plan(*velocity, game.flight_delay,
                           game.motion.track('flight_roll', game.view).duration,
                           wind=game.wind.acceleration)
        game.flight_height, game.flight_range, game.flight_turns, game.flight_period = plan
        game.flight_rotation = game.flight_turns > 0
        return True

    def body_clip(self, instance, now):
        if instance.stock:
            if self.pending and self.pending['source'] == instance.binding.key and instance.binding.code == 'A17':
                return 'prepare_high' if now-self.pending['at'] >= .10 else 'prepare_low'
            return 'ready'
        age = now-instance.committed_at if instance.committed_at is not None else 10.
        if instance.binding.code == 'A18':
            return 'spent'
        return 'release' if age < .12 else 'recover' if age < .55 else 'spent'

    def eligible(self, game, instance):
        b = instance.binding
        if (game.run != 'Playing' or self.intro or game.time < game.hurt_until
                or game.work or game.prep or game.space_pressed or game.jump_gauge_at is not None
                or not instance.enabled or not instance.mature or not instance.opened or not instance.stock
                or self.generation != self.world.run_epoch):
            return False
        if b.host_index>=len(self.world.course.platforms):return False
        platform = self.world.course.platforms[b.host_index]
        if self.world.platform_ids.get(id(platform)) != b.host or b.point[1] >= 400.:
            return False
        pose = game.physics._surfaces.get(id(platform))
        if pose is None or abs(pose.angle) > .001 or hypot(*pose.translation) > .01:
            return False
        opening, bounds = self.sensor(instance, game.time)
        ox, oy = opening
        # Narrow source geometry is deliberately overlap-only: no invented solid support.
        if not screen_overlap(game,b,self.body_clip(instance,game.time)):
            return False
        target = (game.x, min(max(oy, game.y-CAP_HEIGHT+CAP_RADIUS),game.y-CAP_RADIUS))
        return not game.physics.query_segment(opening,target)

    def sensor(self, instance, now):
        b=instance.binding
        opening=b.anchor('ostiole_center' if b.code=='A17' else 'cup_opening_center',self.body_clip(instance,now))
        x,y=opening
        row=b.cell(self.body_clip(instance,now))
        alpha,offset=fungal_coverage(str(b.directory),row['file'],b.scale,tuple(row['pivot']))
        box=alpha.getbbox();origin=tuple(round(b.point[i]+offset[i]) for i in (0,1))
        return opening,(origin[0]+box[0],origin[1]+box[1],origin[0]+box[2],origin[1]+box[3])

    def debug_sensors(self, game):
        for instance in self.instances.values():
            if not instance.enabled:continue
            opening,bounds=self.sensor(instance,game.time)
            yield bounds,self.eligible(game,instance),bool(self.pending and self.pending['source']==instance.binding.key)

    def candidate(self, game):
        if self.pending:
            return self.instances.get(self.pending['source'])
        choices = [i for i in self.instances.values() if self.eligible(game,i)]
        def order(instance):
            b=instance.binding
            x,y=b.anchor('ostiole_center' if b.code=='A17' else 'cup_opening_center')
            return hypot(game.x-x,game.y-CAP_HEIGHT/2-(y-12.5)),b.key
        return min(choices,key=order,default=None)

    def request(self, game):
        if self.pending:
            return False
        instance = self.candidate(game)
        if instance is None:
            return False
        self.sequence += 1
        self.pending = dict(source=instance.binding.key,generation=self.generation,
                            event_id=self.sequence,actor_id='C011',at=game.time)
        return True

    def commit(self, game, event):
        key = (event['source'],event['generation'],event['event_id'],event['actor_id'])
        if key in self.ledger:
            return self.ledger[key]
        instance = self.instances.get(event['source'])
        if event != self.pending or event['generation'] != self.generation or not instance or not self.eligible(game,instance):
            return None
        if game.time-event['at']+1e-9<PREPARE_SECONDS:return None
        b = instance.binding
        _, normal_vy = launch_velocity(game.growth_level,0.,False,False,0,1,strength=1.)
        velocity = (game.vx,min(game.vy,-sqrt(1.5*normal_vy*normal_vy)))
        delay = game.duration('jump_release','air_rise')
        plan = flight_plan(*velocity,delay,game.motion.track('flight_roll',game.view).duration,wind=game.wind.acceleration)
        opening = b.anchor('ostiole_center' if b.code == 'A17' else 'cup_opening_center',self.body_clip(instance,game.time))
        packet = None
        if b.code == 'A18':
            row = b.cell('peridiole'); box = row['bbox']['base']
            radius = max(1.,min(box[2]-box[0],box[3]-box[1])*b.scale*.5)
            position = (opening[0],opening[1]-radius-1.)
            if game.physics.query_segment(opening,position,radius):
                return None
            packet = dict(instance_id=f'{b.key}/{self.generation}/peridiole_00',source=b.key,
                          binding=b,
                          slot_id='peridiole_00',position=position,velocity=b.projectile_velocity,
                          radius=radius,phase='in_flight',anchor=None,anchor_surface=None,age=0.)
            packet['spawned_at']=game.time
        if not game.physics.external_velocity('C011',velocity,('fungal',)+key):
            return None
        game.vx,game.vy = velocity
        game.support = None
        game.prep = game.offer = game.elastic_at = game.transition = game.turn_origin = None
        game.recovery = 0.; game.launched = True
        game.launch_level = game.growth_level; game.launch_power = 1.
        game.flight_started = game.time; game.action = 'Jump'
        game.set_clip('jump_release'); game.flight_delay = delay
        game.flight_height,game.flight_range,game.flight_turns,game.flight_period = plan
        game.flight_rotation = game.flight_turns > 0
        instance.stock = 0; instance.committed_at = game.time
        receipt = dict(source_id=b.key,generation=self.generation,event_id=event['event_id'],
                       episode_id=f'{self.generation}:{event["event_id"]}',actor_id='C011',
                       kind='fungus_spore_puff_release' if b.code == 'A17' else 'fungus_peridiole_release',
                       point=opening,at=game.time,velocity=velocity,slot_id='peridiole_00' if packet else None,
                       peridiole_instance_id=packet['instance_id'] if packet else None)
        self.ledger[key] = receipt
        if packet:self.projectiles[packet['instance_id']] = packet
        # Dedicated one-shot presentation, never registered as ambient E V13.
        self.presentation.append(receipt)
        self.launch_count += 1
        self.air_jump_ready = True
        self.pending = None
        game.tell('포자 상승' if b.code == 'A17' else '소피자 사출 상승')
        return receipt

    def step(self, game, dt):
        if game.support is not None or game.time < game.hurt_until:
            self.air_jump_ready = False
        for instance in self.instances.values():
            if (not instance.stock and instance.committed_at is not None
                    and game.time-instance.committed_at >= REUSE_SECONDS):
                instance.stock = 1
        if self.pending:
            instance = self.instances.get(self.pending['source'])
            if not instance or not self.eligible(game,instance):self.cancel()
            elif game.time-self.pending['at']+1e-9 >= PREPARE_SECONDS:
                if self.commit(game,self.pending) is None:self.cancel()
        self.presentation[:] = [e for e in self.presentation if game.time-e['at'] < .75]
        for packet in self.projectiles.values():
            if packet['spawned_at']!=game.time:self._packet_step(game,packet,dt)

    def _packet_step(self, game, packet, dt):
        packet['age'] += dt
        if packet['anchor_surface']:
            surface = next((p for p in game.physics._surfaces.values() if p.id == packet['anchor_surface']),None)
            if surface:
                packet['anchor'] = surface.to_world(packet['anchor_local'])
            else:
                packet['phase'] = 'in_flight';packet['anchor_surface'] = None;packet['anchor'] = None
        if packet['phase']=='landed':
            if packet['anchor']:
                packet['position']=tuple(packet['anchor'][i]+packet['anchor_offset'][i] for i in range(2))
            return
        x,y = packet['position'];vx,vy = packet['velocity']
        wx,wy = game.wind.acceleration
        vx += wx*dt;vy += (GRAVITY+wy)*dt
        target = (x+vx*dt,y+vy*dt)
        hits = game.physics.query_segment((x,y),target,packet['radius'])
        if hits and not packet['anchor_surface']:
            identity,point,normal,_ = hits[0]
            surface = next((p for p in game.physics._surfaces.values() if p.id == identity[1]),None)
            packet['anchor'] = point
            packet['anchor_surface'] = identity[1]
            packet['anchor_local'] = surface.from_world(point) if surface else point
            packet['contact_age'] = packet['age']
            target = tuple(point[i]+normal[i]*(packet['radius']+.5) for i in range(2))
            packet['anchor_offset']=tuple(target[i]-point[i] for i in range(2))
            vx=vy=0.
            packet['phase'] = 'cord_unfurl' if normal[1] > -.5 else 'landed'
        elif hits:
            _,point,normal,_ = hits[0]
            target = tuple(point[i]+normal[i]*(packet['radius']+.5) for i in range(2))
            vx=vy=0.
        if packet['anchor'] and packet['phase'] != 'landed':
            ax,ay = packet['anchor'];dx,dy = target[0]-ax,target[1]-ay
            length = max(packet['radius']+1.,24*min(1.,(packet['age']-packet['contact_age'])/.20))
            distance = hypot(dx,dy)
            if distance > length:
                target = (ax+dx*length/distance,ay+dy*length/distance)
                vx*=.3;vy*=.3
            if packet['age']-packet['contact_age'] >= .20:packet['phase'] = 'tethered'
        packet['position'] = target;packet['velocity'] = (vx,vy)
        if target[1] > 600:packet['phase'] = 'landed'


@__import__('functools').lru_cache(maxsize=32)
def fungal_coverage(directory,file,scale,pivot):
    from PIL import Image
    with Image.open(Path(directory)/file) as packed:
        w=packed.width;h=packed.height//5
        with packed.crop((0,0,w,h)) as sprite:
            alpha=sprite.getchannel('A').resize((round(w*scale),round(h*scale)),Image.Resampling.NEAREST)
    return alpha,(-round(pivot[0]*scale),-round(pivot[1]*scale))

def screen_overlap(game,binding,clip):
    from PIL import ImageChops
    row=binding.cell(clip)
    alpha,offset=fungal_coverage(str(binding.directory),row['file'],binding.scale,tuple(row['pivot']))
    x,y=(round(binding.point[i]+offset[i]) for i in (0,1))
    sprite=game.assets.maps(game.visual())['sprite']
    px,py=game.assets.pivot
    gx=round(game.x-px);gy=round(game.y-py)+round(game.water.player_offset if game.water else 0.)
    box=(max(x,gx),max(y,gy),min(x+alpha.width,gx+sprite.width),min(y+alpha.height,gy+sprite.height))
    l,t,r,b=box
    if l>=r or t>=b:return False
    with alpha.crop((l-x,t-y,r-x,b-y)) as a,sprite.getchannel('A') as coverage,coverage.crop((l-gx,t-gy,r-gx,b-gy)) as c:
        with a.point([0]+[255]*255) as am,c.point([0]+[255]*255) as cm,ImageChops.multiply(am,cm) as intersection:return intersection.getbbox() is not None
