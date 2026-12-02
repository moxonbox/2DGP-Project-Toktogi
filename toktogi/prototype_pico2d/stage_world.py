"""A four-part seamless habitat course with optional vertical paths and recovery."""
from course import Course, Platform
from world import World, Level, Entity, Portal, Checkpoint

REVISION = 'habitat-r2'
WALK_SPEED = 72.
POND_SPAN = (1620, 4240)
WATER_Y = 400.
ZONES = (
    ('shore', '젖은 숲바닥', '이끼를 먹고 첫 등불을 켜세요. 버섯 위에서 E로 상단 우회로에 오를 수 있습니다.'),
    ('pond', '수면 잎길', '물결 경고 뒤 Space로 회피하세요. 착지 직전 Space로 탄성 도약을 이어가세요.'),
    ('lotus', '연꽃잎 수역', '연꽃잎을 따라 오르고 개구리의 긴 혀를 피해 세 번째 등불을 켜세요.'),
    ('reeds', '갈대숲 귀환', '가시 장애물은 E/F로 공격하세요. 네 등불을 모두 켠 뒤 마지막 깃발에서 멈추세요.'),
)
# Indices 0..17 and 21 form the continuous main route; 18..20 are optional perches and recovery.
SURFACE_DEFINITIONS = (
    ((25, 355, 380, 410), 'A04', 0),
    ((410, 630, 340, 390), 'A05', 45),
    ((685, 990, 380, 410), 'A04', 135),
    ((1045, 1265, 355, 385), 'A06', 180),
    ((1320, 1580, 370, 405), 'A04', 135),
    ((1635, 1875, 360, 378, 'elastic'), 'A13', 30),
    ((1930, 2170, 345, 363), 'A01', 0),
    ((2225, 2455, 360, 378, 'elastic'), 'A14', 150),
    ((2510, 2740, 340, 358), 'A01', 0),
    ((2795, 3110, 350, 374), 'A01', 0),
    ((3165, 3405, 330, 348), 'A08', 0),
    ((3460, 3696, 292, 312, 'elastic'), 'A08', 135),
    ((3750, 3986, 325, 365), 'A05', 45),
    ((4040, 4256, 340, 364), 'A08', 270),
    ((4310, 4616, 325, 365), 'A15', 30),
    ((4670, 4926, 352, 382), 'A06', 180),
    ((4980, 5230, 338, 360, 'elastic'), 'A06', 0),
    ((5286, 5540, 335, 375), 'A05', 315),
    ((36, 200, 240, 256), 'A08', 0),
    ((780, 910, 248, 264), 'A08', 135),
    ((3415, 3615, 370, 386), 'A01', 0),
    ((5596, 5960, 345, 375, 'goal'), 'A04', 135),
)
MAIN_ROUTE = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 21)
OPTIONAL_PLATFORMS = (18, 19, 20)
SURFACES = tuple(code for _, code, _ in SURFACE_DEFINITIONS)

LIGHTS = (
    (560, 235),
    (1580, 220),
    (2620, 205),
    (3660, 185),
    (4700, 165),
    (5720, 150),
)

# Interactive A16 glow replacements on fixed A04 logs and optional A17/A18 launch fungi.
FUNGAL_LAYOUT = (
    {'instance_id': 'A16/story/0', 'code': 'A16', 'host_platform': 0, 'story_slot': 0, 'point': [320, 380], 'scale': 0.38, 'yaw': 0},
    {'instance_id': 'A16/story/2', 'code': 'A16', 'host_platform': 2, 'story_slot': 2, 'point': [955, 380], 'scale': 0.38, 'yaw': 0},
    {'instance_id': 'A16/story/4', 'code': 'A16', 'host_platform': 4, 'story_slot': 4, 'point': [1545, 370], 'scale': 0.38, 'yaw': 0},
    {'instance_id': 'A16/story/21', 'code': 'A16', 'host_platform': 21, 'story_slot': 21, 'point': [5925, 345], 'scale': 0.38, 'yaw': 0},
    {'instance_id': 'A17/shore/optional_01', 'code': 'A17', 'host_platform': 0, 'point': [235, 380], 'scale': 0.45, 'yaw': 0},
    {'instance_id': 'A18/shore/optional_01', 'code': 'A18', 'host_platform': 2, 'point': [735, 380], 'scale': 0.85, 'yaw': 0, 'projectile_velocity': [80, -220]},
)


