import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 60_000_000
EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}


def white_pixel_percent(image: Image.Image) -> float:
    rgb = np.asarray(image)
    white = 0
    for row in range(0, image.height, 512):
        white += np.count_nonzero(np.all(rgb[row:row + 512] >= 245, axis=2))
    return 100.0 * white / (image.width * image.height)


def load_image(path: Path) -> Image.Image:
    with Image.open(path) as source:
        if source.width * source.height > 60_000_000:
            raise ValueError("Scan exceeds the 60-million-pixel limit.")
        if getattr(source, "n_frames", 1) != 1:
            raise ValueError("Multi-page scans are not supported. Export each page separately.")
        return ImageOps.exif_transpose(source).convert("RGB")


def validate_regions(regions: object) -> list[dict[str, float]]:
    if not isinstance(regions, list) or not 1 <= len(regions) <= 50:
        raise ValueError("Draw between 1 and 50 photo regions.")
    result = []
    for region in regions:
        if (not isinstance(region, dict)
                or set(region) not in ({"x", "y", "w", "h", "angle"}, {"x", "y", "w", "h", "angle", "margin"})):
            raise ValueError("Each crop needs x, y, w, h and angle.")
        values = {}
        for key, value in region.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError("Crop coordinates must be finite numbers.")
            values[key] = float(value)
        if not (0 <= values["x"] <= 1 and 0 <= values["y"] <= 1
                and 0.005 <= values["w"] <= 1.5 and 0.005 <= values["h"] <= 1.5
                and -180 <= values["angle"] <= 180):
            raise ValueError("Crop coordinates are outside the allowed range.")
        if "margin" in values and not -0.3 <= values["margin"] <= 0.2:
            raise ValueError("Crop margin must be between -30% and 20%.")
        result.append(values)
    return result


def detect(image: Image.Image, settings: dict) -> list[dict[str, float]]:
    small = image.copy()
    small.thumbnail((1800, 1800))
    rgb = np.asarray(small)
    height, width = rgb.shape[:2]
    if settings["backing_enabled"]:
        colour = settings["backing_colour"].lstrip("#")
        reference = np.array([[[int(colour[n:n + 2], 16) for n in (0, 2, 4)]]], dtype=np.uint8)
        lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
        background = cv2.cvtColor(reference, cv2.COLOR_RGB2LAB).astype(np.float32)[0, 0]
        mask = (np.linalg.norm(lab - background, axis=2) > settings["colour_tolerance"]).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    else:
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        mask = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 30, 100)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    regions = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < settings["min_photo_area"] * width * height:
            continue
        (cx, cy), (w, h), angle = cv2.minAreaRect(contour)
        if w * h <= 0 or area / (w * h) < 0.65:
            continue
        if not settings["backing_enabled"]:
            perimeter = cv2.arcLength(contour, True)
            polygon = cv2.approxPolyDP(contour, 0.025 * perimeter, True)
            if len(polygon) != 4 or not cv2.isContourConvex(polygon):
                continue
        if angle > 45:
            w, h, angle = h, w, angle - 90
        regions.append({"x": cx / width, "y": cy / height, "w": w / width, "h": h / height, "angle": angle})
    if not regions:
        raise ValueError("No separate photo outlines found. Adjust detection settings or draw crops manually.")
    if len(regions) > 50:
        raise ValueError("Too many photo outlines. Increase the minimum photo area.")
    return sorted(regions, key=lambda r: (round(r["y"], 1), r["x"]))


def crop(image: Image.Image, region: dict[str, float], margin: float, rotation: int = 0) -> Image.Image:
    width, height = image.size
    w, h = region["w"] * width * (1 + 2 * margin), region["h"] * height * (1 + 2 * margin)
    if min(w, h) < 8:
        raise ValueError("Crop is too small; adjust its margin or boundaries.")
    rect = ((region["x"] * width, region["y"] * height), (w, h), region["angle"])
    points = cv2.boxPoints(rect)
    # boxPoints returns bottom-left, top-left, top-right, bottom-right.
    destination = np.float32([[0, h - 1], [0, 0], [w - 1, 0], [w - 1, h - 1]])
    transform = cv2.getPerspectiveTransform(points.astype(np.float32), destination)
    result = cv2.warpPerspective(np.asarray(image), transform, (round(w), round(h)), borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(result).rotate(-rotation, expand=True)


def rotate_fine(image: Image.Image, degrees: float) -> Image.Image:
    width, height = image.size
    radians = math.radians(degrees)
    new_width = math.ceil(abs(width * math.cos(radians)) + abs(height * math.sin(radians)))
    new_height = math.ceil(abs(height * math.cos(radians)) + abs(width * math.sin(radians)))
    if new_width * new_height > Image.MAX_IMAGE_PIXELS:
        raise ValueError("Rotated photo would exceed the 60-million-pixel limit.")
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), -degrees, 1)
    matrix[0, 2] += (new_width - width) / 2
    matrix[1, 2] += (new_height - height) / 2
    result = cv2.warpAffine(np.asarray(image), matrix, (new_width, new_height),
                            flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(result)
