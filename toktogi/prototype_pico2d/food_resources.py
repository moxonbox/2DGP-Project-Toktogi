"""A07 food policy, fixed substrate placements and atomic per-bite transactions."""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class FoodPlacement:
    resource_pool_id: str
    substrate_object_id: str
    substrate_instance_id: tuple
    support_instance_id: tuple
    local_position: tuple
    zone: str
    food_resource_id: str = 'food_algae_graze'
    owner_object_id: str = 'env_algae_patch'
    placement_rule_id: str = 'PL21'
    edible_by_toktogi: bool = True
    placement_valid: bool = True
    submerged: bool = False
    resource_amount: int = 4
    regrowth_time: None = None


class FoodResources:
    """World.states is the stock store; aliases of one physical patch share stock."""
    def __init__(self, world):
        self.world = world
        self.placements = {}
        self.sequence = 0
        self.reservations = {}
        self.committed = set()

    def bind(self, placements):
        w = self.world
        foods = {e.key:e for e in w.targets('food')}
        if set(placements) != set(foods):
            raise ValueError('Every food entity needs exactly one placement.')
        supports = {key:p for p in w.course.platforms for key in (w.platform_ids[id(p)],)}
        pools = {}
        for key, row in placements.items():
            if (not isinstance(row, FoodPlacement) or not isinstance(row.resource_pool_id,str)
                    or not row.resource_pool_id.strip() or row.placement_rule_id != 'PL21'
                    or row.owner_object_id != 'env_algae_patch'
                    or row.food_resource_id != 'food_algae_graze'
                    or row.substrate_object_id not in ('env_wet_wood','env_wet_stone','plant_lemna_minor','env_wet_leaf_litter')
                    or not isinstance(row.substrate_instance_id,tuple) or not isinstance(row.support_instance_id,tuple)
                    or row.substrate_instance_id not in supports or row.support_instance_id not in supports
                    or row.zone not in ('Z1_floating_mat','Z2_emergent_objects','Z3_wet_bank')
                    or not isinstance(row.local_position,(tuple,list)) or len(row.local_position)!=2
                    or not all(type(v) in (int,float) and isfinite(v) for v in row.local_position)
                    or type(row.resource_amount) is not int or row.resource_amount<0
                    or row.regrowth_time is not None
                    or any(type(v) is not bool for v in (row.edible_by_toktogi,row.placement_valid,row.submerged))):
                raise ValueError('Invalid food identity, placement or stock contract.')
            p = supports[row.substrate_instance_id]
            point = (p.x0+row.local_position[0],p.y+row.local_position[1])
            support = supports[row.support_instance_id]
            if (point != foods[key].point or not support.x0 <= point[0] <= support.x1
                    or point[1] != support.y):
                raise ValueError('Food anchor must match the entity and its physical support.')
            art = getattr(w,'surface_art',{}).get(row.substrate_instance_id,{})
            expected={'A01':'plant_lemna_minor','A04':'env_wet_wood','A05':'env_wet_stone','A06':'env_wet_leaf_litter'}
            if art.get('asset') not in expected or expected[art['asset']] != row.substrate_object_id:
                raise ValueError('Food substrate does not match the authored surface asset.')
            identity=(row.substrate_instance_id,row.support_instance_id,point,row.resource_amount)
            if pools.setdefault(row.resource_pool_id,identity)!=identity:
                raise ValueError('Different patches cannot share a resource pool.')
        self.placements = dict(placements)
        self.reset()

    def reset(self):
        # Sequence stays monotonic across direct reset/rebind in the same World epoch.
        self.reservations.clear()
        self.committed.clear()
        for key,row in self.placements.items():
            self.world.states[key]=row.resource_amount

    def set_amount(self, key, amount):
        if type(amount) is not int or amount < 0:
            raise ValueError('Food stock must be a nonnegative integer.')
        row=self.placements.get(key)
        aliases=[k for k,r in self.placements.items() if r.resource_pool_id==row.resource_pool_id] if row else [key]
        for alias in aliases:self.world.states[alias]=amount

    def reachable(self, key, support, mouth_contact):
        row=self.placements.get(key)
        return (bool(mouth_contact) and self.eligible(key)
                and (row is None or self.world.platform_ids.get(id(support))==row.support_instance_id))

    def eligible(self, key):
        if self.world.states.get(key,0)<=0:
            return False
        row = self.placements.get(key)
        if row is None:
            # Compatibility worlds retain their existing abstract food targets.
            return not self.placements
        return (row.edible_by_toktogi and row.placement_valid and not row.submerged
                and row.food_resource_id=='food_algae_graze'
                and row.substrate_instance_id in self.world.platform_ids.values()
                and row.support_instance_id in self.world.platform_ids.values())

    def reserve(self, key, *, reachable):
        if not reachable or not self.eligible(key):
            return None
        self.sequence += 1
        token=(self.world.run_epoch,self.sequence)
        self.reservations[token]=key
        return token

    def cancel(self, token):
        self.reservations.pop(token,None)

    def commit(self, token, *, reachable):
        key=self.reservations.pop(token,None)
        if (key is None or token in self.committed or token[0]!=self.world.run_epoch
                or not reachable or not self.eligible(key)):
            return False
        row=self.placements.get(key)
        aliases=[k for k,r in self.placements.items() if r.resource_pool_id==row.resource_pool_id] if row else [key]
        amounts=[self.world.states[k] for k in aliases]
        if len(set(amounts))!=1 or type(amounts[0]) is not int or amounts[0]<=0:
            raise ValueError('Shared food stock diverged or became invalid.')
        for alias in aliases:self.world.states[alias]=amounts[0]-1
        self.committed.add(token)
        return True
