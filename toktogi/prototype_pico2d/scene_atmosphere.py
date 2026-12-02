"""Authored background-only atmosphere; no actor maps, clocks or physics inputs."""
from PIL import Image, ImageDraw

REVISION = 'habitat-atmosphere-r1'
ENVIRONMENT_PROFILE = dict(schema=1, effects=[], environment=True, feet=[], wind=True,
                           external_pollen=False, sources=[], revision=REVISION)
# World-x profiles: gain, display RGB lift, background haze alpha at its centre.
# Blended across 128px boundaries; never selected from the current Level ID.
REGIONS = ((0, 1590, .97, (2, 3, 2), 3),
           (1590, 3120, .94, (2, 5, 6), 7),
           (3120, 4265, .95, (3, 5, 5), 6),
           (4265, 6040, .96, (3, 4, 2), 4))


def profile_at(x):
    for index, row in enumerate(REGIONS[:-1]):
        edge = row[1]
        if x < edge-64:
            return row[2:]
        if x < edge+64:
            u = (x-edge+64)/128
            u = u*u*(3-2*u)
            other = REGIONS[index+1]
            return (row[2]+(other[2]-row[2])*u,
                    tuple(a+(b-a)*u for a,b in zip(row[3],other[3])),
                    row[4]+(other[4]-row[4])*u)
    return REGIONS[-1][2:]


def prepare_distant(image):
    """Bake once into the distant RGB only. Preserve coverage and pixel silhouettes."""
    if image.mode != 'RGBA':
        raise ValueError('Distant atmosphere requires RGBA')
    output = image.copy()
    # Eight-pixel strips bound loading work; smooth region blending avoids level popping.
    for x in range(0, image.width, 8):
        gain, lift, haze = profile_at(x+4)
        box = (x, 0, min(image.width, x+8), image.height)
        table = [min(255, max(0, round(v*gain+offset))) for offset in lift for v in range(256)]
        table += list(range(256))
        with image.crop(box) as source, source.point(table) as graded:
            # A fixed Bayer pattern keeps haze crisp at 1x, including fractional camera movement.
            mask = Image.new('L', graded.size)
            ink = ImageDraw.Draw(mask)
            bayer = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
            for y in range(200, min(360, image.height)):
                alpha = haze*max(0., 1-abs(y-280)/80)
                for dx in range(graded.width):
                    ink.point((dx,y), fill=min(255, int(alpha)+(bayer[y%4][(x+dx)%4] < (alpha%1)*16)))
            with mask, Image.new('RGBA', graded.size, (112, 139, 141, 255)) as color:
                with Image.composite(color, graded, mask) as mixed, source.getchannel('A') as alpha:
                    mixed.putalpha(alpha)
                    output.paste(mixed, box[:2])
    return output


def crop_clamped(image, box):
    """Nearest edge extension: camera safety margins cannot reveal transparent art borders."""
    left, top, right, bottom = box
    if image.mode != 'RGBA' or not (left < right and top < bottom):
        raise ValueError('Invalid landscape crop')
    result = image.crop(box)
    for x0, x1, sx in ((left, min(right, 0), 0), (max(left, image.width), right, image.width-1)):
        if x0 < x1:
            with image.crop((sx, 0, sx+1, image.height)) as column:
                with column.resize((x1-x0, image.height), Image.Resampling.NEAREST) as strip:
                    result.paste(strip, (x0-left, -top))
    for y0, y1, sy in ((top, min(bottom, 0), 0), (max(top, image.height), bottom, image.height-1)):
        if y0 < y1:
            # Extend the already clamped row, so all four corners match the same edge rule.
            with crop_clamped(image, (left, sy, right, sy+1)) as row:
                with row.resize((right-left, y1-y0), Image.Resampling.NEAREST) as strip:
                    result.paste(strip, (0, y0-top))
    return result

# Adopt the bounded authored gameplay effects; ecological source effects remain explicit.
GAMEPLAY_PROFILE = dict(ENVIRONMENT_PROFILE, effects=['V01','V02','V03','V04','V05','V06','V07','V08','V09','V10','V11'], revision='habitat-gameplay-r8')
