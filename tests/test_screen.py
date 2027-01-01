"""Small windows stay on the monitor of the window they belong to."""

import tkinter as tk
import unittest
from unittest import mock

import tests
from jellyneko import screen


class PlaceTest(unittest.TestCase):
    def place(self, x, y, area, size=(300, 200)):
        window = mock.Mock()
        window.winfo_reqwidth.return_value, window.winfo_reqheight.return_value = size
        with mock.patch.object(screen, "work_area", return_value=area):
            screen.place(window, x, y, near=mock.Mock())
        return window.geometry.call_args.args[0]

    def test_stays_on_the_monitor(self):
        main, left = (0, 0, 2560, 1392), (-1920, 0, 0, 1080)
        self.assertEqual(self.place(500, 400, main), "+500+400")
        self.assertEqual(self.place(-50, -20, main), "+0+0")
        self.assertEqual(self.place(2500, 1380, main), "+2252+1184")
        self.assertEqual(self.place(-1700, 400, left), "+-1700+400")
        self.assertEqual(self.place(-100, 400, left), "+-308+400")
        self.assertEqual(self.place(-2000, 400, left), "+-1920+400")
        self.assertEqual(self.place(10, 10, main, size=(9000, 9000)), "+0+0")   # larger than the screen

    def test_real_window(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.update()
        left, top, right, bottom = screen.work_area(root)
        self.assertTrue(left <= root.winfo_rootx() < right and top <= root.winfo_rooty() < bottom)
        if corner := tests.second_screen():   # test windows open there
            self.assertEqual(left, corner[0])
        popup = tk.Toplevel(root)
        screen.place(popup, root.winfo_rootx() + 20, root.winfo_rooty() + 20, near=root)
        popup.update()
        self.assertEqual(screen.work_area(popup), (left, top, right, bottom))


if __name__ == "__main__":
    unittest.main()
