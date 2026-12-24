import unittest
from unittest.mock import Mock

from catalog import display, request


class Catalog(unittest.TestCase):
    def test_title(self):
        events = []
        response = request("valid", 7, lambda key: ("reader", "Fern"), events)
        self.assertEqual((response, display(response), events), ((200, "Fern"), "Fern", []))

    def test_invalid_session(self):
        store, events = Mock(return_value=("reader", "Fern")), []
        self.assertEqual(request("invalid", 7, store, events), (403, "denied"))
        store.assert_not_called()

    def test_other_account(self):
        events = []
        result = request("valid", 7, lambda key: ("other", "Moss"), events)
        self.assertEqual((result, display(result), events), ((403, "denied"), "Error: denied", ["denied"]))

    def test_store_failure(self):
        store, events = Mock(side_effect=RuntimeError("private detail")), []
        result = request("valid", 7, store, events)
        self.assertEqual((result, display(result), events), ((500, "failed"), "Error: failed", ["failed"]))
        store.assert_called_once_with(7)