def world_light(x):
    for left, right in zip(LIGHTS, LIGHTS[1:]):
        middle = (left[0] + right[0]) / 2
        if x < middle - 240:
            return left
        if x <= middle + 240:
            t = (x - middle + 240) / 480
            t = t * t * (3 - 2 * t)
            return tuple(a + (b - a) * t for a, b in zip(left, right))
    return LIGHTS[-1]


def habitat_world():
    p = tuple(Platform(*values) for values, _, _ in SURFACE_DEFINITIONS)
    course = Course(
        platforms=p,
        spawn_x=125,
        checkpoint_platform=4,
        checkpoint=(1485, 370),
        food=(190, 380),
        beacon=(1430, 370),
        collect=(470, 340),
        shell=(5425, 335),
        goal_span=(5810, 5930),
        fail_bounds=(0, 6040, 560),
    )
    bounds = (
        (0, 0, 1600, 560),
        (1570, 0, 3140, 560),
        (3100, 0, 4280, 560),
        (4250, 0, 6040, 560),
    )
    levels = tuple(
        Level(key, f'stage_{i:02d}', area, title, prompt)
        for i, ((key, title, prompt), area) in enumerate(zip(ZONES, bounds, strict=True), 1)
    )
    items = (
        ('shore', 'food', course.food),
        ('shore', 'beacon', course.beacon),
        ('shore', 'collect', course.collect),
        ('pond', 'food', (2890, 350)),
        ('pond', 'beacon', (2955, 350)),
        ('pond', 'collect', (2285, 360)),
        ('lotus', 'beacon', (4125, 340)),
        ('lotus', 'collect', (3295, 330)),
        ('reeds', 'food', (5690, 345)),
        ('reeds', 'beacon', (5760, 345)),
        ('reeds', 'collect', (5035, 338)),
        ('reeds', 'shell', course.shell),
    )
    entities = tuple(Entity((REVISION, zone, kind), kind, point, zone) for zone, kind, point in items)
    beacons = tuple(e.key for e in entities if e.kind == 'beacon')
    world = World(
        course,
        revision=REVISION,
        levels=levels,
        entities=entities,
        portals=(
            Portal('shore_pond', 'shore', 'pond', 1590, 0, 560),
            Portal('pond_lotus', 'pond', 'lotus', 3120, 0, 560),
            Portal('lotus_reeds', 'lotus', 'reeds', 4265, 0, 560),
        ),
        checkpoints=(
            Checkpoint('shore_rest', 'shore', p[4], (1485, 370), beacons[:1]),
            Checkpoint('pond_rest', 'pond', p[9], (3015, 350), beacons[:2]),
            Checkpoint('lotus_rest', 'lotus', p[13], (4175, 340), beacons[:3]),
        ),
        spawn_platform=p[0],
        spawn_level='shore',
    )
    world.main_route = tuple(p[i] for i in MAIN_ROUTE)
    world.optional_platforms = tuple(p[i] for i in OPTIONAL_PLATFORMS)
    world.fungal_layout = FUNGAL_LAYOUT
    world.surface_art = {
        world.platform_ids[id(platform)]: {'asset': code, 'yaw': yaw}
        for platform, (_, code, yaw) in zip(p, SURFACE_DEFINITIONS, strict=True)
    }
    from food_resources import FoodPlacement
    # Food anchors leave room for both supported feeding tracks; ecological zone is independent of Level ID.
    definitions = (
        (0, 'env_wet_wood', 'Z2_emergent_objects'),
        (9, 'plant_lemna_minor', 'Z1_floating_mat'),
        (21, 'env_wet_wood', 'Z2_emergent_objects'),
    )
    placements = {}
    for entity, (index, substrate, zone) in zip(world.targets('food'), definitions, strict=True):
        support = p[index]
        instance = world.platform_ids[id(support)]
        placements[entity.key] = FoodPlacement(
            '/'.join(entity.key),
            substrate,
            instance,
            instance,
            (entity.point[0] - support.x0, entity.point[1] - support.y),
            zone,
        )
    world.food.bind(placements)
    from fungi import PLACEMENTS
    world.fungi_attachments = PLACEMENTS
    from wind import Wind
    world.wind = Wind(0., 60.)
    return world
