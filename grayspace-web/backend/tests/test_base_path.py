"""GRAYSPACE_BASE_PATH's normal form (base_path.py), which nginx's configuration and the settings share."""

import unittest

import base_path
from config import Settings
from control.settings import ControlSettings


class BasePath(unittest.TestCase):
    def test_the_root_and_paths(self):
        for value, expected in (("", ""), ("/", ""), ("  ", ""), ("/grayspace", "/grayspace"), ("grayspace/", "/grayspace"),
                                ("/apps/grayspace/", "/apps/grayspace"), ("/gray-space_1.0~x", "/gray-space_1.0~x")):
            with self.subTest(value=value):
                self.assertEqual(base_path.normalize(value), expected)

    def test_anything_else_is_refused(self):
        # It goes into nginx's configuration and the UI's HTML
        for value in ("/gray space", "/a//b", "/../etc", "/a/./b", "/a;b", "/a'b", '/a"b', "/a$b", "/a{b}", "/a\nb", "//evil.test", "/a?b", "/a#b"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                base_path.normalize(value)

    def test_grayspaces_own_paths_are_refused(self):
        # The rewrite would strip them from the un-prefixed requests that still reach the container
        for value in ("/api", "/deployments/x", "/ws", "/WS", "/control", "/static", "/health", "/index.html", "/novnc.js"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "GraySpace's own paths"):
                base_path.normalize(value)
        for value in ("/apis", "/grayspace/api", "/healthy"):
            with self.subTest(value=value):
                self.assertEqual(base_path.normalize(value), value)

    def test_both_settings_normalize_it(self):
        # The control plane's and the workers' (which inherit it)
        for cls in (ControlSettings, Settings):
            with self.subTest(cls.__name__):
                self.assertEqual(cls(GRAYSPACE_BASE_PATH="grayspace/").base_path, "/grayspace")
                self.assertEqual(cls(GRAYSPACE_BASE_PATH="").base_path, "")
                with self.assertRaises(ValueError):
                    cls(GRAYSPACE_BASE_PATH="/a b")

    def test_the_public_address_gets_the_base_path_when_it_names_only_the_origin(self):
        for public, base, expected in (("https://example.test", "/grayspace", "https://example.test/grayspace"),
                                       ("https://example.test/", "/grayspace", "https://example.test/grayspace"),
                                       ("https://example.test/grayspace/", "/grayspace", "https://example.test/grayspace"),
                                       ("https://grayspace.example.test", "", "https://grayspace.example.test"),
                                       (None, "/grayspace", None)):
            with self.subTest(public=public, base=base):
                self.assertEqual(ControlSettings(GRAYSPACE_PUBLIC_URL=public, GRAYSPACE_BASE_PATH=base).public_address, expected)


if __name__ == "__main__":
    unittest.main()
