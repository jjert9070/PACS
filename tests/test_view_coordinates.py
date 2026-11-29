import itertools
import unittest

from PIL import Image

from view_coordinates import gesture_geometry, original_pixel, transformed_size
from viewer import ViewTransform


class CoordinatesTests(unittest.TestCase):
    def test_every_pixel_non_square_crop_rotation_and_both_flips(self):
        image = Image.new("RGB", (9, 7))
        for y in range(7):
            for x in range(9):
                image.putpixel((x, y), (x, y, 0))
        for turns, horizontal, vertical in itertools.product(range(4), (False, True), (False, True)):
            with self.subTest(turns=turns, horizontal=horizontal, vertical=vertical):
                transform = ViewTransform((2, 1, 8, 5), turns, horizontal, vertical)
                displayed = transform.apply(image)
                self.assertEqual(displayed.size, transformed_size(transform))
                w, h = displayed.size
                for y in range(h):
                    for x in range(w):
                        # Fractional CSS layout, scroll offset and non-integer scaling.
                        rect = (13.5, 27.25, w * 2.35, h * 2.35)
                        actual = original_pixel((rect[0] + (x + .5) * 2.35, rect[1] + (y + .5) * 2.35), rect, transform)
                        self.assertEqual(actual, displayed.getpixel((x, y))[:2])

    def test_one_pixel_and_last_pixel_are_valid_right_bottom_are_not(self):
        transform = ViewTransform((0, 0, 1, 1))
        self.assertEqual(original_pixel((39.99, 49.99), (10, 20, 30, 30), transform), (0, 0))
        transform = ViewTransform((0, 0, 9, 7))
        self.assertEqual(original_pixel((99.99, 89.99), (10, 20, 90, 70), transform), (8, 6))
        for point in ((9, 30), (20, 19), (100, 30), (20, 90), (-1, -1)):
            with self.assertRaises(ValueError):
                original_pixel(point, (10, 20, 90, 70), transform)

    def test_reverse_rectangle_includes_both_endpoints_and_outside_drag_fails(self):
        event = dict(start=[29.9, 39.9], end=[10.1, 20.1], image_rect=[10, 20, 40, 30], tool="rectangle")
        self.assertEqual(gesture_geometry(event, ViewTransform((0, 0, 4, 3))),
                         {"kind": "rectangle", "bounds": [0, 0, 2, 2]})
        event["end"] = [50, 35]
        with self.assertRaises(ValueError):
            gesture_geometry(event, ViewTransform((0, 0, 4, 3)))

    def test_reject_non_finite_boolean_and_changed_aspect(self):
        for rect, point in (([0, 0, 1, 1], [True, 0]), ([0, 0, 1, 1], [float("nan"), 0]),
                            ([0, 0, 1, 1], [10 ** 500, 0]),
                            ([0, 0, 1, float("inf")], [0, 0]), ([0, 0, 10, 10], [0, 0])):
            with self.assertRaises(ValueError):
                original_pixel(point, rect, ViewTransform((0, 0, 9, 7)))

    def test_ieee754_upper_boundary_stays_inside_crop_for_all_orientations(self):
        import math
        for left, width, rw in ((0.3, 0.7, 1), (0.3, 0.7, 7), (13.7, 17.3, 64), (100.3, 511.7, 512)):
            x_edge = math.nextafter(left + width, -math.inf)
            y_edge = math.nextafter(left + width, -math.inf)
            for turns, fh, fv in itertools.product(range(4), (False, True), (False, True)):
                transform = ViewTransform((2, 3, 2 + rw, 3 + rw), turns, fh, fv)
                px, py = original_pixel((x_edge, y_edge), (left, left, width, width), transform)
                self.assertTrue(2 <= px < 2 + rw and 3 <= py < 3 + rw, (left, width, rw, turns, fh, fv, px, py))
