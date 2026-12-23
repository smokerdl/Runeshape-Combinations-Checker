from __future__ import annotations

import threading
import unittest
from unittest.mock import patch

import requests

from price_repository import EXCHANGE_TYPES, PriceEntry, PriceRepository


class PriceRepositoryFailureTests(unittest.TestCase):
    def test_initial_fetch_reports_when_no_usable_categories_are_returned(self):
        repository = PriceRepository()
        with patch.object(repository, "_fetch_and_merge", return_value=False):
            with self.assertRaises(RuntimeError):
                repository.initial_fetch("Test League")

    def test_all_http_failures_preserve_previous_cache(self):
        repository = PriceRepository()
        original = {"orb of annulment": PriceEntry(1.25, 12.5)}
        repository._prices = dict(original)

        def fail_fetch(_league: str, _exchange_type: str):
            raise requests.HTTPError("503 Service Unavailable")

        with patch.object(repository, "_fetch_type", side_effect=fail_fetch):
            repository._fetch_and_merge("Test League")

        self.assertEqual(repository.prices, original)

    def test_empty_category_responses_do_not_clear_previous_cache(self):
        repository = PriceRepository()
        original = {"orb of annulment": PriceEntry(1.25, 12.5)}
        repository._prices = dict(original)

        with patch.object(repository, "_fetch_type", return_value={}):
            repository._fetch_and_merge("Test League")

        self.assertEqual(repository.prices, original)

    def test_partial_success_keeps_data_from_failed_categories(self):
        repository = PriceRepository()
        original = {"old category item": PriceEntry(2.0, 20.0)}
        repository._prices = dict(original)

        def mixed_fetch(_league: str, exchange_type: str):
            if exchange_type == EXCHANGE_TYPES[0]:
                return {"fresh category item": PriceEntry(3.0, 30.0)}
            raise requests.HTTPError("temporary failure")

        with patch.object(repository, "_fetch_type", side_effect=mixed_fetch):
            repository._fetch_and_merge("Test League")

        self.assertIn("old category item", repository.prices)
        self.assertIn("fresh category item", repository.prices)

    def test_cancelled_refresh_stops_after_current_request_and_preserves_cache(self):
        repository = PriceRepository()
        original = {"old category item": PriceEntry(2.0, 20.0)}
        repository._prices = dict(original)
        cancel_event = threading.Event()
        calls = []

        def cancel_after_first(_league: str, exchange_type: str):
            calls.append(exchange_type)
            cancel_event.set()
            return {"fresh category item": PriceEntry(3.0, 30.0)}

        with patch.object(repository, "_fetch_type", side_effect=cancel_after_first):
            succeeded = repository._fetch_and_merge(
                "Test League",
                cancel_event=cancel_event,
            )

        self.assertFalse(succeeded)
        self.assertEqual(len(calls), 1)
        self.assertEqual(repository.prices, original)


if __name__ == "__main__":
    unittest.main()
