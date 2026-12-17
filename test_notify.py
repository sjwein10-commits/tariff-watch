"""Offline tests for notify.py; the HTTP call is mocked. Run: venv/bin/python -m unittest -v"""
import os
import unittest
from unittest import mock

import requests

import notify

ENV = {"REVALIDATE_URL": "https://site.example/api/revalidate", "REVALIDATE_SECRET": "s3cret"}


class RevalidateSiteTest(unittest.TestCase):
    @mock.patch.dict(os.environ, {}, clear=True)
    @mock.patch("notify.requests.post")
    def test_skips_when_not_configured(self, post):
        self.assertFalse(notify.revalidate_site())
        post.assert_not_called()

    @mock.patch.dict(os.environ, ENV, clear=True)
    @mock.patch("notify.requests.post")
    def test_posts_with_bearer_secret(self, post):
        post.return_value.raise_for_status.return_value = None
        self.assertTrue(notify.revalidate_site())
        post.assert_called_once_with(ENV["REVALIDATE_URL"], headers={"Authorization": "Bearer s3cret"}, timeout=15)

    @mock.patch.dict(os.environ, ENV, clear=True)
    @mock.patch("notify.requests.post")
    def test_failures_never_raise(self, post):
        resp = mock.MagicMock(status_code=401)
        post.return_value.raise_for_status.side_effect = requests.HTTPError(response=resp)
        self.assertFalse(notify.revalidate_site())
        post.side_effect = requests.ConnectionError("down")
        self.assertFalse(notify.revalidate_site())
        post.side_effect = ValueError("anything else")
        self.assertFalse(notify.revalidate_site())


if __name__ == "__main__":
    unittest.main()
