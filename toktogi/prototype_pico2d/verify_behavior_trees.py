"""Exercise every declared branch and alternative using the installed PyTrees."""
import json
from pathlib import Path
from asset_behaviors import ASSETS, AssetBehavior, STATUS


def verify(asset_root=None):
    assets = ASSETS if asset_root is None else Path(asset_root) / 'C'
    folders = sorted(assets.glob('C[0-9][0-9][0-9]_*'))
    actions = alternatives = 0
    for folder in folders:
        spec = json.loads((folder/'behavior_tree.json').read_bytes())
        actor = AssetBehavior.load(spec['code'], assets)
        for branch in spec['branches']:
            actions += 1
            for group in branch['any_of']:
                assert actor.tick(group) == branch['action'], (spec['code'], group)
                assert actor.tick([]) is None
                alternatives += 1
        # Higher priority must interrupt the active lower-priority leaf and release it again.
        high, low = spec['branches'][0], spec['branches'][-1]
        assert actor.tick(low['any_of'][0]) == low['action']
        old_leaf = actor.tree.root.tip()
        assert actor.tick(high['any_of'][0] + low['any_of'][0]) == high['action']
        assert old_leaf.status == STATUS.INVALID
        assert actor.tick(low['any_of'][0]) == low['action']
    frog = AssetBehavior.load('C281', assets)
    assert frog.tick(['성체','유효표적']) != 'tongue_strike'
    assert frog.tick(['성체','유효표적','혀사거리','쿨다운0']) == 'orient_prey'
    fish = AssetBehavior.load('C261', assets)
    for facts, expected in [
        (['돌파허용','상부공간','수면접근'],'breach_launch'),
        (['돌파중','공중이탈'],'airborne_arc'),
        (['돌파중','공중이탈','정점통과'],'surface_fall'),
        (['돌파중','정점통과','입수교차'],'water_reentry')
    ]:
        assert fish.tick(facts) == expected
    return {'assets': len(folders), 'actions': actions, 'alternatives': alternatives}


if __name__ == '__main__':
    print(verify())
