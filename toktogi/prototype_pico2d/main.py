"""Parse verification before importing application or initializing video."""

import argparse

from pathlib import Path



def main():

    parser=argparse.ArgumentParser(description='Toktogi Pico2D candidate')

    parser.add_argument('--verify-vfx',action='store_true',help='Headless EffectList environmental and external FX contracts')

    parser.add_argument('--verify-water',action='store_true',help='Headless E01 generated-surface physics and material checks')

    parser.add_argument('--verify-gpu',action='store_true',help='Hardware shader/palette/Bloom parity against every authored cell')

    parser.add_argument('--verify-native',action='store_true',help='SDL dummy gates; no physical device acceptance')

    parser.add_argument('--verify-performance',action='store_true',help='Current eight-scene SDL dummy performance gate')

    parser.add_argument('--verify',action='store_true',help='CPU-only acceptance checks')

    parser.add_argument('--profile',choices=('legacy','seamless','pond_test','predator_test','habitat','storyboard'),default='storyboard')

    parser.add_argument('--stenus-profile', choices=('labium', 'mandible', 'agile'), default='labium')

    parser.add_argument('--vfx-profile',help='Explicit EffectList v1.5 JSON profile (default off)')

    parser.add_argument('--renderer',choices=('auto','cpu','gpu','gpu_canvas'),default='auto',help='Material/Bloom compute backend')

    parser.add_argument('--physics',choices=('pymunk','legacy'),default='pymunk',help='Active native CCD and shared surface dynamics, or explicit legacy comparison controller')

    args=parser.parse_args()

    if args.verify_vfx:

        from verify_vfx import verify

        print(verify())

    elif args.verify_water:

        from verify_water import verify

        print(verify())

    elif args.verify_gpu:

        from verify_gpu import verify

        result=verify()

        print({k:v for k,v in result.items() if not k.endswith('sha256')})

    elif args.verify_performance:

        from verify_current_performance import verify

        result=verify()

        if not result['all_dummy_budgets_met']:raise SystemExit(1)

    elif args.verify_native:

        from verify_native_suite import verify

        verify()

    elif args.verify:

        from verify_all import verify

        verify()

    else:

        from app import App

        if args.vfx_profile is None and args.profile in ('habitat','storyboard'):

            from scene_atmosphere import GAMEPLAY_PROFILE

            args.vfx_profile=GAMEPLAY_PROFILE

        print(f'Toktogi npc-r3 | {Path(__file__).resolve()} | scene={args.profile} | renderer={args.renderer} | VFX={args.vfx_profile}')

        App(native=True,profile=args.profile,renderer=args.renderer,stenus_profile=args.stenus_profile,physics_backend=args.physics,freeze_startup_graph=True,vfx_profile=args.vfx_profile).run()



if __name__=='__main__':

    try:main()

    except Exception as error:

        raise SystemExit(f'Toktogi failed: {type(error).__name__}: {error}') from error
