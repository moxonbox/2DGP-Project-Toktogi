# Audio update — 2026-12-02

Combat impacts, player hurt, puffball release, and splash-cup launch now have layered transients and longer material tails. The existing offline generator produces every asset without new dependencies or external recordings.

New cues cover collapse/drowning, tongue strike/reel/swallow, silk motion, water dashes, litter movement, and frog landings. Committed `player.dying` events play once. Nearby predator action changes produce their own deduplicated cues.

The habitat profile gains a separate quiet ambient loop on channel 15, with shore, pond/lotus, and reed textures. Pause, mute, reset, and close control this channel. The loop lowers during dying. The storyboard profile keeps its original `StoryAudio` behavior, zone mappings, three WAV files, hashes, and gains. Channels 0 and 1 remain reserved.

Validation: `verify_audio_expansion.py` checks all 106 cue WAVs, loop seams, preserved story ambience, channel isolation, death deduplication, and lifecycle cleanup. Existing headless cue contracts and 180-tick audio on/off/muted determinism checks pass. Physical listening was not performed.

All generated WAV files are active manifest assets.

## Natural contact update

Walking and running now use filtered pressure contacts, irregular toe contacts, and short material friction grains. Leaf, wood, soil, and stone each have three deterministic takes per pace, for 24 step assets. Audio selection avoids consecutive repeats. Step gains are 25% lower. Landing cues emphasize filtered thuds and texture, with reduced pitched resonance. These are project-generated procedural Foley sounds.

`verify_natural_steps.py` checks distinct takes, material texture, PCM peaks, DC offset, anti-click boundaries, selection determinism, and repeat avoidance. The previous eight steps, eight landings, manifest, and generator are preserved in `artifact/audio_natural_before_r1.7z`; every archived file was extracted and SHA-256 verified before replacement.
