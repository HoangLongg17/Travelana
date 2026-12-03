import unittest
from unittest.mock import Mock

from google.api_core import exceptions as api

from src.errors import Conflict, WriteUncertain
from src.repository import PlaceRepository


class WriteRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.repo = PlaceRepository(Mock())
        self.ref = Mock()
        self.write = Mock(side_effect=api.DeadlineExceeded("timeout"))

    def test_matches_only_own_write_after_timeout(self):
        self.ref.get.return_value.to_dict.return_value = {"last_write_id": "ours"}
        self.repo._commit(self.ref, self.write, "ours")
        self.ref.get.assert_called_once()
        self.write.assert_called_once()
        self.ref.get.return_value.to_dict.return_value = {"last_write_id": "theirs"}
        with self.assertRaises(WriteUncertain):
            self.repo._commit(self.ref, self.write, "ours")
        self.assertEqual(self.write.call_count, 2)

    def test_delete_is_reconciled_by_absence(self):
        self.ref.get.return_value.exists = False
        self.repo._commit(self.ref, self.write)
        self.write.assert_called_once()
        self.ref.get.return_value.exists = True
        with self.assertRaises(WriteUncertain):
            self.repo._commit(self.ref, self.write)

    def test_failed_readback_never_replays(self):
        self.ref.get.side_effect = api.ServiceUnavailable("read failed")
        with self.assertRaises(WriteUncertain):
            self.repo._commit(self.ref, self.write, "ours")
        self.write.assert_called_once()

    def test_precondition_failure_does_not_replay(self):
        self.write.side_effect = api.FailedPrecondition("stale")
        with self.assertRaises(Conflict):
            self.repo._commit(self.ref, self.write, "ours")
        self.write.assert_called_once()
