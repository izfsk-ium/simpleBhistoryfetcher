import unittest

from bilibili_history import fetch_recent_history


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class FetchRecentHistoryTests(unittest.TestCase):
    def test_includes_cutoff_record_and_stops_after_older_record(self):
        cutoff = 9_000
        requests = []
        sleeps = []
        payload = {
            "code": 0,
            "data": {
                "list": [
                    {"view_at": cutoff},
                    {"view_at": cutoff - 1},
                ],
                "cursor": {"max": 123, "view_at": cutoff - 1},
            },
        }

        def http_get(url, **kwargs):
            requests.append((url, kwargs))
            return FakeResponse(payload)

        records, returned_cutoff = fetch_recent_history(
            "session-data",
            since_hours=1,
            now=cutoff + 3600,
            http_get=http_get,
            sleep=sleeps.append,
        )

        self.assertEqual(returned_cutoff, cutoff)
        self.assertEqual(records, [{"view_at": cutoff}])
        self.assertEqual(len(requests), 1)
        self.assertEqual(sleeps, [])


if __name__ == "__main__":
    unittest.main()
