"""Turn an uploaded picture into a small square JPEG."""
import io

from PIL import Image, ImageOps, UnidentifiedImageError

SIZE = 512
MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 40_000_000


def prepare(upload):
    """Return JPEG bytes, or raise ValueError with a message for the person.

    The picture is redrawn, so location and camera details in the file are dropped.
    """
    if not upload or not upload.filename:
        raise ValueError("Choose a picture first.")
    raw = upload.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("That picture is larger than 5 MB.")
    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ValueError("That picture has too many pixels. Use a smaller one.")
            image = ImageOps.exif_transpose(image).convert("RGBA")
            flat = Image.new("RGB", image.size, "white")
            flat.paste(image, mask=image.getchannel("A"))
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError):
        raise ValueError("Use a JPG, PNG or WebP picture.") from None
    # Keep a little more of the top, where faces usually are.
    square = ImageOps.fit(flat, (SIZE, SIZE), Image.Resampling.LANCZOS, centering=(0.5, 0.35))
    out = io.BytesIO()
    square.save(out, "JPEG", quality=86, optimize=True)
    return out.getvalue()
