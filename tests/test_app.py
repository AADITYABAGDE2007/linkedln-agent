import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_TMP_DIR.name, 'test.db')}"
os.environ["APP_ACCESS_TOKEN"] = "test-app-token"
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
os.environ["SMARTPOST_UI_PASSWORD"] = "test-ui-password"

from fastapi.testclient import TestClient  # noqa: E402

from app.agent.graph import validate_certificate  # noqa: E402
from app.database import engine, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.security import decrypt_token, encrypt_token, hash_state  # noqa: E402


class SmartPostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()
        cls.client = TestClient(app)
        cls.headers = {"X-App-Token": "test-app-token"}

    @classmethod
    def tearDownClass(cls) -> None:
        engine.dispose()
        _TMP_DIR.cleanup()

    def test_health_is_public(self) -> None:
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok", "service": "smartpost-ai"})

    def test_protected_route_requires_token(self) -> None:
        self.assertEqual(self.client.get("/api/drafts").status_code, 401)
        self.assertEqual(self.client.get("/api/drafts", headers={"X-App-Token": "wrong"}).status_code, 401)
        self.assertEqual(self.client.get("/api/drafts", headers=self.headers).status_code, 200)

    def test_security_encryption_and_hashing(self) -> None:
        encrypted = encrypt_token("secret-linkedin-token")
        self.assertNotEqual(encrypted, "secret-linkedin-token")
        self.assertEqual(decrypt_token(encrypted), "secret-linkedin-token")
        self.assertEqual(len(hash_state("abc")), 64)

    def test_validate_certificate(self) -> None:
        needs_input = validate_certificate({"certificate": {"recipient_name": "Aaditya"}})
        self.assertEqual(needs_input["validation_status"], "needs_input")
        self.assertIn("issuer", needs_input["missing_fields"])

        valid = validate_certificate({
            "certificate": {
                "recipient_name": "Aaditya",
                "course_or_credential": "Python",
                "issuer": "Coursera",
                "uncertainty": [],
            }
        })
        self.assertEqual(valid["validation_status"], "valid")

    def test_draft_approval_and_publish_gating(self) -> None:
        fake_state = {
            "status": "pending_approval",
            "certificate": {"recipient_name": "Aaditya", "course_or_credential": "AI", "issuer": "Org"},
            "post_text": "Completed AI certification.",
            "hashtags": ["AI", "Learning"],
            "evaluation": {"passed": True, "score": 92, "issues": []},
        }
        with patch("app.main.agent_graph.invoke", return_value=fake_state):
            created = self.client.post(
                "/api/drafts",
                headers=self.headers,
                data={"certificate_text": "Aaditya completed AI at Org", "research": "false"},
            )
        self.assertEqual(created.status_code, 200)
        draft_id = created.json()["id"]
        self.assertEqual(created.json()["status"], "pending_approval")

        # Cannot publish before approval
        blocked = self.client.post(f"/api/drafts/{draft_id}/publish", headers=self.headers)
        self.assertEqual(blocked.status_code, 409)

        # Approve
        approved = self.client.post(f"/api/drafts/{draft_id}/approve", headers=self.headers)
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.json()["status"], "approved")

        # Editing resets approval
        edited = self.client.patch(
            f"/api/drafts/{draft_id}",
            headers=self.headers,
            json={"post_text": "Updated post text.", "hashtags": ["#AI", "Python"]},
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json()["status"], "pending_approval")
        self.assertIsNone(edited.json()["approved_at"])
        self.assertEqual(edited.json()["hashtags"], ["AI", "Python"])

        # Re-approve and publish
        self.assertEqual(self.client.post(f"/api/drafts/{draft_id}/approve", headers=self.headers).status_code, 200)
        with patch("app.main.publish_text_post", new=AsyncMock(return_value="urn:li:share:12345")):
            published = self.client.post(f"/api/drafts/{draft_id}/publish", headers=self.headers)
        self.assertEqual(published.status_code, 200)
        self.assertEqual(published.json()["status"], "published")
        self.assertEqual(published.json()["published_post_urn"], "urn:li:share:12345")

    def test_regenerate_draft_resets_approval(self) -> None:
        fake_state = {
            "status": "pending_approval",
            "certificate": {"recipient_name": "Aaditya", "course_or_credential": "AI", "issuer": "Org"},
            "post_text": "Initial draft.",
            "hashtags": ["AI"],
            "evaluation": {"passed": True, "score": 85, "issues": []},
        }
        with patch("app.main.agent_graph.invoke", return_value=fake_state):
            created = self.client.post(
                "/api/drafts",
                headers=self.headers,
                data={"certificate_text": "Aaditya completed AI at Org", "research": "false"},
            )
        draft_id = created.json()["id"]
        self.assertEqual(self.client.post(f"/api/drafts/{draft_id}/approve", headers=self.headers).status_code, 200)

        with (
            patch("app.main.revise_post", return_value={"post_text": "Regenerated concise post.", "hashtags": ["AI", "Cert"], "revision_count": 1}),
            patch("app.main.evaluate_post", return_value={"evaluation": {"passed": True, "score": 95, "issues": []}}),
        ):
            regen = self.client.post(
                f"/api/drafts/{draft_id}/regenerate",
                headers=self.headers,
                json={"feedback": "make it shorter"},
            )
        self.assertEqual(regen.status_code, 200)
        self.assertEqual(regen.json()["status"], "pending_approval")
        self.assertIsNone(regen.json()["approved_at"])
        self.assertEqual(regen.json()["post_text"], "Regenerated concise post.")

    def test_gemini_provider_requires_api_key(self) -> None:
        from app.agent.graph import _model
        from app.config import get_settings

        get_settings.cache_clear()
        with patch.dict(os.environ, {"LLM_PROVIDER": "gemini", "GOOGLE_API_KEY": ""}, clear=False):
            with self.assertRaises(RuntimeError) as ctx:
                _model()
            self.assertIn("GOOGLE_API_KEY", str(ctx.exception))
        get_settings.cache_clear()

    def test_linkedin_status_and_callback_redirect(self) -> None:
        from datetime import datetime, timedelta, timezone
        from app.config import get_settings

        status_resp = self.client.get("/api/linkedin/status", headers=self.headers)
        self.assertEqual(status_resp.status_code, 200)
        self.assertFalse(status_resp.json()["connected"])
        self.assertIsNone(status_resp.json()["member_sub"])

        get_settings.cache_clear()
        with (
            patch.dict(os.environ, {"FRONTEND_URL": "https://smartpost-ui.onrender.com"}, clear=False),
            patch(
                "app.main.exchange_code",
                new=AsyncMock(return_value=("Aaditya Bagde", "sub-123", "tok", datetime.now(timezone.utc) + timedelta(days=30))),
            ),
        ):
            cb = self.client.get("/auth/linkedin/callback?code=abc&state=xyz", follow_redirects=False)
        get_settings.cache_clear()
        self.assertEqual(cb.status_code, 302)
        self.assertEqual(
            cb.headers["location"],
            "https://smartpost-ui.onrender.com/?linkedin=connected&member=Aaditya+Bagde&sub=sub-123",
        )


if __name__ == "__main__":
    unittest.main()
