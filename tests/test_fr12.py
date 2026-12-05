import secrets
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

import requests
from firebase_admin import exceptions

from scripts.admin_role import set_admin_role
from src.auth import InvalidCredentials, InvalidLoginInput, login
from src.errors import QuotaExceeded, StorageUnavailable, TravelanaError


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.password = secrets.token_urlsafe(24)
        self.email = "login-test@travelana.test"
        patches = ExitStack()
        self.addCleanup(patches.close)
        self.post = patches.enter_context(patch("src.auth.requests.post"))
        patches.enter_context(patch("src.auth.emulator_hosts", return_value=(None, None)))
        patches.enter_context(patch("src.auth.setting", return_value="test-client"))

    def test_invalid_form_makes_no_auth_request(self):
        for email, password, fields in (("", "", ["email", "password"]), ("abc", self.password, ["email"]),
                                        (self.email, "", ["password"])):
            with self.subTest(fields=fields), self.assertRaises(InvalidLoginInput) as error:
                login(email, password)
            self.assertEqual(error.exception.fields, fields)
        self.post.assert_not_called()

    def test_wrong_password_missing_and_disabled_accounts_share_one_public_error(self):
        messages = set()
        with self.assertLogs("travelana") as log:
            for reason in ("EMAIL_NOT_FOUND", "INVALID_PASSWORD", "INVALID_LOGIN_CREDENTIALS", "USER_DISABLED"):
                self.post.return_value.status_code = 400
                self.post.return_value.json.return_value = {"error": {"message": reason}}
                with self.assertRaises(InvalidCredentials) as error:
                    login(self.email, self.password)
                messages.add(str(error.exception))
        self.assertEqual(len(messages), 1)
        diagnostic = " ".join(log.output) + messages.pop()
        self.assertNotIn(self.password, diagnostic)
        self.assertNotIn(self.email, diagnostic)

    def test_sign_in_accepts_only_a_successful_verified_id_token(self):
        response = self.post.return_value
        response.status_code = 200
        token = secrets.token_urlsafe(24)
        response.json.return_value = {"idToken": token, "refreshToken": secrets.token_urlsafe(24)}
        with patch("src.auth.require_admin") as verify:
            self.assertEqual(login(" " + self.email, self.password), token)
            verify.assert_called_once_with(token)
            self.assertFalse(self.post.call_args.kwargs["allow_redirects"])
            verify.reset_mock()
            for code, payload, error in ((307, {"idToken": token}, StorageUnavailable),
                                          (200, {"idToken": None}, StorageUnavailable),
                                          (429, {}, QuotaExceeded)):
                response.status_code, response.json.return_value = code, payload
                with self.subTest(code=code), self.assertRaises(error):
                    login(self.email, self.password)
            self.post.side_effect = requests.Timeout(self.password)
            with self.assertRaises(StorageUnavailable) as failure:
                login(self.email, self.password)
            self.assertNotIn(self.password, str(failure.exception))
            verify.assert_not_called()


class OwnerCommandTests(unittest.TestCase):
    @patch("scripts.admin_role.auth")
    def test_revoke_can_resume_after_claim_removal(self, firebase):
        app = Mock()
        firebase.get_user.return_value.custom_claims = {"editor": True, "admin": True}
        firebase.revoke_refresh_tokens.side_effect = [exceptions.UnavailableError("offline"), None]
        with self.assertRaisesRegex(TravelanaError, "chạy lại"):
            set_admin_role("qa", grant=False, app=app)
        firebase.set_custom_user_claims.assert_called_once_with("qa", {"editor": True}, app=app)
        firebase.get_user.return_value.custom_claims = {"editor": True}
        set_admin_role("qa", grant=False, app=app)
        self.assertEqual(firebase.set_custom_user_claims.call_count, 1)
        self.assertEqual(firebase.revoke_refresh_tokens.call_count, 2)
