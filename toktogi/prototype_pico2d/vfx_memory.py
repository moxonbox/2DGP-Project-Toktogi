"""Renderer reservation shared with E01 transactions, excluded from logical snapshots."""
LIMIT=48*1024*1024
SLACK=1024*1024

class RenderReservation:
    __slots__=('resident_bytes','_owner')
    def __init__(self):self.resident_bytes=0;self._owner=None
    def __deepcopy__(self,memo):return self
    def bind(self,owner):
        from weakref import ref
        self._owner=ref(owner)
    def reclaim(self):
        owner=self._owner() if self._owner else None
        if owner is None:return
        freed=owner.release_optional_memory()
        if type(freed) is not int or not 0<=freed<=self.resident_bytes:
            from water_physics import WaterFatal
            raise WaterFatal('Invalid E01 reclaimed reservation')
        self.resident_bytes-=freed

def shape(world):
    fx=world.fx
    return (len(world.sources),len(world.motion_sources),len(world.drops),len(world.ripples),len(world.pending),
        len(fx.particles),len(fx.bundles),len(fx.sources),len(fx.emitters),len(fx.generations),
        tuple((k,len(m.mask)) for k,m in sorted(fx.media.items())),len(fx.queue),len(fx.proofs),
        sum(len(v) for v in fx.proofs.values()),sum(len(v) for q in fx.queue for v in q.values() if isinstance(v,str)),
        tuple(len(d.lobes) for d in world.drops.values()))

def simulation_bytes(world):
    from vfx import owned_bytes
    from water_geometry import GeneratedSurface
    key=shape(world)
    cached=getattr(world,'_memory_measurement',None)
    fixed=world.mode=='generated' and not world.pending and all(type(s) is GeneratedSurface for s in world.sources.values())
    if cached and cached[0]==key and fixed:return cached[1]
    else:
        size=owned_bytes(world)
        world._memory_measurement=(key,size)
        return size

def guard(world,candidate=None,held=()):
    from water_physics import WaterFatal
    from vfx import owned_bytes
    # Full-world sums conservatively include immutable shared masks twice.
    simulation=simulation_bytes(world)+(simulation_bytes(candidate) if candidate is not None else simulation_bytes(world))
    reservation=getattr(world,'_render_reservation',None)
    resident=reservation.resident_bytes if reservation else 0
    if type(resident) is not int or resident<0:raise WaterFatal('Invalid E01 resident reservation')
    total=simulation+(owned_bytes(*held) if held else 0)+SLACK+resident
    if total>LIMIT and reservation:
        # Between frames only disposable upload caches may be reclaimed. The completed
        # framebuffer, water resources and logical current/candidate remain owned.
        reservation.reclaim()
        total-=resident-reservation.resident_bytes
    if total>LIMIT:raise WaterFatal('E01 current/candidate/render peak memory budget')
    return total
