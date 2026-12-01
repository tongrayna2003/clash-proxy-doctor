"""Keep historical deployment identifiers out of the release, including this test's source."""
import hashlib
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SIGNATURES = [(5, 'b395bbd4f1fda3070deb857b4407f14ce3a6677a17f948eabd3bd6da8fe70e16'), (3, '10f508a861d66625a9801cda7c6477f47ee63ae8ea1868cf84e8239ae1ddf95c'), (6, 'd0f51928b5cfa6169b2ff4d9884794065d052e0fe037f18d96fe0fb8403a597b'), (7, 'ec6fe04d797b1dd77b29b7606dd8875053a4781e4634410135fd3c22cd28938e'), (9, 'b21492b15d85500ef49e5ad990ec8a530c27772b9a3d129770fd6c733257c19b'), (10, '22f14c1479f5b704b25981deacef31938078a8ee5c7723d38bf94ba45172dd6e'), (6, 'b81c8201acfc7639be3bd3d7f875ba5ca76e422fa2163cec9dace50662b637a7'), (3, '12fa26bd12ffdbe258c986b3d69c2535121b73f80c654008f265fd07b12b09e5'), (7, '034f0ca073e4bc873f1651c1b5323a82b7779cf9ac6981808c8021d6efc0f8fb'), (9, 'de1d4e971f4431d68d59bff75209c954c3f968db500bb5f3fcfbe30293cfbec2'), (11, '9777a69bf56ab28c4817b7b8695113cb85ff666907476899869405669072e649')]
ALLOWED = {".md", ".py", ".sh", ".yaml", ".yml", ".txt", ".gbk"}


class SanitizeTests(unittest.TestCase):
    def test_release_sources(self):
        patterns = [r"[a-z]:[/\\\\]+users[/\\\\]+[a-z0-9]", r"(?:gh[pousr]_|github_pat_|sk-proj-)[a-z0-9_-]{18,}",
                    r"bearer[ \\t]+[a-z0-9_-]{24,}", r"(?:日本|美国|新加坡|韩国|台湾)w[0-9]+"]
        # Only hash candidate substrings that start like a former identifier.
        # The hashes preserve the release check without storing the original user labels.
        starts = set("i快ltsh星fp")
        by_size = {}
        for size, digest in SIGNATURES:
            by_size.setdefault(size, set()).add(digest)
        for path in ROOT.rglob("*"):
            if ".git" in path.parts or not path.is_file() or path.suffix not in ALLOWED:
                continue
            value = path.read_text(encoding="gbk" if path.suffix == ".gbk" else "utf-8").casefold()
            self.assertFalse(any(re.search(p, value) for p in patterns), path.name)
            for index, char in enumerate(value):
                if char in starts:
                    for size, banned in by_size.items():
                        digest = hashlib.sha256(value[index:index+size].encode()).hexdigest()
                        self.assertNotIn(digest, banned, path.name)
