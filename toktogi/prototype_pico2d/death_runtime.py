"""Shared game-clock death state and presentation without new asset clips."""
from math import sin

DURATION = 1.2


def reset(actor):
    actor.dying = actor.dead = False
    actor.death_age = 0.


def step(actor, game, dt):
    """Handle an HP-zero actor while keeping its existing authored clip valid."""
    if getattr(actor, 'hp', 1) > 0:
        return False
    if not getattr(actor, 'dying', False):
        actor.dying = True
        actor.dead = False
        actor.death_age = 0.
        from combat_runtime import clear_source, release
        if actor is game:
            release(game)
        else:
            clear_source(game, actor)
        actor.behavior = actor.intent = 'dying'
        actor.committed = True
        for name in ('vx', 'vy', 'air_speed'):
            if hasattr(actor, name):
                setattr(actor, name, 0.)
        if hasattr(actor, 'support_anchor'):
            actor.support_anchor = None
        if hasattr(actor, 'bank_entry'):
            actor.bank_entry = None
        if hasattr(actor, 'retraction'):
            actor.retraction = None
        turn = getattr(actor, 'turn', None)
        if turn is not None:
            turn.origin = 0
    actor.death_age = min(DURATION, actor.death_age + max(0., dt))
    actor.dead = actor.death_age >= DURATION
    return True


def visual(actor):
    """Return pixel displacement, rotation degrees and opacity for a dying actor."""
    if not getattr(actor, 'dying', False):
        return 0., 0., 0., 255
    t = min(1., max(0., actor.death_age / DURATION))
    direction = getattr(actor, 'direction', 1)
    recoil = -direction * 5 * sin(min(1., t * 3) * 1.5707963267948966)
    shudder = sin(t * 65) * 2.5 * (1 - t)
    collapse = 15 * min(1., t / .65) ** 2
    angle = direction * 72 * min(1., t / .6)
    alpha = round(255 * max(0., 1 - max(0., t - .55) / .45))
    return recoil + shudder, collapse, angle, alpha


def paint_sprite(frame, image, origin, actor):
    """Draw death motion, preserving GPU textures without CPU pixel readback."""
    if not getattr(actor, 'dying', False):
        return False
    if getattr(actor, 'dead', False):
        return True
    dx, dy, angle, alpha = visual(actor)
    x, y = origin
    faded=DeathFrame(frame,alpha)
    faded.alpha_composite(image,(round(x+dx),round(y+dy)))
    return True

class DeathFrame:
    """Shared source-over fade; keep authored texture and pixel outline intact."""
    def __init__(self,frame,alpha):self.frame=frame;self.alpha=alpha
    def __getattr__(self,name):return getattr(self.frame,name)
    def alpha_composite(self,image,dest=(0,0)):
        if getattr(self.frame,'is_gpu_viewport',False):
            self.frame.flush();self.frame.canvas.presentation(getattr(self.frame,'presentation_tint',None),self.alpha)
            try:getattr(self.frame,'frame',self.frame).alpha_composite(image,dest)
            finally:self.frame.canvas.presentation()
        else:
            with image.copy() as tile,tile.getchannel('A') as channel:
                tile.putalpha(channel.point([round(v*self.alpha/255) for v in range(256)]))
                self.frame.alpha_composite(tile,dest)
    def paint_rig(self,*args,**kwargs):
        self.frame.flush();self.frame.canvas.presentation(getattr(self.frame,'presentation_tint',None),self.alpha)
        try:return getattr(self.frame,'frame',self.frame).paint_rig(*args,**kwargs)
        finally:self.frame.canvas.presentation()

class DeathCamera:
    """Animate an existing native rig through its camera, retaining GPU residency."""
    def __init__(self, camera, actor):
        self.camera = camera
        self.actor = actor

    def point(self, x, y):
        px, py = self.camera.point(x, y)
        dx, dy, _, _ = visual(self.actor)
        return px + dx, py + dy

    def __getattr__(self, name):
        return getattr(self.camera, name)
