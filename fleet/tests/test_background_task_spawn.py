#!/usr/bin/env python3
"""
Unit tests for _spawn(), the fire-and-forget task wrapper in claude-agent-server.py
(TALOS wave-6 candidate: bare asyncio.create_task() sites hold no reference, so a
GC pass can silently drop one mid-await; _spawn() fixes that for the ~22
post_to_channel(...) call sites by holding a strong reference until completion).

Mirrors the exact production logic rather than importing the full
claude-agent-server (which requires aiosqlite and other runtime deps) — same
pattern as test_hibernation.py.
"""

import asyncio
import unittest


class TestSpawnHoldsStrongReference(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._background_tasks: set[asyncio.Task] = set()

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def test_task_is_tracked_while_pending(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def worker():
            started.set()
            await release.wait()

        task = self._spawn(worker())
        await started.wait()

        self.assertIn(task, self._background_tasks)

        release.set()
        await task

    async def test_task_is_discarded_on_completion(self):
        async def worker():
            return "done"

        task = self._spawn(worker())
        result = await task

        self.assertEqual(result, "done")
        self.assertNotIn(task, self._background_tasks)

    async def test_task_is_discarded_on_exception(self):
        async def worker():
            raise ValueError("boom")

        task = self._spawn(worker())
        with self.assertRaises(ValueError):
            await task

        self.assertNotIn(task, self._background_tasks)

    async def test_multiple_concurrent_spawns_all_tracked_then_cleared(self):
        release = asyncio.Event()

        async def worker():
            await release.wait()

        tasks = [self._spawn(worker()) for _ in range(5)]
        await asyncio.sleep(0)  # let them all start

        self.assertEqual(len(self._background_tasks), 5)

        release.set()
        await asyncio.gather(*tasks)

        self.assertEqual(len(self._background_tasks), 0)


if __name__ == "__main__":
    unittest.main()
