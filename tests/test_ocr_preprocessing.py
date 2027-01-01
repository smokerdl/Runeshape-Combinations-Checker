from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace

from PIL import Image

from ocr_scanner import (
    UPSCALE_FACTOR,
    OcrRow,
    OcrScanner,
    _is_ignored_ui_text,
    normalize_text,
    preprocess_for_ocr,
    preprocess_for_ocr_sharpened,
)


class OcrPreprocessingTests(unittest.TestCase):
    def test_variant_b_inverts_and_upscales_by_three(self):
        source = Image.new("RGB", (100, 20), (10, 20, 30))
        processed = preprocess_for_ocr(source)
        self.assertEqual(UPSCALE_FACTOR, 3)
        self.assertEqual(processed.size, (300, 60))
        self.assertEqual(processed.getpixel((150, 30)), (245, 235, 225))

    def test_sharpened_preprocessing_keeps_scale_and_changes_image(self):
        source = Image.new("RGB", (64, 20), (170, 170, 170))
        for x in range(8, 56, 8):
            for y in range(5, 15):
                for dx in range(2):
                    source.putpixel((x + dx, y), (65, 65, 65))

        standard = preprocess_for_ocr(source)
        sharpened = preprocess_for_ocr_sharpened(source)

        self.assertEqual(sharpened.size, (192, 60))
        self.assertNotEqual(standard.tobytes(), sharpened.tobytes())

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

    def test_focused_retry_uses_two_context_windows_and_preserves_row_position(self):
        scanner = OcrScanner.__new__(OcrScanner)
        scanner._engine = object()
        scanner._loop = asyncio.new_event_loop()
        calls = []

        async def fake_run_winrt_ocr(image, region_height):
            calls.append((image.size, region_height))
            return [OcrRow("Recovered reward name", "recovered reward name", 10, 90.0)]

        scanner._run_winrt_ocr = fake_run_winrt_ocr
        source = Image.new("RGB", (570, 790), (100, 100, 100))
        try:
            rows = scanner.retry_row(source, center_y=300)
        finally:
            scanner._loop.close()

        self.assertEqual(len(calls), 2)
        self.assertEqual([height for _size, height in calls], [36, 56])
        self.assertEqual([size[1] for size, _height in calls], [108, 168])
        self.assertEqual(len(rows), 2)
        self.assertEqual([row.center_y for row in rows], [300, 300])

    def test_sharpened_focused_retry_uses_the_same_two_context_windows(self):
        scanner = OcrScanner.__new__(OcrScanner)
        scanner._engine = object()
        scanner._loop = asyncio.new_event_loop()
        calls = []

        async def fake_run_winrt_ocr(image, region_height):
            calls.append((image.size, region_height))
            return [OcrRow("Recovered long reward", "recovered long reward", 10, 90.0)]

        scanner._run_winrt_ocr = fake_run_winrt_ocr
        source = Image.new("RGB", (570, 790), (100, 100, 100))
        try:
            rows = scanner.retry_row_sharpened(source, center_y=300)
        finally:
            scanner._loop.close()

        self.assertEqual([height for _size, height in calls], [36, 56])
        self.assertEqual([size[1] for size, _height in calls], [108, 168])
        self.assertEqual([row.center_y for row in rows], [300, 300])

    def test_search_placeholder_is_filtered_as_ui_noise(self):
        self.assertTrue(_is_ignored_ui_text(normalize_text("P Search here")))
        self.assertFalse(_is_ignored_ui_text(normalize_text("Ancient Rune of Decay")))


if __name__ == '__main__':
    unittest.main()
