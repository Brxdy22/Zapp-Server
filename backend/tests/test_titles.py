"""Display titles (titles.py): provider tag prefixes, 4K badge, year / note tails, dotted names. Display only:
the raw name must survive where it is a key (index rows, search, sort). No network."""
import unittest

from zapp.titles import clean, disp


class Clean(unittest.TestCase):
    def test_tag_prefixes(self):
        self.assertEqual(clean("NF - The Swarm  (2021)", 2021), ("The Swarm", None))
        self.assertEqual(clean("4K-NF - Crew (2024)", 2024), ("Crew", "4K"))
        self.assertEqual(clean("4K-D+ - Moana 2", None), ("Moana 2", "4K"))
        self.assertEqual(clean("D+ - Sea Lions Of The Galapagos (2025)", 2025), ("Sea Lions Of The Galapagos", None))
        self.assertEqual(clean("AMZ - Reacher", None), ("Reacher", None))
        self.assertEqual(clean("4K-AMZ - Reacher", None), ("Reacher", "4K"))
        self.assertEqual(clean("NF-DO - Single Salma (2025)", 2025), ("Single Salma", None))
        self.assertEqual(clean("EN - Pets (2025) (MULTI SUB)", 2025), ("Pets", None))

    def test_real_titles_stay(self):
        for n in ("ACDC - No Bull (The Director's Cut)", "PS5 - The Future of Gaming", "Mission: Impossible - Fallout",
                  "X-Men - Days", "S.W.A.T.", "11.22.63", "C.I.Ape", "R.I.P.D.", "Emma.", "Live in 3D", "1917"):
            self.assertEqual(clean(n, None), (n, None), n)
        self.assertEqual(clean("Blade Runner 2049", 2017), ("Blade Runner 2049", None))

    def test_4k_tail_and_notes(self):
        self.assertEqual(clean("EN - My Penguin Friend 4K (2024)", 2024), ("My Penguin Friend", "4K"))
        self.assertEqual(clean("Maigret Sets A Trap (2016) ROWAN ATKINSON", 2016), ("Maigret Sets A Trap", None))
        self.assertEqual(clean("Love Under The Mistletoe (2026) Hallmark", 2026),
                         ("Love Under The Mistletoe (2026) Hallmark", None))  # mixed case tail: real words, kept
        self.assertEqual(clean("Some Film (1999)", 2001), ("Some Film (1999)", None))  # another year: kept

    def test_dotted(self):
        self.assertEqual(clean("Doctor.Who.The.Giggle.2023", 2023), ("Doctor Who The Giggle", None))
        self.assertEqual(clean("Best.Worst.Weekend.Ever.", None), ("Best Worst Weekend Ever", None))

    def test_never_empty(self):
        self.assertTrue(clean("NF - ", None)[0])
        self.assertEqual(clean("", None), ("", None))
        self.assertEqual(clean(None, None), ("", None))


class Disp(unittest.TestCase):
    def test_card(self):
        c = disp({"kind": "movie", "id": 7, "name": "4K-NF - Crew (2024)", "year": 2024})
        self.assertEqual(c, {"kind": "movie", "id": 7, "name": "Crew", "year": 2024, "q": "4K"})
        c = disp({"id": 7, "name": "4K-NF - Crew (2024)", "year": 2024}, raw=True)
        self.assertEqual(c["raw"], "4K-NF - Crew (2024)")
        c = disp({"id": 8, "name": "Heat", "year": 1995}, raw=True)
        self.assertEqual(c, {"id": 8, "name": "Heat", "year": 1995})  # nothing to clean: no extra keys
        self.assertEqual(disp({"id": 9, "name": None}), {"id": 9, "name": None})


if __name__ == "__main__":
    unittest.main()
