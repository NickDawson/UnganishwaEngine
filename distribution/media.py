"""Render branded newsroom templates using only editor-authorized imagery."""
import base64
from io import BytesIO
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile


MAX_IMAGE = 5 * 1024 * 1024


def normalize_image(upload):
    from PIL import Image, ImageOps
    raw = upload.stream.read(MAX_IMAGE + 1)
    if len(raw) > MAX_IMAGE:
        raise ValueError('Upload a JPEG or PNG of at most 5 MB.')
    try:
        with Image.open(BytesIO(raw)) as image:
            if image.format not in ('JPEG', 'PNG') or image.width * image.height > 16_000_000:
                raise ValueError('Upload a JPEG or PNG of at most 16 megapixels.')
            image = ImageOps.exif_transpose(image).convert('RGB')
            image.thumbnail((1400, 1400))
            result = BytesIO()
            image.save(result, 'JPEG', quality=86)
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError('The image could not be decoded.') from exc
    return base64.b64encode(result.getvalue()).decode('ascii')


def card(post, copy, heading, body, vertical, number=None):
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    width, height = (1080, 1920) if vertical else (1080, 1350)
    canvas = Image.new('RGB', (width, height), '#0b2725')
    draw = ImageDraw.Draw(canvas)
    ink, accent = '#fffaf0', '#bfe9bb'

    def font(size, bold=False):
        path = os.getenv('STUDIO_FONT_BOLD' if bold else 'STUDIO_FONT_REGULAR')
        return ImageFont.truetype(path, size) if path else ImageFont.load_default(size=size)

    def lines(value, face, max_width):
        result, line = [], ''
        for word in value.split():
            while draw.textlength(word, font=face) > max_width:
                split = len(word) - 1
                while draw.textlength(word[:split], font=face) > max_width:
                    split -= 1
                if line:
                    result.append(line)
                    line = ''
                result.append(word[:split])
                word = word[split:]
            candidate = f'{line} {word}'.strip()
            if draw.textlength(candidate, font=face) > max_width:
                result.append(line)
                line = word
            else:
                line = candidate
        if line:
            result.append(line)
        return result

    def block(value, y, space, size, color, bold=False):
        for points in range(size, 19, -2):
            face = font(points, bold)
            rows = lines(value, face, 916)
            leading = round(points * 1.23)
            if len(rows) * leading <= space:
                draw.multiline_text((82, y), '\n'.join(rows), font=face, fill=color,
                                    spacing=max(4, leading - points))
                return
        raise ValueError('Shorten the text to fit the selected creative.')

    top = 150 if vertical else 78
    draw.rounded_rectangle((82, top, 147, top + 65), radius=14, fill=accent)
    draw.text((114, top + 31), 'U', anchor='mm', font=font(45, True), fill='#0b2725')
    draw.text((170, top + 10), 'UNGANISHWA', font=font(38, True), fill=ink)
    draw.text((82, top + 95), post['country'].replace('-', ' ').upper(), font=font(27), fill=accent)
    if number:
        draw.text((998, top + 20), number, anchor='ra', font=font(26), fill=accent)
    body_start = top + 520
    if post['image'] and number in (None, '1 / 3'):
        photo_height = 550 if vertical else 430
        with Image.open(BytesIO(base64.b64decode(post['image']))) as image:
            canvas.paste(ImageOps.fit(image, (916, photo_height)), (82, top + 150))
        block(post['credit'], top + 155 + photo_height, 50, 23, accent)
        start = top + photo_height + 210
        body_start = start + 215
        block(heading, start, 200, 74, ink, True)
    else:
        draw.rectangle((82, top + 166, 215, top + 174), fill=accent)
        block(heading, top + 220, 275, 85, ink, True)
    footer = height - (220 if vertical else 120)
    block(body, body_start, footer - body_start - 30, 40, ink)
    draw.line((82, footer, 998, footer), fill='#58847e', width=2)
    block(copy['cta'] + ' · Unganishwa.com', footer + 22, 80, 29, accent, True)
    output = BytesIO()
    canvas.save(output, 'PNG', optimize=True)
    return output.getvalue()


def render(post, copy):
    vertical = post['format'] in ('story', 'video')
    if post['format'] in ('poster', 'story'):
        return card(post, copy, copy['headline'], copy['summary'], vertical), 'image/png', 'unganishwa.png'
    slides = [
        card(post, copy, copy['hook'], copy['headline'], vertical, '1 / 3'),
        card(post, copy, 'Habari kwa ufupi' if post['language'] == 'sw' else 'The story',
             copy['summary'], vertical, '2 / 3'),
        card(post, copy, copy['cta'], post['source'], vertical, '3 / 3'),
    ]
    if post['format'] == 'carousel':
        result = BytesIO()
        with ZipFile(result, 'w') as archive:
            for index, slide in enumerate(slides, 1):
                archive.writestr(f'{index:02d}.png', slide)
        return result.getvalue(), 'application/zip', 'unganishwa-carousel.zip'
    from imageio_ffmpeg import get_ffmpeg_exe
    with TemporaryDirectory() as directory:
        root = Path(directory)
        for index, slide in enumerate(slides, 1):
            (root / f'{index}.png').write_bytes(slide)
        output = root / 'unganishwa.mp4'
        subprocess.run([get_ffmpeg_exe(), '-nostdin', '-loglevel', 'error', '-framerate', '1/5',
                        '-i', str(root / '%d.png'), '-vf', 'fps=24', '-an', '-c:v', 'libx264',
                        '-threads', '2', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(output)],
                       timeout=60, check=True, capture_output=True)
        return output.read_bytes(), 'video/mp4', 'unganishwa.mp4'
