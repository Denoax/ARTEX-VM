import ctypes
import importlib.util
from pathlib import Path
import unittest
from unittest import mock


spec = importlib.util.spec_from_file_location("artex_pam_helper", Path(__file__).with_name("artex_pam_helper.py"))
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class PAMHelperTest(unittest.TestCase):
    def test_pam_conversation_supplies_password(self):
        seen = {}

        def start(service, username, conversation_ptr, handle_ptr):
            self.assertEqual(service, b"artex")
            self.assertEqual(username, b"labadmin")
            conversation = ctypes.cast(conversation_ptr, ctypes.POINTER(helper.PamConversation)).contents
            message = helper.PamMessage(helper.PAM_PROMPT_ECHO_OFF, b"Password:")
            messages = (ctypes.POINTER(helper.PamMessage) * 1)(ctypes.pointer(message))
            responses = ctypes.POINTER(helper.PamResponse)()
            code = conversation.conv(1, messages, ctypes.byref(responses), None)
            self.assertEqual(code, helper.PAM_SUCCESS)
            seen["password"] = responses[0].resp
            # PAM owns and frees the C allocations returned by the callback.
            response_pointer = ctypes.cast(responses, ctypes.POINTER(ctypes.c_void_p))[0]
            helper.libc.free(response_pointer)
            helper.libc.free(ctypes.cast(responses, ctypes.c_void_p))
            ctypes.cast(handle_ptr, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.c_void_p(1)
            return helper.PAM_SUCCESS

        with mock.patch.object(helper.pam, "pam_start", side_effect=start), \
             mock.patch.object(helper.pam, "pam_authenticate", return_value=0), \
             mock.patch.object(helper.pam, "pam_acct_mgmt", return_value=0), \
             mock.patch.object(helper.pam, "pam_end", return_value=0):
            self.assertTrue(helper.pam_check("labadmin", "guest-password-1"))
        self.assertEqual(seen["password"], b"guest-password-1")

    def test_pam_failure_does_not_accept_login(self):
        with mock.patch.object(helper.pam, "pam_start", return_value=0), \
             mock.patch.object(helper.pam, "pam_authenticate", return_value=7), \
             mock.patch.object(helper.pam, "pam_end", return_value=0):
            self.assertFalse(helper.pam_check("labadmin", "wrong-password"))

    def test_password_rotation_during_pam_rejects_login_and_status(self):
        for password in ("old-password", None):
            with self.subTest(password=password), \
                 mock.patch.object(helper, "account_fingerprint", side_effect=["old-fingerprint", "new-fingerprint"]) as fingerprint, \
                 mock.patch.object(helper, "pam_check", return_value=True) as pam_check:
                self.assertIsNone(helper.verified_fingerprint("labadmin", "sudo", b"local-key", password))
                self.assertEqual(fingerprint.call_count, 2)
                pam_check.assert_called_once_with("labadmin", password)

    def test_stable_account_fingerprint_accepts_pam_result(self):
        with mock.patch.object(helper, "account_fingerprint", side_effect=["same", "same"]), \
             mock.patch.object(helper, "pam_check", return_value=True):
            self.assertEqual(helper.verified_fingerprint("labadmin", "sudo", b"local-key", "password"), "same")


if __name__ == "__main__":
    unittest.main()
