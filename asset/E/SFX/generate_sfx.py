"""Generate P1 Toktogi SFX WAV assets and sfx_manifest.json.

Backends:
  offline : Pure-Python deterministic procedural Foley synthesis (zero API/network deps).
  veo     : Vertex AI Veo 3.1 (requires GOOGLE_CLOUD_PROJECT + ADC/OAuth + aiplatform API).
  omni    : Gemini Developer API Interactions v1beta (gemini-omni-1.2-flash, requires GEMINI_API_KEY).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
import random
import subprocess
import tempfile
import time
import wave
from array import array
from pathlib import Path

SAMPLE_RATE = 44100
CHANNELS = 1
SAMPLE_WIDTH = 2
SCHEMA = "toktogi_sfx_manifest/1"

# P1 14 logical cue groups and variants per SFX_Inventory.md (2026-12-01).
SPECS: tuple[dict, ...] = (
    # 1. player.jump
    {"key": "player.jump", "variant": "normal_low", "file": "player_jump_normal_low.wav", "gain": 0.58,
     "prompt": "Macro nature foley: tiny springtail insect soft quick leap off moss, subtle airy pop, clean dry single sound, no music, no speech."},
    {"key": "player.jump", "variant": "normal_mid", "file": "player_jump_normal_mid.wav", "gain": 0.62,
     "prompt": "Macro nature foley: tiny springtail insect crisp medium spring leap off leaf, short upward flick, clean dry single sound, no music, no speech."},
    {"key": "player.jump", "variant": "normal_high", "file": "player_jump_normal_high.wav", "gain": 0.66,
     "prompt": "Macro nature foley: tiny springtail insect taut high-energy spring jump, crisp snappy upward flick, clean dry single sound, no music, no speech."},
    {"key": "player.jump", "variant": "elastic_low", "file": "player_jump_elastic_low.wav", "gain": 0.64,
     "prompt": "Macro nature foley: tiny springy elastic rebound off wet leaf, taut resonant boing-flick, clean dry single sound, no music, no speech."},
    {"key": "player.jump", "variant": "elastic_high", "file": "player_jump_elastic_high.wav", "gain": 0.68,
     "prompt": "Macro nature foley: energetic elastic catapult spring rebound off taut leaf, bright crisp twang-snap, clean dry single sound, no music, no speech."},
    # 2. player.land (soft/hard x leaf/wood/soil/stone)
    {"key": "player.land", "variant": "soft_leaf", "file": "player_land_soft_leaf.wav", "gain": 0.52,
     "prompt": "Macro nature foley: tiny insect landing gently on a damp green leaf, soft leafy pat, clean dry single sound, no music, no speech."},
    {"key": "player.land", "variant": "soft_wood", "file": "player_land_soft_wood.wav", "gain": 0.54,
     "prompt": "Macro nature foley: tiny insect landing softly on wet deadwood bark, gentle hollow wooden tap, clean dry single sound, no music, no speech."},
    {"key": "player.land", "variant": "soft_soil", "file": "player_land_soft_soil.wav", "gain": 0.54,
     "prompt": "Macro nature foley: tiny insect landing softly on damp forest soil and leaf litter, muted earthy pat, clean dry single sound, no music, no speech."},
    {"key": "player.land", "variant": "soft_stone", "file": "player_land_soft_stone.wav", "gain": 0.54,
     "prompt": "Macro nature foley: tiny insect landing softly on wet mossy stone, delicate crisp mineral tap, clean dry single sound, no music, no speech."},
    {"key": "player.land", "variant": "hard_leaf", "file": "player_land_hard_leaf.wav", "gain": 0.68,
     "prompt": "Macro nature foley: heavy landing onto a broad wet leaf, distinct leafy slap and brief rustle, clean dry single sound, no music, no speech."},
    {"key": "player.land", "variant": "hard_wood", "file": "player_land_hard_wood.wav", "gain": 0.70,
     "prompt": "Macro nature foley: heavy landing onto damp hollow driftwood log, solid woody thud, clean dry single sound, no music, no speech."},
    {"key": "player.land", "variant": "hard_soil", "file": "player_land_hard_soil.wav", "gain": 0.70,
     "prompt": "Macro nature foley: heavy landing onto wet forest earth and moss, dull damp earthy thump, clean dry single sound, no music, no speech."},
    {"key": "player.land", "variant": "hard_stone", "file": "player_land_hard_stone.wav", "gain": 0.72,
     "prompt": "Macro nature foley: heavy landing onto wet river stone, sharp solid mineral clack-thud, clean dry single sound, no music, no speech."},
    # 3. combat.swing
    {"key": "combat.swing", "variant": "v1", "file": "combat_swing_v1.wav", "gain": 0.56,
     "prompt": "Macro nature foley: tiny rapid air swish from a small agile swipe, crisp brief whoosh, clean dry single sound, no music, no speech."},
    {"key": "combat.swing", "variant": "v2", "file": "combat_swing_v2.wav", "gain": 0.56,
     "prompt": "Macro nature foley: tight fast flick cutting air, light sharp swish variation, clean dry single sound, no music, no speech."},
    # 4. combat.impact
    {"key": "combat.impact", "variant": "body_v1", "file": "combat_impact_body_v1.wav", "gain": 0.76,
     "prompt": "Macro nature foley: firm organic strike hitting a small creature body, punchy muted thwack, clean dry single sound, no music, no speech."},
    {"key": "combat.impact", "variant": "body_v2", "file": "combat_impact_body_v2.wav", "gain": 0.76,
     "prompt": "Macro nature foley: brisk counter-strike impact against soft organic target, tight thump-smack, clean dry single sound, no music, no speech."},
    {"key": "combat.impact", "variant": "hard_v1", "file": "combat_impact_hard_v1.wav", "gain": 0.78,
     "prompt": "Macro nature foley: sharp strike hitting hard beetle chitin carapace, crisp woody-chitin clack, clean dry single sound, no music, no speech."},
    {"key": "combat.impact", "variant": "hard_v2", "file": "combat_impact_hard_v2.wav", "gain": 0.78,
     "prompt": "Macro nature foley: clean counter hit on hard insect shell, bright dense snap-knock, clean dry single sound, no music, no speech."},
    # 5. player.hurt
    {"key": "player.hurt", "variant": "v1", "file": "player_hurt_v1.wav", "gain": 0.82,
     "prompt": "Game feedback foley: short distinct stinging impact when tiny hero takes a hit, sharp descending crunch-thud, clean dry single sound, no music, no speech."},
    {"key": "player.hurt", "variant": "v2", "file": "player_hurt_v2.wav", "gain": 0.82,
     "prompt": "Game feedback foley: quick unmistakable damage jolt on small creature, tight low punch with brief brittle sting, clean dry single sound, no music, no speech."},
    # 6. threat.warning
    {"key": "threat.warning", "variant": "ground", "file": "threat_warning_ground.wav", "gain": 0.74,
     "prompt": "Game telegraph foley: tense dry insectoid chitin rattle and rising warning click before ground ambush, clean dry sound, no music, no speech."},
    {"key": "threat.warning", "variant": "water", "file": "threat_warning_water.wav", "gain": 0.74,
     "prompt": "Game telegraph foley: taut water-surface meniscus ripple tension and quick wet click before water predator strike, clean dry sound, no music, no speech."},
    {"key": "threat.warning", "variant": "fish", "file": "threat_warning_fish.wav", "gain": 0.78,
     "prompt": "Game telegraph foley: rising underwater pond swirl and tense bubble shimmer warning before fish breach, clean dry sound, no music, no speech."},
    # 7. object.shell_break
    {"key": "object.shell_break", "variant": "v1", "file": "object_shell_break_v1.wav", "gain": 0.76,
     "prompt": "Macro nature foley: small dry spiny seed husk cracking open and shattering into tiny brittle fragments, clean dry single sound, no music, no speech."},
    {"key": "object.shell_break", "variant": "v2", "file": "object_shell_break_v2.wav", "gain": 0.76,
     "prompt": "Macro nature foley: brittle thorny pod snapping and bursting into dry crisp shards, clean dry single sound, no music, no speech."},
    # 8. resource.collect
    {"key": "resource.collect", "variant": "v1", "file": "resource_collect_v1.wav", "gain": 0.68,
     "prompt": "Game feedback foley: delicate organic seed pickup confirmation, gentle warm wooden droplet chime pop, clean dry single sound, no music, no speech."},
    {"key": "resource.collect", "variant": "v2", "file": "resource_collect_v2.wav", "gain": 0.68,
     "prompt": "Game feedback foley: bright tiny botanical seed collect pluck with soft rising overtone, clean dry single sound, no music, no speech."},
    # 9. resource.consume
    {"key": "resource.consume", "variant": "v1", "file": "resource_consume_v1.wav", "gain": 0.60,
     "prompt": "Macro nature foley: tiny crisp nibble chewing a moist green leaf or moss bit, short gentle organic crunch, clean dry single sound, no music, no speech."},
    {"key": "resource.consume", "variant": "v2", "file": "resource_consume_v2.wav", "gain": 0.60,
     "prompt": "Macro nature foley: quick delicate tiny bite into fresh wet plant tissue, soft moist munch, clean dry single sound, no music, no speech."},
    # 10. progress.confirm (3 distinct variants)
    {"key": "progress.confirm", "variant": "beacon", "file": "progress_confirm_beacon.wav", "gain": 0.74,
     "prompt": "Game feedback sound: warm glowing forest lantern lighting up, gentle resonant two-note organic chime, clean dry single sound, no speech."},
    {"key": "progress.confirm", "variant": "checkpoint", "file": "progress_confirm_checkpoint.wav", "gain": 0.78,
     "prompt": "Game feedback sound: calm woodland checkpoint activated, clear three-note ascending wooden marimba bell harmony, clean dry single sound, no speech."},
    {"key": "progress.confirm", "variant": "clear", "file": "progress_confirm_clear.wav", "gain": 0.84,
     "prompt": "Game feedback sound: peaceful nature stage cleared fanfare, luminous four-note ascending harp-bell chord resolving warmly, clean dry sound, no speech."},
    # 11. run.failed
    {"key": "run.failed", "variant": "v1", "file": "run_failed_v1.wav", "gain": 0.76,
     "prompt": "Game feedback sound: brief subdued falling failure cue, gentle descending hollow wooden tone fading into quiet, clean dry sound, no speech."},
    # 12. fungus.puff (A17)
    {"key": "fungus.puff", "variant": "v1", "file": "fungus_puff_v1.wav", "gain": 0.72,
     "prompt": "Macro nature foley: ripe puffball mushroom suddenly puffing out a burst of dry spores, soft elastic pop followed by brief airy poof, clean dry single sound, no music, no speech."},
    {"key": "fungus.puff", "variant": "v2", "file": "fungus_puff_v2.wav", "gain": 0.72,
     "prompt": "Macro nature foley: small fungus sac releasing compressed air and spore cloud, crisp hollow pfft burst, clean dry single sound, no music, no speech."},
    # 13. fungus.splash_launch (A18)
    {"key": "fungus.splash_launch", "variant": "v1", "file": "fungus_splash_launch_v1.wav", "gain": 0.76,
     "prompt": "Macro nature foley: raindrop striking a tiny bird's-nest fungus splash cup launching a droplet packet upward, crisp wet plop-flick splash, clean dry single sound, no music, no speech."},
    {"key": "fungus.splash_launch", "variant": "v2", "file": "fungus_splash_launch_v2.wav", "gain": 0.76,
     "prompt": "Macro nature foley: miniature water-cup catapult splash ejecting a seed packet, tight liquid pop with upward water flick, clean dry single sound, no music, no speech."},
    # 14. fish.surface (C261 exit / reentry)
    {"key": "fish.surface", "variant": "exit", "file": "fish_surface_exit.wav", "gain": 0.74, "tier": "P1",
     "prompt": "Macro nature foley: small pond fish sharply breaching upward out of still water, bright brisk upward water break and spray, clean dry single sound, no music, no speech."},
    {"key": "fish.surface", "variant": "reentry", "file": "fish_surface_reentry.wav", "gain": 0.74, "tier": "P1",
     "prompt": "Macro nature foley: small pond fish plunging back into calm water, deeper resonant hollow splash-plunge and brief bubbles, clean dry single sound, no music, no speech."},

    # --- P2 · Optional Secondary 11 groups ---
    # 15. locomotion.step
    {"key": "locomotion.step", "variant": "walk_leaf", "file": "locomotion_step_walk_leaf.wav", "gain": 0.34, "tier": "P2",
     "prompt": "Macro nature foley: tiny light insect footstep pat on damp green leaf, very quiet subtle tap, clean dry single sound, no music, no speech."},
    {"key": "locomotion.step", "variant": "walk_wood", "file": "locomotion_step_walk_wood.wav", "gain": 0.36, "tier": "P2",
     "prompt": "Macro nature foley: tiny delicate insect step on wet deadwood bark, soft hollow wooden tick, clean dry single sound, no music, no speech."},
    {"key": "locomotion.step", "variant": "walk_soil", "file": "locomotion_step_walk_soil.wav", "gain": 0.34, "tier": "P2",
     "prompt": "Macro nature foley: tiny insect step on damp forest soil litter, soft muted earthy pat, clean dry single sound, no music, no speech."},
    {"key": "locomotion.step", "variant": "walk_stone", "file": "locomotion_step_walk_stone.wav", "gain": 0.38, "tier": "P2",
     "prompt": "Macro nature foley: tiny insect step on wet river stone, crisp delicate mineral tick, clean dry single sound, no music, no speech."},
    {"key": "locomotion.step", "variant": "run_leaf", "file": "locomotion_step_run_leaf.wav", "gain": 0.42, "tier": "P2",
     "prompt": "Macro nature foley: brisk tiny insect scurrying step on damp leaf, quick crisp leafy tap, clean dry single sound, no music, no speech."},
    {"key": "locomotion.step", "variant": "run_wood", "file": "locomotion_step_run_wood.wav", "gain": 0.44, "tier": "P2",
     "prompt": "Macro nature foley: brisk tiny insect scurrying step on wet wood, crisp hollow wooden tap, clean dry single sound, no music, no speech."},
    {"key": "locomotion.step", "variant": "run_soil", "file": "locomotion_step_run_soil.wav", "gain": 0.42, "tier": "P2",
     "prompt": "Macro nature foley: brisk tiny insect running step on damp forest humus, snappy muted earthy pat, clean dry single sound, no music, no speech."},
    {"key": "locomotion.step", "variant": "run_stone", "file": "locomotion_step_run_stone.wav", "gain": 0.46, "tier": "P2",
     "prompt": "Macro nature foley: brisk tiny insect running step on wet stone, sharp crisp mineral click, clean dry single sound, no music, no speech."},
    # 16. jump.gauge
    {"key": "jump.gauge", "variant": "enter", "file": "jump_gauge_enter.wav", "gain": 0.46, "tier": "P2",
     "prompt": "Game feedback foley: subtle spring tension click when charging jump gauge, crisp quiet organic notch, clean dry single sound, no music, no speech."},
    {"key": "jump.gauge", "variant": "loop", "file": "jump_gauge_loop.wav", "gain": 0.28, "tier": "P2", "loop": True,
     "prompt": "Game feedback foley: quiet seamless looping elastic tension hum while holding jump charge, low soft organic vibration, no music, no speech."},
    {"key": "jump.gauge", "variant": "confirm", "file": "jump_gauge_confirm.wav", "gain": 0.50, "tier": "P2",
     "prompt": "Game feedback foley: taut spring charge release lock confirmation, brief bright organic snap, clean dry single sound, no music, no speech."},
    # 17. growth.level_up
    {"key": "growth.level_up", "variant": "v1", "file": "growth_level_up_v1.wav", "gain": 0.66, "tier": "P2",
     "prompt": "Game feedback sound: gentle warm botanical growth level-up chime, bright rising three-note wooden harmonic shimmer, clean dry sound, no speech."},
    # 18. fungus.glow_activate (A16)
    {"key": "fungus.glow_activate", "variant": "v1", "file": "fungus_glow_activate_v1.wav", "gain": 0.54, "tier": "P2",
     "prompt": "Game feedback sound: soft bioluminescent mushroom pulse activation, warm airy glass-bell bloom, clean dry single sound, no music, no speech."},
    {"key": "fungus.glow_activate", "variant": "v2", "file": "fungus_glow_activate_v2.wav", "gain": 0.54, "tier": "P2",
     "prompt": "Game feedback sound: delicate glowing woodland mushroom resonance shimmer, soft harmonic swell, clean dry single sound, no music, no speech."},
    # 19. fungus.prepare (A17 / A18)
    {"key": "fungus.prepare", "variant": "a17_enter", "file": "fungus_prepare_a17_enter.wav", "gain": 0.48, "tier": "P2",
     "prompt": "Macro nature foley: soft elastic puffball mushroom compressing slightly under pressure, subtle spongy squeeze, clean dry single sound, no music, no speech."},
    {"key": "fungus.prepare", "variant": "a18_enter", "file": "fungus_prepare_a18_enter.wav", "gain": 0.48, "tier": "P2",
     "prompt": "Macro nature foley: tiny bird's-nest fungus splash cup filling and flexing with water tension, subtle wet cup squeak, clean dry single sound, no music, no speech."},
    {"key": "fungus.prepare", "variant": "cancel", "file": "fungus_prepare_cancel.wav", "gain": 0.42, "tier": "P2",
     "prompt": "Macro nature foley: gentle soft relaxation of a compressed mushroom without popping, muted low organic exhale, clean dry single sound, no music, no speech."},
    # 20. peridiole.contact
    {"key": "peridiole.contact", "variant": "cord_unfurl", "file": "peridiole_contact_cord_unfurl.wav", "gain": 0.50, "tier": "P2",
     "prompt": "Macro nature foley: tiny wet sticky fungal seed adhering to wood and silk cord unfurling briskly, delicate wet zip-stick, clean dry single sound, no music, no speech."},
    {"key": "peridiole.contact", "variant": "tethered", "file": "peridiole_contact_tethered.wav", "gain": 0.46, "tier": "P2",
     "prompt": "Macro nature foley: tiny silk cord pulling taut and anchoring a seed packet, subtle soft pluck-snap, clean dry single sound, no music, no speech."},
    {"key": "peridiole.contact", "variant": "landed", "file": "peridiole_contact_landed.wav", "gain": 0.48, "tier": "P2",
     "prompt": "Macro nature foley: tiny damp fungal seed packet settling onto moss or bark, soft wet plip, clean dry single sound, no music, no speech."},
    # 21. vegetation.rustle
    {"key": "vegetation.rustle", "variant": "leaf_v1", "file": "vegetation_rustle_leaf_v1.wav", "gain": 0.44, "tier": "P2",
     "prompt": "Macro nature foley: single damp broad leaf bending and springing back softly, light crisp leafy swish, clean dry single sound, no music, no speech."},
    {"key": "vegetation.rustle", "variant": "leaf_v2", "file": "vegetation_rustle_leaf_v2.wav", "gain": 0.44, "tier": "P2",
     "prompt": "Macro nature foley: subtle rustle of floating duckweed or reed leaf flexing gently, soft airy foliage brush, clean dry single sound, no music, no speech."},
    {"key": "vegetation.rustle", "variant": "fungi_v1", "file": "vegetation_rustle_fungi_v1.wav", "gain": 0.42, "tier": "P2",
     "prompt": "Macro nature foley: tiny slender mushroom stem brushed lightly and wobbling back, soft rubbery botanical brush, clean dry single sound, no music, no speech."},
    {"key": "vegetation.rustle", "variant": "fungi_v2", "file": "vegetation_rustle_fungi_v2.wav", "gain": 0.42, "tier": "P2",
     "prompt": "Macro nature foley: small delicate woodland fungus cap tapped gently, brief hollow soft spring wobble, clean dry single sound, no music, no speech."},
    # 22. water.small_contact
    {"key": "water.small_contact", "variant": "drop_v1", "file": "water_small_contact_drop_v1.wav", "gain": 0.44, "tier": "P2",
     "prompt": "Macro nature foley: single tiny water droplet falling onto still pond water, crisp delicate plip, clean dry single sound, no music, no speech."},
    {"key": "water.small_contact", "variant": "drop_v2", "file": "water_small_contact_drop_v2.wav", "gain": 0.44, "tier": "P2",
     "prompt": "Macro nature foley: tiny dewdrop hitting calm water surface, light bright liquid blip, clean dry single sound, no music, no speech."},
    {"key": "water.small_contact", "variant": "foot_v1", "file": "water_small_contact_foot_v1.wav", "gain": 0.36, "tier": "P2",
     "prompt": "Macro nature foley: insect foot lightly dimpling water meniscus, very tiny subtle wet ripple tick, clean dry single sound, no music, no speech."},
    {"key": "water.small_contact", "variant": "foot_v2", "file": "water_small_contact_foot_v2.wav", "gain": 0.36, "tier": "P2",
     "prompt": "Macro nature foley: water strider foot touching calm pond film, delicate miniature wet pat, clean dry single sound, no music, no speech."},
    # 23. water.merge
    {"key": "water.merge", "variant": "v1", "file": "water_merge_v1.wav", "gain": 0.38, "tier": "P2",
     "prompt": "Macro nature foley: two tiny water droplets coalescing together on a leaf, very subtle soft liquid bloop, clean dry single sound, no music, no speech."},
    {"key": "water.merge", "variant": "v2", "file": "water_merge_v2.wav", "gain": 0.38, "tier": "P2",
     "prompt": "Macro nature foley: miniature dewdrop merging softly into wet bead, quiet delicate watery pop, clean dry single sound, no music, no speech."},
    # 24. web.work (C212)
    {"key": "web.work", "variant": "tension", "file": "web_work_tension.wav", "gain": 0.48, "tier": "P2",
     "prompt": "Macro nature foley: taut spider silk strand vibrating softly when disturbed, subtle high dry silk twang, clean dry single sound, no music, no speech."},
    {"key": "web.work", "variant": "damage", "file": "web_work_damage.wav", "gain": 0.54, "tier": "P2",
     "prompt": "Macro nature foley: delicate spider web threads snapping and tearing slightly, crisp brief dry silk snap, clean dry single sound, no music, no speech."},
    {"key": "web.work", "variant": "repair", "file": "web_work_repair.wav", "gain": 0.46, "tier": "P2",
     "prompt": "Macro nature foley: spider pulling fresh silk thread tight across wood, subtle rising dry silk tighten, clean dry single sound, no music, no speech."},
    # 25. ui.feedback
    {"key": "ui.feedback", "variant": "move", "file": "ui_feedback_move.wav", "gain": 0.46, "tier": "P2",
     "prompt": "Game UI sound: soft natural wooden menu cursor tick, clean minimal organic click, dry single sound, no music, no speech."},
    {"key": "ui.feedback", "variant": "confirm", "file": "ui_feedback_confirm.wav", "gain": 0.56, "tier": "P2",
     "prompt": "Game UI sound: warm gentle organic confirm chime click, crisp two-tone wooden tap, dry single sound, no music, no speech."},
    {"key": "ui.feedback", "variant": "cancel", "file": "ui_feedback_cancel.wav", "gain": 0.50, "tier": "P2",
     "prompt": "Game UI sound: soft subdued descending wooden menu back/cancel tap, clean dry single sound, no music, no speech."},
    {"key": "ui.feedback", "variant": "pause", "file": "ui_feedback_pause.wav", "gain": 0.54, "tier": "P2",
     "prompt": "Game UI sound: gentle calm descending two-note organic pause tone, subtle wooden chime, dry single sound, no music, no speech."},
    {"key": "ui.feedback", "variant": "resume", "file": "ui_feedback_resume.wav", "gain": 0.54, "tier": "P2",
     "prompt": "Game UI sound: gentle bright ascending two-note organic resume tone, subtle wooden chime, dry single sound, no music, no speech."},
)

# Gameplay additions use separate files; StoryAudio's AMB files and gains stay intact.
SPECS += tuple(
    {"key": key, "variant": variant, "file": key.replace('.', '_') + '_' + variant + '.wav',
     "gain": gain, "tier": "P2", "loop": key == "habitat.ambient",
     "prompt": prompt + ", no speech or music."}
    for key, variant, gain, prompt in (
        ("player.dying", "collapse", .76, "Small creature collapsing, dry impact, fading trembling exhale"),
        ("player.dying", "drown", .72, "Small creature sinking, soft descending bubbles and water hush"),
        ("predator.action", "tongue", .55, "Quick sticky wet tongue flick"),
        ("predator.action", "reel", .46, "Sticky elastic tongue tension and retracting wet pull"),
        ("predator.action", "gulp", .48, "Brief hollow organic gulp"),
        ("predator.action", "silk", .48, "Fine silk strand snap and rapid airy zip"),
        ("predator.action", "water_dash", .48, "Tiny fast surface water skid and spray"),
        ("predator.action", "litter", .40, "Dry soft soil litter scatter"),
        ("predator.action", "heavy_land", .65, "Heavy frog landing with leaf slap and pond ripple"),
        ("habitat.ambient", "shore", .32, "Quiet forest floor breeze with sparse distant insect chirps"),
        ("habitat.ambient", "pond", .32, "Quiet pond lapping with sparse small water bubbles"),
        ("habitat.ambient", "reeds", .30, "Quiet reed rustling with sparse insect chirps"),
    )
)

# Alternate contacts reduce repeated-sample rhythm using the existing audio RNG.
SPECS = tuple({**row, 'gain': round(row['gain']*.75, 3)}
              if row['key'] == 'locomotion.step' else row for row in SPECS)
SPECS += tuple({**row, 'variant': row['variant']+f'_v{take}',
                'file': row['file'].replace('.wav', f'_v{take}.wav')}
               for row in SPECS if row['key'] == 'locomotion.step' for take in (2, 3))

# Separate AMB range (not part of the 25 SFX groups per SFX_Inventory.md).
AMB_SPECS: tuple[dict, ...] = (
    {"zone": "shore", "file": "amb_shore.wav", "gain": 0.36, "duration": 8.0,
     "prompt": "Seamless calm damp forest floor ambience: gentle low breeze through moss and wet logs, faint distant woodland insects, quiet subtle background, no music, no speech."},
    {"zone": "pond", "file": "amb_pond.wav", "gain": 0.36, "duration": 8.0,
     "prompt": "Seamless calm woodland pond ambience: gentle soft water lapping against floating leaves, light open air breeze, quiet subtle background, no music, no speech."},
    {"zone": "reeds", "file": "amb_reeds.wav", "gain": 0.38, "duration": 8.0,
     "prompt": "Seamless lakeside reed bed ambience: soft dry rustling reed stalks in gentle wind, light open shore air, quiet subtle background, no music, no speech."},
)


# --- Pure-Python DSP helpers (offline fallback, zero external dependencies) ---

def _env(t: float, attack: float, decay: float) -> float:
    if t < 0.0:
        return 0.0
    if attack > 0.0 and t < attack:
        return t / attack
    return math.exp(-(t - attack) / max(decay, 1e-5))


class _Biquad:
    """Simple RBJ biquad filter for shaping procedural Foley noise/resonances."""

    def __init__(self, mode: str, freq: float, q: float = 1.0, rate: int = SAMPLE_RATE):
        w0 = 2.0 * math.pi * max(20.0, min(freq, rate * 0.45)) / rate
        cw, sw = math.cos(w0), math.sin(w0)
        alpha = sw / (2.0 * max(q, 0.1))
        if mode == "lp":
            b0, b1, b2 = (1 - cw) / 2, 1 - cw, (1 - cw) / 2
        elif mode == "hp":
            b0, b1, b2 = (1 + cw) / 2, -(1 + cw), (1 + cw) / 2
        else:  # bp
            b0, b1, b2 = alpha, 0.0, -alpha
        a0, a1, a2 = 1 + alpha, -2 * cw, 1 - alpha
        self.b0, self.b1, self.b2 = b0 / a0, b1 / a0, b2 / a0
        self.a1, self.a2 = a1 / a0, a2 / a0
        self.x1 = self.x2 = self.y1 = self.y2 = 0.0

    def step(self, x: float) -> float:
        y = self.b0 * x + self.b1 * self.x1 + self.b2 * self.x2 - self.a1 * self.y1 - self.a2 * self.y2
        self.x2, self.x1 = self.x1, x
        self.y2, self.y1 = self.y1, y
        return y


def _peak_scale(buf, peak):
    gain = peak / max(max(map(abs, buf)), 1e-9)
    return [sample * gain for sample in buf]


def _render_buffer(duration: float, fn) -> list[float]:
    n = round(duration * SAMPLE_RATE)
    attack = min(round(.002 * SAMPLE_RATE), n // 8)
    release = max(round(.028 * SAMPLE_RATE), n * 2 // 5)
    window = []
    for i in range(n):
        edge = min(1., i / attack, (n - 1 - i) / release)
        window.append(.5 - .5 * math.cos(math.pi * edge))
    buf = [fn(i / SAMPLE_RATE, i) * gain for i, gain in enumerate(window)]
    # Remove DC under the same envelope so both endpoints stay at zero.
    dc = sum(buf) / sum(window)
    return _peak_scale([v - dc * w for v, w in zip(buf, window)], .88)


def _wood_notes(duration, notes, gap, decay, rng):
    mallet = _Biquad("bp", 1650, .85)

    def fn(t, _):
        sound = 0.
        for i, freq in enumerate(notes):
            dt = t - i * gap
            if dt < 0.:
                break
            phase = math.tau * freq * dt
            sound += math.sin(phase) * _env(dt, .003, decay)
            sound += .38 * math.sin(phase * 2.76) * _env(dt, .0016, decay * .33)
            sound += .18 * math.sin(phase * 5.21) * _env(dt, .001, decay * .13)
            sound += .09 * math.sin(phase * .994) * _env(dt, .004, decay * 1.15)
            sound += 1.15 * mallet.step(rng.uniform(-1, 1)) * _env(dt, .0015, .006)
        return sound

    return _render_buffer(duration, fn)


def _bubble(t, hz, decay, glide):
    if t < 0.:
        return 0.
    # Minnaert pitch scales with inverse radius. Integrate the relaxing
    # frequency so changing cavity size never introduces phase discontinuities.
    relaxation = decay * .38
    phase = math.tau * hz * (t + glide * relaxation * -math.expm1(-t / relaxation))
    return (math.sin(phase) + .16 * math.sin(2.04 * phase) * math.exp(-t / relaxation)) * _env(t, .0025, decay)


def _wet_foley(duration, bubbles, splash_hz, splash_gain, rng, *, wash=.03):
    splash = _Biquad("bp", splash_hz, .85)
    pressure = _Biquad("lp", splash_hz * .28, .73)

    def fn(t, _):
        noise = rng.uniform(-1, 1)
        spray = splash_gain * _env(t, .004, wash)
        water = .8 * pressure.step(noise) * _env(t, .009, wash)
        for at, pitch, decay, glide, gain in bubbles:
            dt = t - at
            water += gain * _bubble(dt, pitch, decay, glide)
            spray += gain * .55 * _env(dt, .002, .008)
        return water + splash.step(noise) * spray

    return _render_buffer(duration, fn)


def _organic_loop(duration, rng, lows, texture, swell_cycles, depth, *, gauge=False):
    n = round(duration * SAMPLE_RATE)
    overlap = n // 8
    wind = _Biquad("lp", lows, .72)
    grains = _Biquad("bp", texture, 1.15)
    raw = []
    for i in range(n + overlap):
        phase = math.tau * (i % n) / n
        noise = rng.uniform(-1, 1)
        breath = .73 + .27 * math.cos(swell_cycles * phase)
        ripples = .61 + .24 * math.cos((swell_cycles + 1) * phase + .8)
        raw.append(wind.step(noise) * breath + depth * grains.step(noise) * ripples)
    # The boundary follows consecutive samples of the same filtered noise.
    for i in range(overlap):
        blend = .5 - .5 * math.cos(math.pi * i / overlap)
        raw[i] = raw[n + i] * (1. - blend) + raw[i] * blend
    buf = raw[:n]
    if gauge:
        for i in range(n):
            phase = math.tau * i / n
            tension = .84 + .09 * math.cos(3 * phase) + .07 * math.cos(5 * phase)
            buf[i] += tension * (.10 * math.cos(118 * phase) + .043 * math.cos(193 * phase)
                                 + .022 * math.cos(311 * phase))
    # Start at a quiet crossing within the first few milliseconds of the circular bed.
    seam = min(range(round(.005 * SAMPLE_RATE)), key=lambda i: abs(buf[i] - buf[i - 1]))
    dc = sum(buf) / n
    return _peak_scale([sample - dc for sample in buf[seam:] + buf[:seam]], .38 if gauge else .25)

def _synth_cue(key: str, variant: str) -> list[float]:
    seed = int(hashlib.sha256(f"{key}:{variant}".encode()).hexdigest()[:8], 16)
    rng = random.Random(seed)

    if key == "habitat.ambient":
        low, texture, gusts, depth = {
            "shore": (360, 1150, 3, .25),
            "pond": (260, 680, 5, .32),
            "reeds": (475, 1960, 4, .55),
        }[variant]
        return _organic_loop(8., rng, low, texture, gusts, depth)

    if key == "player.dying":
        if variant == "drown":
            return _wet_foley(.95, ((0., 145, .08, .95, .8), (.09, 260, .09, -.38, .65),
                                    (.21, 440, .067, -.5, .44), (.36, 510, .052, -.3, .23)),
                              980, 1.7, rng, wash=.17)
        ground = _Biquad("lp", 290, .84)
        scrape = _Biquad("bp", 1130, .92)

        def fn(t, _):
            noise = rng.uniform(-1, 1)
            body = ground.step(noise) * (2.2 * _env(t, .006, .11) + _env(t - .075, .006, .07))
            shell = scrape.step(noise) * (_env(t, .003, .042) + .74 * _env(t - .13, .02, .09))
            return body + shell + .19 * math.sin(math.tau * 121 * t) * _env(t, .003, .053)
        return _render_buffer(.8, fn)

    if key == "predator.action":
        if variant in ("gulp", "water_dash"):
            gulp = variant == "gulp"
            bubbles = ((.012, 182, .061, .81, .84), (.082, 320, .032, -.5, .35)) if gulp else (
                (.012, 520, .028, -.48, .51), (.045, 415, .04, -.35, .34), (.091, 645, .032, -.4, .25))
            return _wet_foley(.26, bubbles, 740 if gulp else 1950, 1.25 if gulp else 2.8, rng)
        body_hz, grain_hz, decay, taps = {
            "tongue": (450, 2200, .027, (0., .026)),
            "reel": (320, 1510, .051, (0., .038, .083, .14)),
            "silk": (610, 2450, .044, (0., .029, .078)),
            "litter": (385, 2770, .025, (0., .031, .057, .106)),
            "heavy_land": (170, 970, .072, (0., .051, .103)),
        }[variant]
        body = _Biquad("lp", body_hz, .86)
        grain = _Biquad("bp", grain_hz, 1.05)

        def fn(t, _):
            noise = rng.uniform(-1, 1)
            weight = sum(_env(t - at, .004, decay) * .65 ** i for i, at in enumerate(taps))
            texture = sum(_env(t - at, .002, decay * .58) * .84 ** i for i, at in enumerate(taps))
            return 1.65 * body.step(noise) * weight + grain.step(noise) * texture
        return _render_buffer(.38 if len(taps) >= 3 else .21, fn)

    if key == "player.jump":
        elastic = variant.startswith("elastic")
        pitch = {"normal_low": 215, "normal_mid": 265, "normal_high": 320,
                 "elastic_low": 246, "elastic_high": 330}[variant]
        snap = _Biquad("bp", pitch * 5.7, 1.2)
        air = _Biquad("bp", 820, .64)
        leaf = _Biquad("bp", 3100, .8)
        phase = 0.

        def fn(t, _):
            nonlocal phase
            phase += math.tau * pitch * (1. + .63 * math.exp(-t / .011)) / SAMPLE_RATE
            noise = rng.uniform(-1, 1)
            flex = math.sin(phase) + .46 * math.sin(2.37 * phase) * math.exp(-t / .009)
            contact = 2.3 * snap.step(noise) * _env(t, .0014, .012)
            puff = 1.9 * air.step(noise) * _env(t - .004, .008, .024)
            flick = 1.2 * leaf.step(noise) * _env(t - .016, .003, .019)
            rebound = .29 * math.sin(1.24 * phase) * _env(t - .031, .005, .037) if elastic else 0.
            return contact + puff + flick + rebound + .45 * flex * _env(t, .002, .033 if elastic else .016)
        return _render_buffer(.21 if elastic else .145, fn)

    if key == "player.land":
        hard = variant.startswith("hard_")
        mat = variant.split("_", 1)[1]
        dur = 0.19 if hard else 0.12
        # Material acoustic profiles: (body_freq, tap_freq, noise_bp, noise_q, body_decay)
        prof = {
            "leaf": (135, 920, 2600, 1.1, 0.035),
            "wood": (210, 620, 1150, 2.6, 0.048),
            "soil": (105, 340, 780, 0.9, 0.042),
            "stone": (290, 1480, 3200, 3.2, 0.032),
        }[mat]
        bf, tf, nf, nq, dec = prof
        if hard:
            bf *= 0.84
            dec *= 1.35
        bp = _Biquad("bp", nf, nq)
        lp = _Biquad("lp", 1800 if mat in ("leaf", "stone") else 900, 0.9)
        contact = _Biquad('lp', 450 if mat in ('wood', 'stone') else 280, .7)
        ph = [0.0]

        def fn(t, _):
            f = bf * (1.0 + 0.55 * math.exp(-t / 0.012))
            ph[0] += 2 * math.pi * f / SAMPLE_RATE
            body = math.sin(ph[0]) * _env(t, 0.001, dec)
            tap = math.sin(2 * math.pi * tf * t) * _env(t, 0.001, 0.012 if hard else 0.008) * (0.55 if mat in ("stone", "wood") else 0.25)
            nz = bp.step(rng.uniform(-1, 1)) * _env(t, 0.002, 0.045 if mat == "leaf" else 0.024)
            rustle = lp.step(rng.uniform(-1, 1)) * _env(t - 0.012, 0.008, 0.045) * (0.45 if mat in ("leaf", "soil") and hard else 0.15)
            noise = rng.uniform(-1, 1)
            thud = contact.step(noise) * _env(t, .004, dec)
            toe = contact.step(noise) * _env(t - .023, .002, .012)
            woody = .26 * math.sin(math.tau * tf * 2.71 * t) * _env(t, .002, .013) if mat == "wood" else 0.
            return thud * 1.7 + toe * .36 + body * .19 + tap * .24 + nz * (1.28 if hard else .93) + rustle + woody
        return _render_buffer(dur, fn)

    if key == "combat.swing":
        dur = 0.135
        base_f = 1650 if variant == "v1" else 1920
        bp = _Biquad("bp", base_f, 2.2)
        hp = _Biquad("hp", 700, 0.8)
        edge = _Biquad("bp", base_f * 1.84, .9)

        def fn(t, _):
            u = t / dur
            env = math.sin(math.pi * min(1.0, u)) ** 1.6 * math.exp(-t * 9.0)
            noise = rng.uniform(-1, 1)
            shear = hp.step(bp.step(noise))
            flick = edge.step(noise) * _env(t - .028, .003, .023)
            return shear * env * 1.5 + flick * .63
        return _render_buffer(dur, fn)

    if key == "combat.impact":
        hard = variant.startswith("hard")
        v2 = variant.endswith("v2")
        dur = 0.23
        f0 = (310 if hard else 155) * (1.09 if v2 else 1.0)
        bp = _Biquad("bp", 2400 if hard else 1100, 2.0 if hard else 1.1)
        pressure = _Biquad("lp", 420 if hard else 245, .8)
        fragments = _Biquad("bp", 1700 if hard else 720, 1.2)
        ph = [0.0]

        def fn(t, _):
            f = f0 * (1.0 + 1.4 * math.exp(-t / 0.009))
            ph[0] += 2 * math.pi * f / SAMPLE_RATE
            punch = math.sin(ph[0]) * _env(t, 0.001, 0.036 if hard else 0.048)
            clack = (math.sin(2 * math.pi * 1380 * t) + 0.5 * math.sin(2 * math.pi * 2340 * t)) * _env(t, 0.0008, 0.015) * (0.65 if hard else 0.2)
            crack = bp.step(rng.uniform(-1, 1)) * _env(t, 0.001, 0.022) * (0.95 if hard else 0.65)
            noise = rng.uniform(-1, 1)
            thud = pressure.step(noise) * _env(t, .002, .028) * 2.1
            debris = fragments.step(noise) * (_env(t - .026, .003, .029) + .4 * _env(t - .063, .002, .025))
            return punch * .52 + clack * .62 + crack * 1.22 + thud + debris * .62
        return _render_buffer(dur, fn)

    if key == "player.hurt":
        dur = 0.31
        shift = 1.08 if variant == "v2" else 1.0
        bp = _Biquad("bp", 1750 * shift, 1.5)
        body = _Biquad("lp", 430, .9)
        ph = [0.0]

        def fn(t, _):
            f = (370 * shift) * math.exp(-t * 6.5) + 88 * shift
            ph[0] += 2 * math.pi * f / SAMPLE_RATE
            # Mild asymmetric distortion gives distinct pain sting vs ordinary landing.
            core = math.tanh(2.1 * math.sin(ph[0]) + 0.7 * math.sin(ph[0] * 1.414)) * _env(t, 0.002, 0.075)
            sting = bp.step(rng.uniform(-1, 1)) * _env(t, 0.001, 0.032) * 0.75
            recoil = math.sin(ph[0] * .5) * _env(t - .045, .008, .065) * .3
            thud = body.step(rng.uniform(-1, 1)) * _env(t, .003, .049)
            return .39 * core + 1.45 * sting + .59 * recoil + 1.6 * thud
        return _render_buffer(dur, fn)

    if key == "threat.warning":
        if variant == "fish":
            return _wet_foley(.38, ((.053, 220, .064, -.38, .48), (.105, 310, .045, -.43, .68),
                                    (.166, 450, .039, -.50, .84), (.211, 580, .033, -.38, .88)),
                              670, 2.6, rng, wash=.115)
        if variant == "water":
            return _wet_foley(.26, ((0., 570, .038, .73, .85), (.048, 395, .045, -.34, .52),
                                    (.111, 620, .026, -.38, .4)), 1730, 2.1, rng)
        crack = _Biquad("bp", 2350, 1.25)

        def fn(t, _):
            noise = crack.step(rng.uniform(-1, 1))
            rattle = 0.
            for at, pitch in ((0., 710), (.054, 825), (.111, 900), (.152, 1000)):
                dt = t - at
                if dt >= 0.:
                    phase = math.tau * pitch * dt
                    rattle += noise * 1.8 * _env(dt, .002, .015)
                    rattle += .26 * (math.sin(phase) + .48 * math.sin(2.59 * phase)) * _env(dt, .001, .019)
            return rattle
        return _render_buffer(.26, fn)

    if key == "object.shell_break":
        dur = 0.28
        bp1 = _Biquad("bp", 2900 if variant == "v1" else 3300, 2.2)
        bp2 = _Biquad("bp", 1350, 1.5)
        shards = sorted([0.0, 0.022 + rng.uniform(0, 0.015), 0.055 + rng.uniform(0, 0.025), 0.095 + rng.uniform(0, 0.03)])
        shard_freqs = [rng.uniform(1600, 3400) for _ in shards]

        def fn(t, _):
            val = bp2.step(rng.uniform(-1, 1)) * _env(t, 0.001, 0.028) * 0.9
            for st, sf in zip(shards, shard_freqs):
                dt = t - st
                if dt >= 0.0:
                    val += (bp1.step(rng.uniform(-1, 1)) * 0.65 + math.sin(2 * math.pi * sf * dt) * 0.35) * _env(dt, 0.0007, 0.020)
            return val + .19 * math.sin(math.tau * 483 * t) * _env(t, .002, .037)
        return _render_buffer(dur, fn)

    if key == "resource.collect":
        notes = (523.25, 783.99) if variant == "v1" else (587.33, 880.)
        return _wood_notes(.26, notes, .052, .055, rng)

    if key == "resource.consume":
        dur = 0.19
        bp = _Biquad("bp", 2100 if variant == "v1" else 2450, 1.7)
        lp = _Biquad("lp", 950, 1.0)
        bites = (0.0, 0.072) if variant == "v1" else (0.0, 0.064)

        def fn(t, _):
            v = 0.0
            for st in bites:
                dt = t - st
                if dt >= 0.0:
                    crunch = bp.step(rng.uniform(-1, 1)) * _env(dt, 0.003, 0.026)
                    chew = lp.step(rng.uniform(-1, 1)) * _env(dt, 0.005, 0.032) * 0.6
                    v += crunch + chew
            return v
        return _render_buffer(dur, fn)

    if key == "progress.confirm":
        notes = (392., 493.88, 587.33, 783.99)
        duration, count, decay = {
            "beacon": (.42, 2, .079),
            "checkpoint": (.56, 3, .091),
            "clear": (.85, 4, .123),
        }[variant]
        return _wood_notes(duration, notes[:count], .093, decay, rng)

    if key == "run.failed":
        return _wood_notes(.58, (329.63, 261.63, 196.), .119, .09, rng)

    if key == "fungus.puff":
        dur = 0.43
        shift = 1.08 if variant == "v2" else 1.0
        bp = _Biquad("bp", 1350 * shift, 0.9)
        hp = _Biquad("hp", 550, 0.7)
        ph = [0.0]

        def fn(t, _):
            # Initial elastic sac pop + airy spore burst.
            f = (195 * shift) * (1.0 + 1.1 * math.exp(-t / 0.015))
            ph[0] += 2 * math.pi * f / SAMPLE_RATE
            pop = (math.sin(ph[0]) + .39 * math.sin(2.63 * ph[0]) * math.exp(-t / .011))
            pop *= _env(t, .002, .024) * .51
            puff = hp.step(bp.step(rng.uniform(-1, 1))) * _env(t - 0.010, 0.014, 0.095) * 1.1
            dust = bp.step(rng.uniform(-1, 1)) * _env(t - .07, .02, .105) * .35
            return pop + 1.5 * puff + dust
        return _render_buffer(dur, fn)

    if key == "fungus.splash_launch":
        shift = 1.12 if variant == "v2" else 1.
        return _wet_foley(.38, ((.004, 360 * shift, .047, -.57, .75), (.035, 590 * shift, .044, -.42, .46),
                                (.093, 820 * shift, .027, -.3, .37), (.141, 690 * shift, .034, .54, .21)),
                          2330 * shift, 2.5, rng, wash=.064)

    if key == "fish.surface":
        if variant == "exit":
            return _wet_foley(.32, ((0., 300, .043, -.53, .72), (.034, 620, .036, -.37, .58),
                                    (.087, 855, .032, -.31, .27)), 2410, 2.9, rng, wash=.065)
        return _wet_foley(.38, ((0., 205, .069, 1.2, .82), (.065, 460, .038, -.4, .49),
                                (.117, 345, .045, .61, .38), (.164, 670, .028, -.41, .32)),
                          1410, 2.75, rng, wash=.081)

    if key == "locomotion.step":
        run = variant.startswith("run_")
        mat = variant.split('_')[1]
        dur = .13 if run else .11
        body_hz, friction_hz, q = {
            'leaf': (240, 1550, .7),
            'wood': (370, 850, .85),
            'soil': (160, 480, .65),
            'stone': (480, 2200, 1.1),
        }[mat]
        body_filter = _Biquad('lp', body_hz*rng.uniform(.9, 1.1), .7)
        friction_filter = _Biquad('bp', friction_hz*rng.uniform(.85, 1.15), q)
        rumble_filter = _Biquad('hp', 65., .7)
        toe = rng.uniform(.012, .024)
        grains = [(rng.uniform(.008, .065), rng.uniform(.05, .13))
                  for _ in range(5 if mat in ('leaf', 'soil') else 3)]
        def fn(t, _):
            pressure = _env(t, .004, .014 if run else .010)
            pressure += .42*_env(t-toe, .005, .016)
            texture = sum(gain*_env(t-at, .003, .009) for at, gain in grains)
            body = body_filter.step(rng.uniform(-1, 1))*pressure
            friction = friction_filter.step(rng.uniform(-1, 1))*(pressure*.35+texture)
            return rumble_filter.step(body*1.8+friction)
        return _render_buffer(dur, fn)

    if key == "jump.gauge":
        if variant == "loop":
            return _organic_loop(1.2, rng, 180, 840, 2, .19, gauge=True)
        if variant == "enter":
            return _wood_notes(.095, (363.,), 0., .025, rng)
        return _wood_notes(.11, (456., 682.), .026, .027, rng)

    if key == "growth.level_up":
        return _wood_notes(.62, (440., 554.37, 659.25, 880.), .072, .087, rng)

    if key == "fungus.glow_activate":
        base = 392. if variant == "v1" else 440.
        return _wood_notes(.48, (base, base * 1.5, base * 2), .06, .084, rng)

    if key == "fungus.prepare":
        dur = 0.17
        bp = _Biquad("bp", 1600 if variant == "a18_enter" else 900, 1.8)
        ph = [0.0]

        def fn(t, _):
            u = t / dur
            if variant == "cancel":
                f = 240 - 95 * u
            elif variant == "a18_enter":
                f = 290 + 180 * u
            else:
                f = 180 + 130 * u
            ph[0] += 2 * math.pi * f / SAMPLE_RATE
            flex = .38 * math.sin(ph[0]) + .14 * math.sin(2.67 * ph[0]) * math.exp(-t / .022)
            texture = bp.step(rng.uniform(-1, 1)) * (1.1 + .4 * math.cos(math.tau * 23 * t))
            return (flex + texture) * _env(t, .009, .047)
        return _render_buffer(dur, fn)

    if key == "peridiole.contact":
        dur = 0.18 if variant == "cord_unfurl" else 0.14
        bp = _Biquad("bp", 2400 if variant == "cord_unfurl" else 1700 if variant == "tethered" else 1200, 2.0)
        ph = [0.0]

        def fn(t, _):
            u = t / dur
            if variant == "cord_unfurl":
                f = 420 + 680 * u
                ph[0] += 2 * math.pi * f / SAMPLE_RATE
                return (math.sin(ph[0]) * 0.45 + bp.step(rng.uniform(-1, 1)) * 0.9) * _env(t, 0.004, 0.055)
            if variant == "tethered":
                f = 620 * math.exp(-t * 6) + 280
                ph[0] += 2 * math.pi * f / SAMPLE_RATE
                cord = .43 * math.sin(ph[0]) + .31 * math.sin(2.31 * ph[0]) * math.exp(-t / .018)
                return (cord + bp.step(rng.uniform(-1, 1)) * .94) * _env(t, .002, .03)
            f = 340 * (1 + 0.4 * math.exp(-t / 0.01))
            ph[0] += 2 * math.pi * f / SAMPLE_RATE
            body = .43 * math.sin(ph[0]) + .13 * math.sin(2.63 * ph[0]) * math.exp(-t / .013)
            return (body + 1.1 * bp.step(rng.uniform(-1, 1))) * _env(t, .002, .028)
        return _render_buffer(dur, fn)

    if key == "vegetation.rustle":
        fungi = variant.startswith("fungi")
        dur = 0.17 if fungi else 0.22
        bp = _Biquad("bp", (1450 if variant.endswith("v1") else 1750) if fungi else (2350 if variant.endswith("v1") else 2850), 1.3)
        lp = _Biquad("lp", 900 if fungi else 1600, 0.9)
        grains = [(rng.uniform(.015, dur * .62), rng.uniform(.18, .48)) for _ in range(6)]
        ph = [0.0]

        def fn(t, _):
            u = t / dur
            env = math.sin(math.pi * min(1.0, u)) ** 1.3 * math.exp(-t * 6.0)
            nz = bp.step(rng.uniform(-1, 1)) * 0.9 + lp.step(rng.uniform(-1, 1)) * 0.4
            if fungi:
                ph[0] += 2 * math.pi * (160 + 40 * math.sin(2 * math.pi * 16 * t)) / SAMPLE_RATE
                nz += math.sin(ph[0]) * 0.45
            chatter = sum(gain * _env(t - at, .002, .012) for at, gain in grains)
            return nz * (env + chatter)
        return _render_buffer(dur, fn)

    if key == "water.small_contact":
        foot = variant.startswith("foot")
        pitch = (650 if foot else 480) * (1.13 if variant.endswith("v2") else 1.)
        decay = .021 if foot else .031
        return _wet_foley(.11 if foot else .15, ((.003, pitch, decay, -.54, .81),
                                                 (.025, pitch * 1.52, decay * .55, .45, .31)),
                          2110 if foot else 1700, 1.7, rng, wash=.017)

    if key == "water.merge":
        pitch = 325. if variant == "v1" else 390.
        return _wet_foley(.12, ((.003, pitch, .026, .86, .88), (.023, pitch * 1.32, .02, -.35, .35)),
                          1190, 1.22, rng, wash=.023)

    if key == "web.work":
        dur = 0.24 if variant == "tension" else 0.18
        bp = _Biquad("bp", 3100 if variant == "damage" else 2200, 3.2)
        ph = [0.0]

        def fn(t, _):
            u = t / dur
            if variant == "tension":
                f = 740 + 40 * math.sin(2 * math.pi * 24 * t)
                ph[0] += 2 * math.pi * f / SAMPLE_RATE
                silk = .48 * math.sin(ph[0]) + .29 * math.sin(ph[0] * 2.17) * math.exp(-t / .031)
                creak = bp.step(rng.uniform(-1, 1)) * (.68 + .32 * math.cos(math.tau * 24 * t))
                return (silk + creak) * _env(t, .003, .057)
            if variant == "damage":
                f = 980 * math.exp(-t * 14) + 220
                ph[0] += 2 * math.pi * f / SAMPLE_RATE
                return (math.sin(ph[0]) * 0.55 + bp.step(rng.uniform(-1, 1)) * 0.9) * _env(t, 0.001, 0.035)
            f = 480 + 380 * u
            ph[0] += 2 * math.pi * f / SAMPLE_RATE
            twine = .39 * math.sin(ph[0]) + .18 * math.sin(2.43 * ph[0]) * math.exp(-t / .023)
            return (twine + bp.step(rng.uniform(-1, 1)) * .88) * _env(t, .006, .053)
        return _render_buffer(dur, fn)

    if key == "ui.feedback":
        duration, notes, gap, decay = {
            "move": (.055, (527.,), 0., .017),
            "confirm": (.16, (493.88, 739.99), .039, .031),
            "cancel": (.14, (415.30, 293.66), .037, .028),
            "pause": (.18, (440., 329.63), .048, .037),
            "resume": (.18, (329.63, 440.), .048, .037),
        }[variant]
        return _wood_notes(duration, notes, gap, decay, rng)

    raise ValueError(f"Unsupported cue: {key}:{variant}")


def _synth_ambience(zone: str, duration: float = 8.0) -> list[float]:
    """Generate seamless loopable low-level zone ambient bed via overlap-add crossfade."""
    seed = int(hashlib.sha256(f"amb:{zone}".encode()).hexdigest()[:8], 16)
    rng = random.Random(seed)
    n = int(round(duration * SAMPLE_RATE))
    xfade = int(round(0.6 * SAMPLE_RATE))
    total = n + xfade
    lp = _Biquad("lp", 420 if zone == "shore" else 560 if zone == "pond" else 980, 0.7)
    bp = _Biquad("bp", 1200 if zone == "shore" else 820 if zone == "pond" else 2200, 1.4)
    raw = []
    wind = 0.0
    for i in range(total):
        t = i / SAMPLE_RATE
        wind = 0.992 * wind + 0.008 * rng.uniform(-1, 1)
        swell = 0.72 + 0.28 * math.sin(2 * math.pi * (t / duration) * 2.0)
        base = lp.step(rng.uniform(-1, 1)) * 0.28 + wind * 1.6
        if zone == "shore":
            chirp = (max(0.0, math.sin(2 * math.pi * 1.5 * t)) ** 18) * math.sin(2 * math.pi * 2950 * t) * 0.045
            val = base * swell + bp.step(rng.uniform(-1, 1)) * 0.05 + chirp
        elif zone == "pond":
            lap = (0.55 + 0.45 * math.sin(2 * math.pi * 0.75 * t)) * bp.step(rng.uniform(-1, 1)) * 0.16
            val = base * swell * 0.85 + lap
        else:  # reeds
            rustle = (0.5 + 0.5 * math.sin(2 * math.pi * 0.5 * t + 0.8)) * bp.step(rng.uniform(-1, 1)) * 0.24
            val = base * swell + rustle
        raw.append(val)
    # Overlap-add tail onto head with equal-power cosine blend for seamless loop boundary.
    buf = raw[:n]
    for i in range(xfade):
        u = i / xfade
        fade_in = math.sin(0.5 * math.pi * u)
        fade_out = math.cos(0.5 * math.pi * u)
        buf[i] = buf[i] * fade_in + raw[n + i] * fade_out
    peak = max((abs(v) for v in buf), default=0.0)
    if peak > 1e-6:
        scale = 0.32 / peak
        buf = [max(-1.0, min(1.0, v * scale)) for v in buf]
    return buf


def _write_wav(path: Path, samples: list[float]) -> int:
    pcm = array("h", (max(-32767, min(32767, int(round(v * 32767)))) for v in samples))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
    return int(round(1000 * len(samples) / SAMPLE_RATE))


def _trim_and_normalize_wav(src: Path, dst: Path, max_seconds: float = 1.2) -> int:
    """Trim leading/trailing silence from API-extracted WAV and normalize to 44.1kHz mono."""
    with wave.open(str(src), "rb") as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2 or wf.getframerate() != SAMPLE_RATE:
            raise ValueError("Expected 44.1kHz 16-bit mono WAV from ffmpeg")
        raw = array("h")
        raw.frombytes(wf.readframes(wf.getnframes()))
    if not raw:
        raise ValueError("Empty audio track")
    peak = max(abs(x) for x in raw)
    if peak < 10:
        raise ValueError("Audio track is silent")
    thresh = max(120, int(peak * 0.03))
    start = next((i for i, x in enumerate(raw) if abs(x) >= thresh), 0)
    end = len(raw) - 1 - next((i for i, x in enumerate(reversed(raw)) if abs(x) >= thresh), 0)
    pad = int(0.015 * SAMPLE_RATE)
    start = max(0, start - pad)
    end = min(len(raw), min(end + pad, start + int(max_seconds * SAMPLE_RATE)))
    clipped = [x / peak * 0.88 for x in raw[start:end]]
    edge = min(int(0.004 * SAMPLE_RATE), len(clipped) // 4)
    for i in range(edge):
        g = i / max(edge, 1)
        clipped[i] *= g
        clipped[-1 - i] *= g
    return _write_wav(dst, clipped)


def _extract_audio(media_path: Path, wav_out: Path) -> int:
    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory() as tmp:
        raw_wav = Path(tmp) / "raw.wav"
        res = subprocess.run(
            [ffmpeg, "-y", "-i", str(media_path), "-vn", "-acodec", "pcm_s16le",
             "-ar", str(SAMPLE_RATE), "-ac", "1", str(raw_wav)],
            capture_output=True, text=True, check=False,
        )
        if res.returncode != 0 or not raw_wav.is_file():
            raise RuntimeError(f"ffmpeg extract failed: {res.stderr[-300:]}")
        return _trim_and_normalize_wav(raw_wav, wav_out)


def _generate_via_veo(spec: dict, out_path: Path, model: str) -> int:
    from google import genai
    from google.genai import types
    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    location = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
    if not project:
        raise RuntimeError("Vertex AI Veo requires GOOGLE_CLOUD_PROJECT and ADC/OAuth credentials")
    client = genai.Client(vertexai=True, project=project, location=location)
    op = client.models.generate_videos(
        model=model,
        source=types.GenerateVideosSource(prompt=spec["prompt"]),
        config=types.GenerateVideosConfig(
            number_of_videos=1, duration_seconds=4, aspect_ratio="16:9",
            generate_audio=True, negative_prompt="music, voice, speech, talking, singing",
        ),
    )
    while not op.done:
        time.sleep(10)
        op = client.operations.get(op)
    video = op.response.generated_videos[0].video
    with tempfile.TemporaryDirectory() as tmp:
        mp4 = Path(tmp) / "clip.mp4"
        if getattr(video, "video_bytes", None):
            mp4.write_bytes(video.video_bytes)
        else:
            client.files.download(file=video)
            video.save(str(mp4))
        return _extract_audio(mp4, out_path)


def _generate_via_omni(spec: dict, out_path: Path, model: str) -> int:
    from google import genai
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("Gemini Omni requires GEMINI_API_KEY")
    client = genai.Client(vertexai=False, api_key=api_key)
    inter = client.interactions.create(
        api_version="v1beta", model=model, input=spec["prompt"],
        response_modalities=["audio"], background=True,
    )
    while inter.status in ("in_progress", "pending", "queued"):
        time.sleep(4)
        inter = client.interactions.get(inter.id, api_version="v1beta")
    if inter.status != "completed":
        raise RuntimeError(f"Gemini Omni failed: {inter.status} {getattr(inter, 'errors', None)}")
    outputs = getattr(inter, "outputs", None) or []
    media = next((o for o in outputs if getattr(o, "data", None) or getattr(o, "uri", None)), None)
    if media is None:
        raise RuntimeError("Gemini Omni returned no media payload")
    with tempfile.TemporaryDirectory() as tmp:
        raw_path = Path(tmp) / "media.bin"
        data = getattr(media, "data", None)
        if data:
            raw_path.write_bytes(base64.b64decode(data) if isinstance(data, str) else bytes(data))
        else:
            raw_path.write_bytes(client.files.download(file=media.uri))
        return _extract_audio(raw_path, out_path)


def build(out_dir: Path, backend: str = "offline", model: str | None = None, only_cue: str | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "sfx_manifest.json"
    existing = {}
    if manifest_path.is_file():
        old = json.loads(manifest_path.read_text(encoding="utf-8"))
        for key, items in old.get("cues", {}).items():
            for row in items:
                existing[(key, row["variant"])] = row

    cues: dict[str, list[dict]] = {}
    for spec in SPECS:
        key, variant, filename = spec["key"], spec["variant"], spec["file"]
        wav_path = out_dir / filename
        if only_cue and key != only_cue and (key, variant) in existing and wav_path.is_file():
            cues.setdefault(key, []).append(existing[(key, variant)])
            continue
        if backend == "offline":
            duration_ms = _write_wav(wav_path, _synth_cue(key, variant))
            source = "offline_procedural_foley_r2"
            lic = "project-generated-cc0"
        elif backend == "veo":
            used = model or "veo-3.1-fast-generate-001"
            duration_ms = _generate_via_veo(spec, wav_path, used)
            source = f"vertex_ai:{used}"
            lic = "google-cloud-veo-generated"
        elif backend == "omni":
            used = model or "gemini-omni-1.2-flash"
            duration_ms = _generate_via_omni(spec, wav_path, used)
            source = f"gemini_api:{used}"
            lic = "google-gemini-omni-generated"
        else:
            raise ValueError(f"Unknown backend: {backend}")

        digest = hashlib.sha256(wav_path.read_bytes()).hexdigest()
        is_loop = bool(spec.get("loop"))
        with wave.open(str(wav_path), "rb") as wf:
            frames = wf.getnframes()
        cues.setdefault(key, []).append({
            "logical_key": key,
            "variant": variant,
            "tier": spec.get("tier", "P1"),
            "path": filename,
            "source": source,
            "license": lic,
            "format": {"sample_rate": SAMPLE_RATE, "channels": CHANNELS, "sample_width": SAMPLE_WIDTH, "codec": "pcm_s16le"},
            "loop_start": 0 if is_loop else None,
            "loop_end": frames if is_loop else None,
            "base_gain": spec["gain"],
            "duration_ms": duration_ms,
            "sha256": digest,
        })

    # Separate AMB range (shore / pond / reeds).
    existing_amb = {}
    if manifest_path.is_file():
        old = json.loads(manifest_path.read_text(encoding="utf-8"))
        existing_amb = old.get("ambience", {})
    ambience: dict[str, dict] = {}
    for spec in AMB_SPECS:
        zone, filename = spec["zone"], spec["file"]
        wav_path = out_dir / filename
        if zone in existing_amb and wav_path.is_file():
            ambience[zone] = existing_amb[zone]
            continue
        if not wav_path.is_file():
            _write_wav(wav_path, _synth_ambience(zone, spec["duration"]))
        source = "offline_procedural_placeholder_v1"
        lic = "project-generated-cc0"

        with wave.open(str(wav_path), "rb") as wf:
            frames = wf.getnframes()
            duration_ms = round(1000 * frames / wf.getframerate())
        ambience[zone] = {
            "zone": zone,
            "path": filename,
            "source": source,
            "license": lic,
            "format": {"sample_rate": SAMPLE_RATE, "channels": CHANNELS, "sample_width": SAMPLE_WIDTH, "codec": "pcm_s16le"},
            "loop_start": 0,
            "loop_end": frames,
            "base_gain": spec["gain"],
            "duration_ms": duration_ms,
            "sha256": hashlib.sha256(wav_path.read_bytes()).hexdigest(),
        }

    manifest = {
        "schema": SCHEMA,
        "priority_tier": "P1+P2",
        "group_count": len(cues),
        "file_count": sum(len(v) for v in cues.values()),
        "ambience_count": len(ambience),
        "cues": cues,
        "ambience": ambience,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("offline", "veo", "omni"), default="offline")
    parser.add_argument("--model", help="Override Veo/Omni model ID")
    parser.add_argument("--cue", help="Regenerate only one logical key (e.g. player.jump)")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    manifest = build(args.out, backend=args.backend, model=args.model, only_cue=args.cue)
    print(f"Generated {manifest['file_count']} SFX WAVs ({manifest['group_count']} groups) + {manifest['ambience_count']} AMB WAVs in {args.out}")


if __name__ == "__main__":
    main()
