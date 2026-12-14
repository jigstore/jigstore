import json
import unittest
from pathlib import Path

SERVER_JSON = Path(__file__).resolve().parent.parent / "server.json"


class ServerJsonTests(unittest.TestCase):
    def test_fits_registry_limits(self):
        # Limits from the MCP registry server.schema.json (the publish step returns 422 otherwise).
        data = json.loads(SERVER_JSON.read_text(encoding="utf-8"))
        self.assertLessEqual(len(data["description"]), 100)
        self.assertLessEqual(len(data["title"]), 100)
        self.assertLessEqual(len(data["name"]), 200)
        self.assertLessEqual(len(data["version"]), 255)


if __name__ == "__main__":
    unittest.main()
