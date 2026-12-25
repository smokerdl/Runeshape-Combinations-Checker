from __future__ import annotations

import unittest
from types import SimpleNamespace

from PIL import Image

from ocr_scanner import (
    UPSCALE_FACTOR,
    OcrScanner,
    _is_ignored_ui_text,
    normalize_text,
    preprocess_for_ocr,
)


class OcrPreprocessingTests(unittest.TestCase):
    def test_variant_b_inverts_and_upscales_by_three(self):
        source = Image.new("RGB", (100, 20), (10, 20, 30))
        processed = preprocess_for_ocr(source)
        self.assertEqual(UPSCALE_FACTOR, 3)
        self.assertEqual(processed.size, (300, 60))
        self.assertEqual(processed.getpixel((150, 30)), (245, 235, 225))

    def test_scan_crop_dimensions_scale_to_expected_variant_b_size(self):
        source = Image.new("RGB", (100, 20), (10, 20, 30))
        left = max(1, int(source.width * 0.30))
        right = int(source.width * 0.02)
        cropped = source.crop((left, 0, left + source.width - left - right, source.height))
        processed = preprocess_for_ocr(cropped)
        self.assertEqual(cropped.size, (68, 20))
        self.assertEqual(processed.size, (204, 60))

    def test_line_y_is_scaled_back_by_factor_three(self):
        line = SimpleNamespace(words=[SimpleNamespace(bounding_rect=SimpleNamespace(y=90, height=30))])
        center_y = OcrScanner._line_center_y(line, image_height=300, region_height=100)
        self.assertEqual(center_y, 35)

    def test_search_placeholder_is_filtered_as_ui_noise(self):
        self.assertTrue(_is_ignored_ui_text(normalize_text("P Search here")))
        self.assertFalse(_is_ignored_ui_text(normalize_text("Ancient Rune of Decay")))


if __name__ == '__main__':
    unittest.main()
