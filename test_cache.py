import unittest
from unittest.mock import AsyncMock

from cache import JolpicaCache


class JolpicaCacheTest(unittest.IsolatedAsyncioTestCase):
    async def test_returns_fresh_data_when_cache_fails(self):
        cache = JolpicaCache(AsyncMock())
        cache.get = AsyncMock(side_effect=RuntimeError("cache unavailable"))
        fetch = AsyncMock(return_value={"ok": True})

        self.assertEqual(await cache.get_or_fetch("test", fetch), {"ok": True})
        fetch.assert_awaited_once()

    async def test_get_ignore_expiration(self):
        pool = AsyncMock()
        import datetime
        from datetime import timezone
        past = datetime.datetime.now(timezone.utc) - datetime.timedelta(hours=1)
        pool.fetchrow.return_value = {
            "payload": '{"key": "value"}',
            "expires_at": past,
        }
        cache = JolpicaCache(pool)

        # Default ignore_expiration=False should return None
        self.assertIsNone(await cache.get("test"))
        # ignore_expiration=True should return the data
        self.assertEqual(await cache.get("test", ignore_expiration=True), {"key": "value"})

    async def test_stale_fallback_when_fetch_fails(self):
        cache = JolpicaCache(AsyncMock())
        # First call to get returns None (cache miss or expired), second call with ignore_expiration returns stale data
        cache.get = AsyncMock(side_effect=[None, {"stale": True}])
        fetch = AsyncMock(side_effect=RuntimeError("API is down"))

        result = await cache.get_or_fetch("test", fetch)
        self.assertEqual(result, {"stale": True})

    async def test_callable_ttl(self):
        cache = JolpicaCache(AsyncMock())
        cache.get = AsyncMock(return_value=None)
        cache.set = AsyncMock()
        fetch = AsyncMock(return_value={"has_results": True})

        ttl_fn = lambda data: 24.0 if data.get("has_results") else 0.25
        res = await cache.get_or_fetch("test", fetch, ttl_hours=ttl_fn)
        self.assertEqual(res, {"has_results": True})
        cache.set.assert_awaited_once_with("test", {"has_results": True}, 24.0)


if __name__ == "__main__":
    unittest.main()
