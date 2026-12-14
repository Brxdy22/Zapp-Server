"""Display titles (titles.py): provider tag prefixes, 4K badge, year / note tails, dotted names. Display only:
the raw name must survive where it is a key (index rows, search, sort). No network."""
import unittest

from zapp.titles import clean, disp


class Clean(unittest.TestCase):
    def test_tag_prefixes(self):
        self.assertEqual(clean("NF - The Tinkerers  (2021)", 2021), ("The Tinkerers", None))
        self.assertEqual(clean("4K-NF - Cinder (2024)", 2024), ("Cinder", "4K"))
        self.assertEqual(clean("4K-D+ - Lagoona 2", None), ("Lagoona 2", "4K"))
        self.assertEqual(clean("D+ - Sea Otters Of The Driftwood Isles (2025)", 2025), ("Sea Otters Of The Driftwood Isles", None))
        self.assertEqual(clean("AMZ - Gravelmoor", None), ("Gravelmoor", None))
        self.assertEqual(clean("4K-AMZ - Gravelmoor", None), ("Gravelmoor", "4K"))
        self.assertEqual(clean("NF-DO - Single Mireth (2025)", 2025), ("Single Mireth", None))
        self.assertEqual(clean("EN - Pocketful (2025) (MULTI SUB)", 2025), ("Pocketful", None))

    def test_real_titles_stay(self):
        for n in ("AKRO - No Brake (The Director's Cut)", "ZX9 - The Future of Arcades", "Operation: Unlikely - Rubble",
                  "X-Folk - Nights", "P.L.U.M.B.", "10.21.47", "D.J.Fox", "R.O.B.O.", "Wrenna.", "Dance in 3D", "1791"):
            self.assertEqual(clean(n, None), (n, None), n)
        self.assertEqual(clean("Chrome Courier 2061", 2017), ("Chrome Courier 2061", None))

    def test_4k_tail_and_notes(self):
        self.assertEqual(clean("EN - My Walrus Neighbour 4K (2024)", 2024), ("My Walrus Neighbour", "4K"))
        self.assertEqual(clean("Inspector Wren Sets A Snare (2016) JANE ROE", 2016), ("Inspector Wren Sets A Snare", None))
        self.assertEqual(clean("Love Under The Lanterns (2026) Cozyfilm", 2026),
                         ("Love Under The Lanterns (2026) Cozyfilm", None))  # mixed case tail: real words, kept
        self.assertEqual(clean("Some Film (1999)", 2001), ("Some Film (1999)", None))  # another year: kept

    def test_dotted(self):
        self.assertEqual(clean("Captain.Blue.The.Riddle.2023", 2023), ("Captain Blue The Riddle", None))
        self.assertEqual(clean("Best.Odd.Picnic.Ever.", None), ("Best Odd Picnic Ever", None))

    def test_never_empty(self):
        self.assertTrue(clean("NF - ", None)[0])
        self.assertEqual(clean("", None), ("", None))
        self.assertEqual(clean(None, None), ("", None))


class Disp(unittest.TestCase):
    def test_card(self):
        c = disp({"kind": "movie", "id": 7, "name": "4K-NF - Cinder (2024)", "year": 2024})
        self.assertEqual(c, {"kind": "movie", "id": 7, "name": "Cinder", "year": 2024, "q": "4K"})
        c = disp({"id": 7, "name": "4K-NF - Cinder (2024)", "year": 2024}, raw=True)
        self.assertEqual(c["raw"], "4K-NF - Cinder (2024)")
        c = disp({"id": 8, "name": "Kettle", "year": 1995}, raw=True)
        self.assertEqual(c, {"id": 8, "name": "Kettle", "year": 1995})  # nothing to clean: no extra keys
        self.assertEqual(disp({"id": 9, "name": None}), {"id": 9, "name": None})


if __name__ == "__main__":
    unittest.main()
