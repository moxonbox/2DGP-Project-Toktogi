"""P1+P2 SFX bank, channel mixer and post-commit event adapter.

Never imports sdl2/pico2d/pygame directly; reuses backend.pico when live.
Completely independent of PresentationFX and gameplay/E01 PRNG streams.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from random import Random
import json

from physics import STEP

SCHEMA = "toktogi_sfx_manifest/1"
# Channels 0..1 stay reserved for StoryAudio (AMB).
# Channels 2..12: world SFX; channel 13: jump.gauge loop; channel 14: UI feedback (independent of world pause).
SFX_CHANNELS = tuple(range(2, 13))
GAUGE_LOOP_CHANNEL = 13
UI_CHANNEL = 14
HABITAT_CHANNEL = 15
MASTER_GAIN_CAP = 0.85

PRIORITY = {
    "threat.warning": 3,
    "player.hurt": 3,
    "player.dying": 4,
    "predator.action": 2,
    "combat.impact": 3,
    "run.failed": 3,
    "progress.confirm": 3,
    "object.shell_break": 2,
    "fungus.puff": 2,
    "fungus.splash_launch": 2,
    "fish.surface": 2,
    "combat.swing": 2,
    "resource.collect": 2,
    "resource.consume": 2,
    "growth.level_up": 2,
    "fungus.glow_activate": 2,
    "web.work": 2,
    "peridiole.contact": 2,
    "player.jump": 1,
    "player.land": 1,
    "jump.gauge": 1,
    "fungus.prepare": 1,
    "vegetation.rustle": 1,
    "locomotion.step": 1,
    "water.small_contact": 1,
    "water.merge": 1,
    "ui.feedback": 2,
}

SURFACE_MATERIAL = {
    "A01": "leaf",
    "A08": "leaf",
    "A13": "leaf",
    "A14": "leaf",
    "A15": "leaf",
    "A04": "wood",
    "A05": "stone",
    "A03": "soil",
    "A06": "soil",
    "A07": "soil",
}

PROGRESS_RANK = {"beacon": 1, "checkpoint": 2, "clear": 3}
PERIDIOLE_RANK = {"cord_unfurl": 1, "tethered": 2, "landed": 3}

# C6 / AudioMix.md ducking profiles: (target_gain, attack_s, hold_s, release_s).
DUCK_PROFILES = {
    "player.hurt": (0.45, 0.06, 0.25, 0.45),
    "combat.impact": (0.65, 0.05, 0.15, 0.30),
    "progress.confirm": (0.40, 0.08, 0.35, 0.60),
    "fungus.glow_activate": (0.50, 0.08, 0.40, 0.55),
    "player.dying": (0.35, 0.08, 0.60, 0.50),
}
DUCK_THREAT_FISH = (0.55, 0.10, 0.30, 0.50)

DIST_NEAR_PX = 160.0
DIST_FAR_PX = 520.0
DIST_FLOOR = 0.35
JITTER_CUES = frozenset(("locomotion.step", "water.small_contact", "combat.swing"))
GAIN_JITTER = 0.06


def _distance_scale(actor_x, player_x) -> float:
    if actor_x is None or player_x is None:
        return 1.0
    dist = abs(float(actor_x) - float(player_x))
    if dist <= DIST_NEAR_PX:
        return 1.0
    if dist >= DIST_FAR_PX:
        return DIST_FLOOR
    t = (dist - DIST_NEAR_PX) / (DIST_FAR_PX - DIST_NEAR_PX)
    return 1.0 - (1.0 - DIST_FLOOR) * (t * t * (3.0 - 2.0 * t))


def _point_scale(point, player_x) -> float:
    return _distance_scale(point[0] if point is not None else None, player_x)


def _fungi_x(game, code) -> float | None:
    for att in getattr(getattr(game, "world", None), "fungi_attachments", ()):
        if getattr(att, "code", None) == code:
            pt = getattr(att, "point", None)
            return float(pt[0]) if pt is not None else None
    return None


def _platform_x(game, key) -> float | None:
    water = getattr(game, "water", None)
    if water is not None:
        src = getattr(water, "sources", {}).get(key)
        if src is not None and hasattr(src, "left") and hasattr(src, "right"):
            return 0.5 * (float(src.left) + float(src.right))
    pids = getattr(getattr(game, "world", None), "platform_ids", {})
    for p in getattr(getattr(game, "course", None), "platforms", ()):
        if pids.get(id(p)) == key:
            return 0.5 * (float(p.x0) + float(p.x1))
    return None


def _npc_alive(actor):
    return (getattr(actor, "hp", 1) > 0 and not getattr(actor, "dying", False)
            and not getattr(actor, "dead", False))


def _confined(root: Path, relative: str) -> Path:
    base = root.resolve()
    target = (base / relative).resolve()
    if base not in target.parents:
        raise ValueError(f"SFX asset path escapes root: {relative}")
    return target


def _landing_material(game, platform_id) -> str:
    art = getattr(game.world, "surface_art", {}).get(platform_id, {})
    code = art.get("asset")
    if code in SURFACE_MATERIAL:
        return SURFACE_MATERIAL[code]
    water = getattr(game, "water", None)
    if water is not None:
        source = water.sources.get(platform_id)
        if source is not None and source.material in ("leaf", "wood", "stone", "soil"):
            return source.material
    return "soil"


class SfxBank:
    """Validates manifest/hashes and preloads decoded WAV chunks once at startup."""

    def __init__(self, sfx_dir: Path, mixer=None):
        self.sfx_dir = Path(sfx_dir)
        self.mixer = mixer
        self.entries: dict[tuple[str, str], dict] = {}
        self.by_key: dict[str, list[str]] = {}
        self.chunks: dict[tuple[str, str], object] = {}
        self.ready = False
        self.error = ""
        self._load()

    def _load(self) -> None:
        manifest_path = self.sfx_dir / "sfx_manifest.json"
        if not manifest_path.is_file():
            self.error = "sfx_manifest.json missing"
            return
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if data.get("schema") != SCHEMA:
                raise ValueError("Unsupported SFX manifest schema")
            for key, rows in data.get("cues", {}).items():
                variants = []
                for row in rows:
                    variant = row["variant"]
                    wav_path = _confined(self.sfx_dir, row["path"])
                    if not wav_path.is_file():
                        raise FileNotFoundError(row["path"])
                    if sha256(wav_path.read_bytes()).hexdigest() != row["sha256"]:
                        raise ValueError(f"SFX digest mismatch: {key}:{variant}")
                    gain = float(row["base_gain"])
                    if not 0.0 <= gain <= 1.0:
                        raise ValueError(f"SFX base_gain out of range: {key}:{variant}")
                    self.entries[(key, variant)] = {
                        "path": wav_path,
                        "base_gain": gain,
                        "duration_ms": int(row.get("duration_ms", 0)),
                        "loop": row.get("loop_start") is not None,
                    }
                    variants.append(variant)
                if variants:
                    self.by_key[key] = variants
        except Exception as exc:
            self.entries.clear()
            self.by_key.clear()
            self.error = str(exc)
            return

        if self.mixer is None or not getattr(self.mixer, "audio_on", False):
            self.error = "audio device unavailable"
            return
        try:
            current = self.mixer.Mix_AllocateChannels(-1)
            needed = max(max(SFX_CHANNELS), GAUGE_LOOP_CHANNEL, UI_CHANNEL, HABITAT_CHANNEL) + 1
            if current < needed and self.mixer.Mix_AllocateChannels(needed) < needed:
                raise RuntimeError(f"Cannot allocate {needed} SFX mixer channels")
            for ident, meta in self.entries.items():
                chunk = self.mixer.Mix_LoadWAV(str(meta["path"]).encode("utf-8"))
                if not chunk:
                    raise RuntimeError(f"Mix_LoadWAV failed: {meta['path'].name}")
                self.chunks[ident] = chunk
            self.ready = True
        except Exception as exc:
            self.close()
            self.error = str(exc)

    def variants(self, key: str, prefix: str | None = None) -> list[str]:
        items = self.by_key.get(key, [])
        if prefix is None:
            return items
        return [v for v in items if v.startswith(prefix)]

    def close(self) -> None:
        if self.mixer is not None:
            for chunk in self.chunks.values():
                if chunk:
                    self.mixer.Mix_FreeChunk(chunk)
        self.chunks.clear()
        self.ready = False


class SfxAudio:
    """Post-commit P1+P2 SFX adapter with dedupe, priority channels and separate UI policy."""

    def __init__(self, backend, sfx_dir: Path, *, seed: int = 20261201, trace: bool = False,
                 habitat_ambience: bool = False):
        self.mixer = getattr(backend, "pico", None) if backend is not None else None
        self.bank = SfxBank(sfx_dir, self.mixer)
        self.ready = self.bank.ready
        self._muted = False
        self.master_gain = MASTER_GAIN_CAP
        self._rng = Random(seed)
        self._play_serial = 0
        self._paused = False
        self._gauge_loop_active = False
        self._channels: dict[int, tuple[int, int, str]] = {}
        self._warning_channels: dict[str, int] = {}
        self._epoch: int | None = None
        self._seen: set[tuple] = set()
        self._seen_fungal: set[tuple] = set()
        self._seen_fish: set[tuple] = set()
        self._seen_foot_water: set[tuple] = set()
        self._seen_water_events: set[tuple] = set()
        self._last_checkpoint: str | None = None
        self._last_growth_level: int = 0
        self._active_windups: dict[str, tuple] = {}
        self._fish_warn_token: tuple | None = None
        # P2 observer state (audio-only, zero gameplay/PRNG effect).
        self._step_phase: int | None = None
        self._step_seq: int = 0
        self._last_step_take: dict[str, str] = {}
        self._last_variant: dict[str, str] = {}
        self._last_player_step: float = -1e9
        self._last_npc_step: dict[str, float] = {}
        self._gauge_active: bool = False
        self._gauge_seq: int = 0
        self._glow_seq: int = 0
        self._ui_seq: int = 0
        self._last_fungal_pending: tuple | None = None
        self._peridiole_phase: dict[str, str] = {}
        self._fungi_rustle: dict[str, float] = {}
        self._leaf_rustle: dict[object, float] = {}
        self._a01_bent: dict[object, bool] = {}
        self._a01_rustle_at: dict[object, float] = {}
        self._last_drop_contact_at: float = -1e9
        self._last_foot_contact_at: float = -1e9
        self._last_water_merge_at: float = -1e9
        self._web_state: str | None = None
        self._web_vibrated: bool = False
        self._web_tension_at: float = -1e9
        self._habitat_ambience = bool(habitat_ambience)
        self._habitat_zone = None
        self._duck_requests: dict[tuple[int, str, int, str], tuple[float, float, float, float]] = {}
        self._duck_gain: float = 1.0
        self._duck_target: float = 1.0
        self._duck_rate: float = 0.0
        self._duck_release_s: float = 0.45
        self._duck_clock: float = 0.0
        self._last_game_time: float | None = None
        self._combat_tokens = {}
        self._npc_landing = {}
        self.trace_enabled = bool(trace)
        self.history: list[dict] = []

    @property
    def muted(self) -> bool:
        return self._muted

    @muted.setter
    def muted(self, value: bool) -> None:
        value = bool(value)
        if value == self._muted:
            return
        self._muted = value
        if value:
            gauge_requested = self._gauge_loop_active
            self._halt_all()
            self._gauge_loop_active = gauge_requested
            if self.ready:
                self._halt_channel(UI_CHANNEL)
        elif self._gauge_loop_active:
            self._start_gauge_loop()

    @property
    def habitat_ambience(self) -> bool:
        return self._habitat_ambience

    @habitat_ambience.setter
    def habitat_ambience(self, enabled: bool) -> None:
        self._habitat_ambience = bool(enabled)
        if not enabled and self._habitat_zone is not None:
            self._halt_channel(HABITAT_CHANNEL)
            self._habitat_zone = None

    def _clear_duck(self, game=None) -> None:
        self._duck_requests.clear()
        self._duck_gain = 1.0
        self._duck_target = 1.0
        self._duck_rate = 0.0
        self._duck_release_s = 0.45
        self._duck_clock = 0.0
        self._last_game_time = float(game.time) if (game is not None and hasattr(game, "time")) else None

    def _request_duck(self, epoch: int, actor: str, action: int, cue: str, variant: str) -> None:
        profile = DUCK_THREAT_FISH if (cue == "threat.warning" and variant == "fish") else DUCK_PROFILES.get(cue)
        if profile is None:
            return
        target_gain, attack_s, hold_s, release_s = profile
        self._duck_requests[(epoch, actor, action, cue)] = (
            target_gain, attack_s, release_s, self._duck_clock + attack_s + hold_s
        )

    def _step_duck(self, game, idle_dt: float = 0.0) -> None:
        cur_time = float(game.time) if (game is not None and hasattr(game, "time")) else None
        if self._paused:
            if cur_time is not None:
                self._last_game_time = cur_time
            return
        dt = 0.0
        if cur_time is not None:
            if self._last_game_time is not None:
                dt = max(0.0, cur_time - self._last_game_time)
            self._last_game_time = cur_time
        dt = dt or idle_dt
        self._duck_clock += dt

        expired_release = 0.0
        for key in tuple(self._duck_requests):
            req = self._duck_requests[key]
            if req[3] <= self._duck_clock:
                expired_release = max(expired_release, req[2])
                self._duck_requests.pop(key, None)

        if self._duck_requests:
            effective_target = min(req[0] for req in self._duck_requests.values())
            self._duck_release_s = max(req[2] for req in self._duck_requests.values())
        else:
            effective_target = 1.0
            if expired_release > 0.0:
                self._duck_release_s = expired_release

        if effective_target != self._duck_target:
            self._duck_target = effective_target
            if effective_target < self._duck_gain:
                attack_s = min(req[1] for req in self._duck_requests.values() if req[0] == effective_target)
                self._duck_rate = (self._duck_gain - effective_target) / attack_s if attack_s > 0.0 else float("inf")
            elif effective_target > self._duck_gain:
                release_s = expired_release if expired_release > 0.0 else self._duck_release_s
                self._duck_rate = (effective_target - self._duck_gain) / release_s if release_s > 0.0 else float("inf")
            else:
                self._duck_rate = 0.0

        if dt > 0.0 and self._duck_gain != effective_target:
            if effective_target < self._duck_gain:
                self._duck_gain = max(effective_target, self._duck_gain - self._duck_rate * dt)
            else:
                self._duck_gain = min(effective_target, self._duck_gain + self._duck_rate * dt)
        self._duck_gain = max(0.0, min(1.0, self._duck_gain))

    def reset(self, game=None, *, discard_commits: bool = True) -> None:
        self._halt_all()
        self._clear_duck(game)
        self._seen.clear()
        self._seen_fungal.clear()
        self._seen_fish.clear()
        self._seen_foot_water.clear()
        self._seen_water_events.clear()
        self._active_windups.clear()
        self._fish_warn_token = None
        self._paused = False
        self._step_phase = None
        self._step_seq = 0
        self._last_step_take.clear()
        self._last_variant.clear()
        self._last_player_step = -1e9
        self._last_npc_step.clear()
        self._gauge_active = False
        self._gauge_seq = 0
        self._last_fungal_pending = None
        self._peridiole_phase.clear()
        self._fungi_rustle.clear()
        self._leaf_rustle.clear()
        self._a01_bent.clear()
        self._a01_rustle_at.clear()
        self._last_drop_contact_at = -1e9
        self._last_foot_contact_at = -1e9
        self._last_water_merge_at = -1e9
        self._web_state = None
        self._web_vibrated = False
        self._web_tension_at = -1e9
        self._combat_tokens.clear()
        self._npc_landing.clear()
        if game is not None:
            self._epoch = game.world.run_epoch
            self._last_checkpoint = game.world.checkpoint_id
            self._last_growth_level = game.growth_level
            if discard_commits and hasattr(game, "audio_commits"):
                game.audio_commits.clear()
            if getattr(game, "fungal_launch", None) is not None:
                self._seen_fungal.update(game.fungal_launch.ledger.keys())
            water = getattr(game, "water", None)
            if water is not None:
                self._seen_fish.update(b.id for b in water.fx.bundles if b.owner[0] == "C261")
                self._seen_foot_water.update(b.id for b in water.fx.bundles if b.owner[0].startswith("feet/"))
                self._seen_water_events.update((t, k, p) for t, k, p in water.events)
            c212 = getattr(getattr(game, "npcs", None), "actors", {}).get("C212")
            if c212 is not None:
                self._web_state = c212.web
        else:
            self._epoch = None
            self._last_checkpoint = None
            self._last_growth_level = 0

    def _halt_channel(self, ch: int) -> None:
        if self.ready and self.mixer is not None:
            self.mixer.Mix_HaltChannel(ch)
        self._channels.pop(ch, None)

    def _stop_gauge_loop(self) -> None:
        if self._gauge_loop_active:
            self._gauge_loop_active = False
            if self.ready and self.mixer is not None:
                self.mixer.Mix_HaltChannel(GAUGE_LOOP_CHANNEL)

    def _start_gauge_loop(self) -> None:
        self._gauge_loop_active = True
        if self.muted or self._paused or not self.ready or self.mixer is None:
            return
        if self.mixer.Mix_Playing(GAUGE_LOOP_CHANNEL):
            return
        chunk = self.bank.chunks.get(("jump.gauge", "loop"))
        meta = self.bank.entries.get(("jump.gauge", "loop"))
        if chunk and meta:
            gain = min(1.0, meta["base_gain"] * self.master_gain)
            self.mixer.Mix_Volume(GAUGE_LOOP_CHANNEL, max(0, min(128, round(gain * 128))))
            self.mixer.Mix_PlayChannelTimed(GAUGE_LOOP_CHANNEL, chunk, -1, -1)

    def _halt_all(self) -> None:
        self._stop_gauge_loop()
        if self.ready and self.mixer is not None:
            for ch in SFX_CHANNELS:
                self.mixer.Mix_HaltChannel(ch)
        self._channels.clear()
        self._warning_channels.clear()
        if self._habitat_zone is not None and self.ready and self.mixer is not None:
            self.mixer.Mix_HaltChannel(HABITAT_CHANNEL)
        self._habitat_zone = None

    def _pick_variant(self, key: str, exact: str | None = None, prefix: str | None = None) -> str | None:
        if exact is not None:
            if key == 'locomotion.step':
                choices = [name for name in self.bank.variants(key)
                           if name == exact or name.startswith(exact+'_')]
                if len(choices) > 1:
                    choices = [name for name in choices if name != self._last_step_take.get(exact)]
                if not choices:return None
                chosen = choices[self._rng.randrange(len(choices))]
                self._last_step_take[exact] = chosen
                return chosen
            choices = [exact] if (key, exact) in self.bank.entries else []
        else:
            choices = self.bank.variants(key, prefix)
        if not choices:
            return None
        if len(choices) > 1:
            choices = [name for name in choices if name != self._last_variant.get(key)]
        chosen = choices[0] if len(choices) == 1 else choices[self._rng.randrange(len(choices))]
        self._last_variant[key] = chosen
        return chosen

    def _allocate_channel(self, priority: int) -> int | None:
        if not self.ready or self.mixer is None:
            return None
        for ch in SFX_CHANNELS:
            if not self.mixer.Mix_Playing(ch) and not self.mixer.Mix_Paused(ch):
                self._channels.pop(ch, None)
                return ch
        victim = min(
            ((prio, serial, ch) for ch, (prio, serial, _) in self._channels.items() if prio < priority),
            default=None,
        )
        if victim is None:
            return None
        _, _, ch = victim
        self._halt_channel(ch)
        return ch

    def emit(self, *, epoch: int, actor: str, action: int, cue: str, seq: int,
             variant: str | None = None, prefix: str | None = None, tag: str = "",
             gain_scale: float = 1.0) -> bool:
        dedupe = (epoch, actor, action, cue, seq)
        if dedupe in self._seen:
            return False
        self._seen.add(dedupe)
        chosen = self._pick_variant(cue, exact=variant, prefix=prefix)
        if chosen is None:
            return False
        priority = PRIORITY.get(cue, 1)
        channel = None
        played = False
        if not self.muted and not self._paused and self.ready and self.mixer is not None:
            chunk = self.bank.chunks.get((cue, chosen))
            if chunk:
                channel = self._allocate_channel(priority)
                if channel is not None:
                    scale = max(0.0, float(gain_scale))
                    jitter = (self._rng.uniform(1.0 - GAIN_JITTER, 1.0 + GAIN_JITTER)
                              if cue in JITTER_CUES else 1.0)
                    gain = min(1.0, self.bank.entries[(cue, chosen)]["base_gain"] * self.master_gain * scale * jitter)
                    self.mixer.Mix_Volume(channel, max(0, min(128, round(gain * 128))))
                    if self.mixer.Mix_PlayChannelTimed(channel, chunk, 0, -1) >= 0:
                        self._play_serial += 1
                        self._channels[channel] = (priority, self._play_serial, tag)
                        played = True
        if played:
            self._request_duck(epoch, actor, action, cue, chosen)
        if tag and channel is not None and played:
            old = self._warning_channels.get(tag)
            if old is not None and old != channel and self._channels.get(old, (0, 0, ""))[2] == tag:
                self._halt_channel(old)
            self._warning_channels[tag] = channel
        if self.trace_enabled:
            self.history.append({
                "epoch": epoch, "actor": actor, "action": action, "cue": cue,
                "variant": chosen, "seq": seq, "played": played, "channel": channel,
            })
        return True

    def emit_ui(self, variant: str, *, focused: bool = True) -> bool:
        """Play consumed UI feedback on dedicated UI channel (independent of world pause)."""
        if not focused or ("ui.feedback", variant) not in self.bank.entries:
            return False
        self._ui_seq += 1
        played = False
        channel = None
        if not self.muted and self.ready and self.mixer is not None:
            chunk = self.bank.chunks.get(("ui.feedback", variant))
            if chunk:
                gain = min(1.0, self.bank.entries[("ui.feedback", variant)]["base_gain"] * self.master_gain)
                self.mixer.Mix_Volume(UI_CHANNEL, max(0, min(128, round(gain * 128))))
                if self.mixer.Mix_PlayChannelTimed(UI_CHANNEL, chunk, 0, -1) >= 0:
                    played = True
                    channel = UI_CHANNEL
        if self.trace_enabled:
            self.history.append({
                "epoch": self._epoch if self._epoch is not None else 0,
                "actor": "UI", "action": self._ui_seq, "cue": "ui.feedback",
                "variant": variant, "seq": self._ui_seq, "played": played, "channel": channel,
            })
        return True

    def emit_glow_activate(self, game, slot: int) -> bool:
        """Emit A16 glow pulse once on actual E/F Story.interact commit (never proximity/decor)."""
        epoch = game.world.run_epoch
        if self._epoch != epoch:
            self.reset(game, discard_commits=False)
        self._glow_seq += 1
        return self.emit(epoch=epoch, actor=f"A16:{slot}", action=self._glow_seq,
                         cue="fungus.glow_activate", seq=self._glow_seq)

    def _cancel_warning(self, actor_code: str) -> None:
        ch = self._warning_channels.pop(actor_code, None)
        if ch is not None and self._channels.get(ch, (0, 0, ""))[2] == actor_code:
            self._halt_channel(ch)

    def after_step(self, game, was_playing: bool, dt: float = STEP) -> None:
        """Consume committed post-tick P1+P2 events. Call only after game.step() succeeds."""
        epoch = game.world.run_epoch
        if self._epoch != epoch:
            self.reset(game, discard_commits=False)
        commits = list(getattr(game, "audio_commits", ()))
        if hasattr(game, "audio_commits"):
            game.audio_commits.clear()
        if not was_playing:
            if game.run in ("Cleared", "Failed"):
                self._stop_gauge_loop()
                self._sync_habitat(game, idle_dt=dt)
            return

        progress_batch: list[tuple[int, object, str, str, int, int]] = []
        for cue, actor, action, data in commits:
            if cue == "player.jump":
                bonus = bool(data.get("bonus"))
                power = float(data.get("power", 1.0))
                variant = (("elastic_high" if power >= 0.7 else "elastic_low") if bonus
                           else "normal_low" if power < 0.55 else "normal_mid" if power < 0.85 else "normal_high")
                self.emit(epoch=epoch, actor=actor, action=action, cue=cue, seq=action, variant=variant)
            elif cue == "player.land":
                impact = float(data.get("impact", 0.0))
                mat = _landing_material(game, data.get("platform_id"))
                variant = ("hard_" if impact > 370 else "soft_") + mat
                self.emit(epoch=epoch, actor=actor, action=action, cue=cue, seq=action, variant=variant)
            elif cue == "combat.swing":
                self.emit(epoch=epoch, actor=actor, action=action, cue=cue, seq=0)
            elif cue == "combat.impact":
                mat = "hard_" if data.get("material") == "hard" else "body_"
                self.emit(epoch=epoch, actor=actor, action=action, cue=cue, seq=int(data.get("seq", action)), prefix=mat)
            elif cue == "object.shell_break":
                self.emit(epoch=epoch, actor=actor, action=action, cue=cue, seq=int(data.get("seq", action)))
            elif cue == "player.hurt":
                self.emit(epoch=epoch, actor=actor, action=action, cue=cue, seq=action)
            elif cue == "player.dying":
                variant = "drown" if data.get("variant") == "drown" else "collapse"
                self.emit(epoch=epoch, actor=actor, action=action, cue=cue, seq=action, variant=variant)
            elif cue == "resource.collect":
                self.emit(epoch=epoch, actor=actor, action=action, cue=cue, seq=int(data.get("seq", 1)))
            elif cue == "resource.consume":
                self.emit(epoch=epoch, actor=actor, action=action, cue=cue, seq=int(data.get("seq", action)))
            elif cue == "progress.confirm":
                variant = str(data.get("variant", "beacon"))
                anchor = data.get("anchor", actor)
                progress_batch.append((PROGRESS_RANK[variant], anchor, variant, str(actor), action, PROGRESS_RANK[variant]))

        # P2 growth.level_up: once per committed growth level transition.
        if game.growth_level > self._last_growth_level:
            self._last_growth_level = game.growth_level
            self.emit(epoch=epoch, actor="C011", action=game.launch_count,
                      cue="growth.level_up", seq=game.growth_level, variant="v1")

        # Checkpoint transition (independent of PresentationFX).
        cp_id = game.world.checkpoint_id
        if cp_id and cp_id != self._last_checkpoint:
            cp = next((c for c in game.world.checkpoints if c.checkpoint_id == cp_id), None)
            anchor = cp.required_beacons[-1] if (cp and cp.required_beacons) else cp_id
            progress_batch.append((PROGRESS_RANK["checkpoint"], anchor, "checkpoint", cp_id, 0, PROGRESS_RANK["checkpoint"]))
        self._last_checkpoint = cp_id

        # Cleared transition.
        if game.run == "Cleared":
            anchor = "goal:" + game.world.stage_id
            progress_batch.append((PROGRESS_RANK["clear"], anchor, "clear", anchor, 0, PROGRESS_RANK["clear"]))

        # Deduplicate same-tick same-anchor progress by clear > checkpoint > beacon; keep distinct anchors.
        best_by_anchor: dict[object, tuple] = {}
        for item in progress_batch:
            anchor = item[1]
            prev = best_by_anchor.get(anchor)
            if prev is None or item[0] > prev[0]:
                best_by_anchor[anchor] = item
        for _, _, variant, actor, action, seq in best_by_anchor.values():
            self.emit(epoch=epoch, actor=actor, action=action, cue="progress.confirm", seq=seq, variant=variant)

        # Failed transition only (never per hurt).
        if game.run == "Failed":
            self.emit(epoch=epoch, actor="C011", action=0, cue="run.failed", seq=1)

        # A17 / A18 committed receipts, pending prepare/cancel, and independent peridiole packets.
        self._observe_fungi(game, epoch)

        # C261 surface crossing + E01 small water contact & merge episodes.
        self._observe_water(game, epoch)

        if game.run != "Playing":
            self._stop_gauge_loop()
            self._gauge_active = False
            for code in tuple(self._active_windups):
                self._cancel_warning(code)
            self._active_windups.clear()
            if self._fish_warn_token is not None:
                self._cancel_warning("C261")
                self._fish_warn_token = None
            self._sync_habitat(game)
            return

        if getattr(game, "dying", False):
            self._sync_habitat(game)
            self._stop_gauge_loop()
            self._gauge_active = False
            for code in tuple(self._active_windups):
                self._cancel_warning(code)
            self._active_windups.clear()
            self._cancel_warning("C261")
            self._fish_warn_token = None
            return
        self._observe_warnings(game, epoch)
        self._observe_combat(game, epoch)
        self._observe_p2_gameplay(game, epoch)
        self._sync_habitat(game)

    def _sync_habitat(self, game, *, idle_dt: float = 0.0) -> None:
        """Gameplay-only ambient bed; StoryAudio retains exclusive channels 0 and 1."""
        if not self.habitat_ambience:
            return
        game_epoch = getattr(getattr(game, "world", None), "run_epoch", None)
        if self._epoch is not None and game_epoch is not None and game_epoch != self._epoch:
            paused = self._paused
            self.reset(game, discard_commits=False)
            self._paused = paused
        self._step_duck(game, idle_dt)
        zone = getattr(game.world, "level_id", "shore")
        zone = {"lotus": "pond"}.get(zone, zone)
        if zone not in ("shore", "pond", "reeds"):
            zone = "shore"
        if self.muted or not self.ready or self.mixer is None:
            if self._habitat_zone is not None and self.ready and self.mixer is not None:
                self.mixer.Mix_HaltChannel(HABITAT_CHANNEL)
            self._habitat_zone = None
            return
        ident = ("habitat.ambient", zone)
        chunk = self.bank.chunks.get(ident)
        if chunk is None:
            return
        duck = self._duck_gain
        if getattr(game, "dying", False) and getattr(game, "run", "Playing") == "Playing":
            duck = min(duck, 0.45)
        gain = self.bank.entries[ident]["base_gain"] * self.master_gain * duck
        self.mixer.Mix_Volume(HABITAT_CHANNEL, max(0, min(128, round(gain * 128))))
        if zone != self._habitat_zone:
            if self._habitat_zone is not None:
                self._halt_channel(HABITAT_CHANNEL)
                self._habitat_zone = None
            if self.mixer.Mix_PlayChannelTimed(HABITAT_CHANNEL, chunk, -1, -1) < 0:
                return
            self._habitat_zone = zone
        if self._paused:
            self.mixer.Mix_Pause(HABITAT_CHANNEL)

    def _observe_combat(self, game, epoch: int) -> None:
        variants = {
            "tongue_strike": "tongue", "labium_harpoon": "tongue",
            "tongue_reel": "reel", "swallow": "gulp",
            "web_spit": "silk", "web_zip_escape": "silk", "web_zip_strike": "silk",
            "web_grapple_move": "silk", "silk_bola_tether": "silk",
            "dragline_backstep": "silk", "dragline_pounce": "silk",
            "skim_evade": "water_dash", "surfactant_jet": "water_dash",
            "burrow_retreat": "litter", "ambush_pop": "litter",
        }
        npcs = getattr(game, "npcs", None)
        for actor in getattr(npcs, "actors", {}).values():
            if not _npc_alive(actor):
                self._combat_tokens.pop(actor.code, None)
                self._npc_landing.pop(actor.code, None)
                continue
            if abs(actor.x - game.x) > 360:
                continue
            behavior = getattr(actor, "behavior", None)
            token = (actor.pose_generation, getattr(actor, "events", 0), behavior)
            scale = _distance_scale(getattr(actor, "x", None), getattr(game, "x", None))
            if self._combat_tokens.get(actor.code) != token:
                self._combat_tokens[actor.code] = token
                variant = variants.get(behavior)
                if variant:
                    self.emit(epoch=epoch, actor=actor.code, action=token[1],
                              cue="predator.action", seq=actor.pose_generation, variant=variant,
                              gain_scale=scale)
            landed = bool(getattr(actor, "landing_clip", False))
            if actor.code == "C281" and landed and not self._npc_landing.get(actor.code, False):
                self.emit(epoch=epoch, actor=actor.code, action=round(game.time / STEP),
                          cue="predator.action", seq=actor.pose_generation, variant="heavy_land",
                          gain_scale=scale)
            self._npc_landing[actor.code] = landed

    def _observe_fungi(self, game, epoch: int) -> None:
        fungal = getattr(game, "fungal_launch", None)
        if fungal is None:
            return
        for key, receipt in fungal.ledger.items():
            if key in self._seen_fungal:
                continue
            self._seen_fungal.add(key)
            cue = "fungus.puff" if receipt.get("kind") == "fungus_spore_puff_release" else "fungus.splash_launch"
            self.emit(epoch=epoch, actor=str(receipt["source_id"]), action=int(receipt["generation"]),
                      cue=cue, seq=int(receipt["event_id"]))

        # P2 fungus.prepare (A17/A18 pending enter & cancel only; cancel never triggers puff/splash).
        cur = fungal.pending
        cur_key = (cur["source"], cur["generation"], cur["event_id"], cur["actor_id"]) if cur else None
        if cur_key != self._last_fungal_pending:
            if self._last_fungal_pending is not None and self._last_fungal_pending not in fungal.ledger:
                src, gen, eid, _ = self._last_fungal_pending
                self.emit(epoch=epoch, actor=str(src), action=int(eid),
                          cue="fungus.prepare", seq=int(gen) * 10000 + int(eid) * 2 + 1, variant="cancel")
            if cur_key is not None:
                src, gen, eid, _ = cur_key
                inst = fungal.instances.get(src)
                variant = "a17_enter" if (inst and inst.binding.code == "A17") else "a18_enter"
                self.emit(epoch=epoch, actor=str(src), action=int(eid),
                          cue="fungus.prepare", seq=int(gen) * 10000 + int(eid) * 2, variant=variant)
            self._last_fungal_pending = cur_key

        # P2 peridiole.contact (world-anchored independent packet lifetime).
        for pid, packet in fungal.projectiles.items():
            phase = packet.get("phase")
            prev = self._peridiole_phase.get(pid)
            if phase != prev:
                self._peridiole_phase[pid] = phase
                if phase in PERIDIOLE_RANK:
                    self.emit(epoch=epoch, actor=str(pid), action=0,
                              cue="peridiole.contact", seq=PERIDIOLE_RANK[phase], variant=phase,
                              gain_scale=_point_scale(packet.get("position"), getattr(game, "x", None)))

    def _observe_water(self, game, epoch: int) -> None:
        water = getattr(game, "water", None)
        if water is None:
            return
        player_x = getattr(game, "x", None)
        drops = getattr(water, "drops", None) or {}
        for bundle in water.fx.bundles:
            if bundle.owner[0] == "C261" and bundle.kind in ("exit", "reentry") and bundle.id not in self._seen_fish:
                self._seen_fish.add(bundle.id)
                scale = _point_scale(getattr(bundle, "point", None), player_x)
                self.emit(epoch=epoch, actor="C261", action=int(bundle.owner[1]),
                          cue="fish.surface", seq=int(bundle.id[-1]), variant=bundle.kind,
                          gain_scale=scale)
            elif bundle.owner[0].startswith("feet/") and bundle.kind == "contact" and bundle.id not in self._seen_foot_water:
                self._seen_foot_water.add(bundle.id)
                if game.time - self._last_foot_contact_at >= 0.09:
                    self._last_foot_contact_at = game.time
                    self.emit(epoch=epoch, actor=bundle.owner[0], action=int(bundle.owner[1]),
                              cue="water.small_contact", seq=int(bundle.id[-1]), prefix="foot_",
                              gain_scale=_point_scale(getattr(bundle, "point", None), player_x))

        for tick, kind, payload in water.events:
            ev = (tick, kind, payload)
            if ev in self._seen_water_events:
                continue
            self._seen_water_events.add(ev)
            if kind == "impact":
                if game.time - self._last_drop_contact_at >= 0.09:
                    self._last_drop_contact_at = game.time
                    drop_id = int(payload[1]) if isinstance(payload, tuple) and len(payload) > 1 else tick
                    self.emit(epoch=epoch, actor=f"drop:{drop_id}", action=tick,
                              cue="water.small_contact", seq=drop_id, prefix="drop_",
                              gain_scale=_point_scale(getattr(drops.get(drop_id), "p", None), player_x))
            elif kind == "merge":
                if game.time - self._last_water_merge_at >= 0.14:
                    self._last_water_merge_at = game.time
                    drop_id = int(payload[0]) if isinstance(payload, tuple) and len(payload) > 0 else tick
                    gen = int(payload[1]) if isinstance(payload, tuple) and len(payload) > 1 else 0
                    self.emit(epoch=epoch, actor=f"merge:{drop_id}", action=gen,
                              cue="water.merge", seq=tick,
                              gain_scale=_point_scale(getattr(drops.get(drop_id), "p", None), player_x))

    def _observe_p2_gameplay(self, game, epoch: int) -> None:
        # 1. jump.gauge (enter, loop, confirm; stop loop on cancel or support loss).
        in_gauge = game.jump_gauge_at is not None and game.support is not None
        if in_gauge and not self._gauge_active:
            self._gauge_active = True
            self._gauge_seq += 1
            self.emit(epoch=epoch, actor="C011", action=self._gauge_seq,
                      cue="jump.gauge", seq=self._gauge_seq * 2, variant="enter")
            self._start_gauge_loop()
        elif not in_gauge and self._gauge_active:
            self._gauge_active = False
            self._stop_gauge_loop()
            if game.prep is not None or game.pending_jump:
                self.emit(epoch=epoch, actor="C011", action=self._gauge_seq,
                          cue="jump.gauge", seq=self._gauge_seq * 2 + 1, variant="confirm")

        # 2. locomotion.step (player stride phase + throttled nearby grounded NPCs; zero rig recompute).
        if (game.support is not None and game.action == "Walk"
                and abs(game.vx) > 5.0 and game.clip in ("walk", "recovery_walk")):
            cycle = game.assets.tracks["walk", game.view].duration
            phase = 0 if game.gait < cycle * 0.5 else 1
            if self._step_phase is not None and phase != self._step_phase and game.time - self._last_player_step >= 0.16:
                self._last_player_step = game.time
                self._step_seq += 1
                pid = game.world.platform_ids.get(id(game.support))
                mat = _landing_material(game, pid)
                mode = "run_" if ("run" in game.held or abs(game.vx) > game.walk_speed * 1.35) else "walk_"
                self.emit(epoch=epoch, actor="C011", action=self._step_seq,
                          cue="locomotion.step", seq=self._step_seq, variant=mode + mat)
            self._step_phase = phase
        else:
            self._step_phase = None

        npcs = getattr(game, "npcs", None)
        if npcs is not None:
            from habitat_npcs import WALK, APPROACH
            moving_actions = WALK | APPROACH
            for actor in npcs.actors.values():
                if not _npc_alive(actor):
                    continue
                if (actor.action in moving_actions and not actor.in_water and not actor.vy
                        and abs(actor.x - game.x) <= 360.0):
                    last = self._last_npc_step.get(actor.code, -1e9)
                    if game.time - last >= 0.36:
                        self._last_npc_step[actor.code] = game.time
                        self._step_seq += 1
                        pid = game.world.platform_ids.get(id(actor.platform))
                        mat = _landing_material(game, pid)
                        mode = "run_" if (actor.action in APPROACH or actor.action == "fast_run_variant") else "walk_"
                        self.emit(epoch=epoch, actor=actor.code, action=self._step_seq,
                                  cue="locomotion.step", seq=self._step_seq, variant=mode + mat,
                                  gain_scale=0.75 * _distance_scale(actor.x, game.x))

            # 3. web.work (C212 web state transitions and vibration cue).
            c212 = npcs.actors.get("C212")
            if c212 is not None and _npc_alive(c212):
                web_scale = _distance_scale(getattr(c212, "x", None), getattr(game, "x", None))
                if self._web_state is not None and c212.web != self._web_state:
                    if c212.web == "damaged":
                        self.emit(epoch=epoch, actor="C212", action=round(game.time * 120),
                                  cue="web.work", seq=1, variant="damage", gain_scale=web_scale)
                    elif c212.web == "ready" and self._web_state in ("damaged", "anchored"):
                        self.emit(epoch=epoch, actor="C212", action=round(game.time * 120),
                                  cue="web.work", seq=2, variant="repair", gain_scale=web_scale)
                self._web_state = c212.web
                vibrating = "그물진동" in getattr(c212, "facts", ())
                if vibrating and not self._web_vibrated and game.time - self._web_tension_at >= 0.45:
                    self._web_tension_at = game.time
                    self.emit(epoch=epoch, actor="C212", action=round(game.time * 120),
                              cue="web.work", seq=3, variant="tension", gain_scale=web_scale)
                self._web_vibrated = vibrating

        # 4. vegetation.rustle (A09-A12 fungi contacts, A13-A15 leaf contacts, A01 deflection).
        player_x = getattr(game, "x", None)
        for code, (_, start, _) in getattr(game, "fungi_contacts", {}).items():
            if start is not None and start != self._fungi_rustle.get(code):
                prev = self._fungi_rustle.get(code, -1e9)
                self._fungi_rustle[code] = start
                if start - prev >= 0.25:
                    scale = _distance_scale(_fungi_x(game, code), player_x)
                    self.emit(epoch=epoch, actor=str(code), action=round(start * 120),
                              cue="vegetation.rustle", seq=1, prefix="fungi_", gain_scale=scale)
        for key, (_, start, _) in getattr(game, "leaf_contacts", {}).items():
            if start is not None and start != self._leaf_rustle.get(key):
                prev = self._leaf_rustle.get(key, -1e9)
                self._leaf_rustle[key] = start
                if start - prev >= 0.25:
                    scale = _distance_scale(_platform_x(game, key), player_x)
                    self.emit(epoch=epoch, actor=str(key), action=round(start * 120),
                              cue="vegetation.rustle", seq=2, prefix="leaf_", gain_scale=scale)
        water = getattr(game, "water", None)
        if water is not None:
            for key, source in water.motion_sources.items():
                if not getattr(source, "elastic", False):
                    continue
                bent = abs(source.a[0]) >= 0.45
                if bent and not self._a01_bent.get(key, False):
                    last = self._a01_rustle_at.get(key, -1e9)
                    if game.time - last >= 0.35:
                        self._a01_rustle_at[key] = game.time
                        src_x = (0.5 * (float(source.left) + float(source.right))
                                 if hasattr(source, "left") and hasattr(source, "right") else None)
                        scale = _distance_scale(src_x, player_x)
                        self.emit(epoch=epoch, actor=str(key), action=round(game.time * 120),
                                  cue="vegetation.rustle", seq=3, prefix="leaf_", gain_scale=scale)
                self._a01_bent[key] = bent

    def _observe_warnings(self, game, epoch: int) -> None:
        npcs = getattr(game, "npcs", None)
        alive: set[str] = set()
        if npcs is not None:
            from habitat_npcs import STRIKE, WATER
            for actor in npcs.actors.values():
                if (not _npc_alive(actor) or actor.action not in STRIKE
                        or actor.committed or game.time < actor.hurt_until):
                    continue
                when, _ = npcs.motion.contact(actor)
                if actor.age >= when:
                    continue
                alive.add(actor.code)
                action_id = max(0, round((game.time - actor.age) / STEP)) + 1
                token = (actor.pose_generation, actor.action, action_id)
                if self._active_windups.get(actor.code) != token:
                    self._active_windups[actor.code] = token
                    variant = "water" if actor.code in WATER else "ground"
                    scale = _distance_scale(getattr(actor, "x", None), getattr(game, "x", None))
                    self.emit(epoch=epoch, actor=actor.code, action=action_id,
                              cue="threat.warning", seq=actor.pose_generation,
                              variant=variant, tag=actor.code, gain_scale=scale)
        for code in tuple(self._active_windups):
            if code not in alive:
                self._active_windups.pop(code, None)
                actor = npcs.actors.get(code) if npcs is not None else None
                if actor is None or not actor.committed:
                    self._cancel_warning(code)

        pond = getattr(game, "pond", None)
        if pond is not None and _npc_alive(pond) and pond.phase == "warn":
            token = (getattr(pond, "pose_generation", epoch), pond.cycle)
            if self._fish_warn_token != token:
                self._fish_warn_token = token
                pond_x = getattr(pond, "target_x", None)
                if pond_x is None and getattr(pond, "mouth", None) is not None:
                    pond_x = pond.mouth[0]
                scale = _distance_scale(pond_x, getattr(game, "x", None))
                self.emit(epoch=epoch, actor="C261", action=int(pond.cycle),
                          cue="threat.warning", seq=int(token[0]), variant="fish", tag="C261",
                          gain_scale=scale)
        elif self._fish_warn_token is not None:
            self._fish_warn_token = None
            if pond is None or pond.phase != "attack":
                self._cancel_warning("C261")

    def sync(self, *, active: bool, run: str = "Playing", gauge_active: bool | None = None) -> None:
        """Pause world channels and discard a gauge loop if gameplay canceled the gauge."""
        if gauge_active is False:
            self._stop_gauge_loop()
        allow = bool(active) and run in ("Playing", "Cleared", "Failed")
        want_paused = not allow
        if want_paused == self._paused:
            return
        self._paused = want_paused
        if not self.ready or self.mixer is None:
            return
        for ch in SFX_CHANNELS:
            if want_paused:
                self.mixer.Mix_Pause(ch)
            else:
                self.mixer.Mix_Resume(ch)
        if self._habitat_zone is not None:
            if want_paused:
                self.mixer.Mix_Pause(HABITAT_CHANNEL)
            else:
                self.mixer.Mix_Resume(HABITAT_CHANNEL)
        if want_paused:
            self.mixer.Mix_Pause(GAUGE_LOOP_CHANNEL)
        elif self._gauge_loop_active and not self.muted:
            if self.mixer.Mix_Paused(GAUGE_LOOP_CHANNEL):
                self.mixer.Mix_Resume(GAUGE_LOOP_CHANNEL)
            else:
                self._start_gauge_loop()

    def close(self) -> None:
        self._halt_all()
        self._clear_duck()
        if self.ready and self.mixer is not None:
            self.mixer.Mix_HaltChannel(UI_CHANNEL)
        self.bank.close()
        self.ready = False
