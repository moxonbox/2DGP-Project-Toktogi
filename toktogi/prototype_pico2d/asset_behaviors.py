"""Select one C-asset action from the current sensor/input facts with PyTrees.

Example: python asset_behaviors.py C221 유효지지 수면진동
A decision is an intent. The caller owns motion timing, physics and hit confirmation.
"""
import argparse
import json
from pathlib import Path

import py_trees as bt

ASSETS = Path(__file__).resolve().parents[2] / 'asset' / 'C'
STATUS = bt.common.Status


class Guard(bt.behaviour.Behaviour):
    def __init__(self, alternatives, facts):
        super().__init__(' 또는 '.join(' + '.join(group) for group in alternatives))
        self.groups = [frozenset(group) for group in alternatives]
        self.facts = facts

    def update(self):
        return STATUS.SUCCESS if any(group <= self.facts for group in self.groups) else STATUS.FAILURE


class AssetBehavior:
    def __init__(self, definition):
        self.facts = set()
        self.inputs = set()
        root = bt.composites.Selector(definition['code'], memory=False)
        for rule in definition['branches']:
            groups = rule['any_of']
            if not groups or not all(groups):
                raise ValueError(f"Empty guard for {rule['action']}")
            for group in groups:
                self.inputs.update(group)
            branch = bt.composites.Sequence(rule['action'], memory=False, children=[
                Guard(groups, self.facts), bt.behaviours.Running(name=rule['action'])
            ])
            root.add_child(branch)
        self.tree = bt.trees.BehaviourTree(root)
        self.last_facts = None
        self.last_action = None

    def combat_intent(self, facts, code, context):
        from combat_utility import SPECIES_ACTIONS, choose_combat_action
        selected = self.tick(facts)
        offense = set(SPECIES_ACTIONS.get(code, ())) - {'carapace_tuck', 'dive_reposition'}
        if selected not in offense:
            return selected
        candidates = [branch.name for branch in self.tree.root.children
                      if branch.name in offense and
                      any(group <= self.facts for group in branch.children[0].groups)]
        return choose_combat_action(code, context, candidates) or selected

    @classmethod
    def load(cls, code, assets=ASSETS):
        for path in assets.glob('C[0-9][0-9][0-9]_*/behavior_tree.json'):
            if path.parent.name.split('_', 1)[0] == code:
                return cls(json.loads(path.read_bytes()))
        raise ValueError(f'Unknown C asset: {code}')

    def tick(self, facts):
        """Replace the previous snapshot. Return the active intent, or None."""
        supplied = set(facts)
        if unknown := supplied - self.inputs:
            raise ValueError(f'Unknown input: {sorted(unknown)}')
        # Guards and Running leaves are pure; identical snapshots keep every node status.
        if supplied == self.last_facts:
            return self.last_action
        self.facts.clear()
        self.facts.update(supplied)
        self.tree.tick()
        root = self.tree.root
        self.last_facts = supplied
        self.last_action = root.tip().name if root.status == STATUS.RUNNING else None
        return self.last_action


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('asset')
    parser.add_argument('facts', nargs='*')
    args = parser.parse_args()
    actor = AssetBehavior.load(args.asset)
    print(actor.tick(args.facts) or '조건 미충족')
    print(bt.display.unicode_tree(actor.tree.root, show_status=True))
