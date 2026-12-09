import hmac
import os
import sys
from pathlib import Path

import requests
import streamlit as st

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import get_settings

st.set_page_config(page_title="SmartPost AI", page_icon="✦", layout="wide")
st.title("SmartPost AI")
st.caption("Turn a certificate into a LinkedIn draft. Review and approve every post yourself.")

api_url = st.sidebar.text_input("Backend URL", os.getenv("SMARTPOST_API_URL", "http://localhost:8000")).rstrip("/")
settings = get_settings()
ui_password = settings.smartpost_ui_password
if not ui_password:
    st.error("SMARTPOST_UI_PASSWORD is not configured. Set it in the local .env or Render UI service environment.")
    st.stop()
entered_password = st.sidebar.text_input("UI password", type="password")
if not hmac.compare_digest(entered_password, ui_password):
    st.info("Enter the UI password to continue.")
    st.stop()
api_token = settings.app_access_token
if not api_token:
    st.error("APP_ACCESS_TOKEN is not configured for the UI service.")
    st.stop()
headers = {"X-App-Token": api_token}

tab_create, tab_review, tab_linkedin, tab_analytics = st.tabs(["Create draft", "Review drafts", "LinkedIn", "Analytics"])

with tab_create:
    st.subheader("Certificate source")
    image = st.file_uploader("Certificate image", type=["png", "jpg", "jpeg", "webp"])
    text = st.text_area("Or paste certificate text / corrections", height=140,
                        help="If the image is unclear, add the exact missing details here.")
    research = st.checkbox("Research public context about the credential", value=False)
    if st.button("Generate draft", type="primary", disabled=not api_token):
        files = {"image": (image.name, image.getvalue(), image.type)} if image else None
        try:
            response = requests.post(f"{api_url}/api/drafts", headers=headers,
                                     data={"certificate_text": text, "research": str(research).lower()},
                                     files=files, timeout=180)
            if response.ok:
                result = response.json()
                if result.get("status") == "needs_input":
                    st.warning(result["message"])
                    st.json({"certificate": result.get("certificate"), "missing_fields": result.get("missing_fields")})
                else:
                    st.session_state["last_draft_id"] = result["id"]
                    st.success(f"Draft created: {result['id']}. Review it in the Review drafts tab.")
                    st.json(result)
            else:
                st.error(response.json().get("detail", response.text))
        except requests.RequestException as exc:
            st.error(f"Could not reach backend: {exc}")

with tab_review:
    st.subheader("Drafts awaiting your decision")
    if st.button("Refresh drafts", disabled=not api_token):
        try:
            response = requests.get(f"{api_url}/api/drafts", headers=headers, timeout=30)
            response.raise_for_status()
            st.session_state["drafts"] = response.json()
        except requests.RequestException as exc:
            st.error(str(exc))
    for draft in st.session_state.get("drafts", []):
        with st.expander(f"{draft['status'].replace('_', ' ').title()} · {draft['id'][:8]}", expanded=draft["status"] == "pending_approval"):
            st.json(draft["certificate"])
            post_text = st.text_area("Post copy", draft["post_text"], key=f"copy-{draft['id']}", height=150)
            hashtags = st.text_input("Hashtags (space separated, without #)", " ".join(draft["hashtags"],), key=f"tags-{draft['id']}")
            st.caption(f"Evaluation: {draft['evaluation'].get('score', '—')}/100 · " + ("Passed" if draft["evaluation"].get("passed") else "Needs human review"))
            if draft["evaluation"].get("issues"):
                st.write("Review notes: " + "; ".join(draft["evaluation"]["issues"]))
            if draft["status"] not in ("published", "publishing"):
                c1, c2, c3 = st.columns(3)
                if c1.button("Save edits", key=f"save-{draft['id']}"):
                    try:
                        r = requests.patch(f"{api_url}/api/drafts/{draft['id']}", headers=headers,
                                           json={"post_text": post_text, "hashtags": hashtags.split()}, timeout=30)
                        r.raise_for_status(); st.success("Saved. Refresh drafts to see the update.")
                    except requests.RequestException as exc:
                        st.error(str(exc))
                if c2.button("Approve this draft", key=f"approve-{draft['id']}", type="primary"):
                    try:
                        r = requests.post(f"{api_url}/api/drafts/{draft['id']}/approve", headers=headers, timeout=30)
                        r.raise_for_status(); st.success("Approval recorded. Publishing is still a separate action.")
                    except requests.RequestException as exc:
                        st.error(str(exc))
                if draft["status"] == "approved" and c3.button("Publish approved post", key=f"publish-{draft['id']}"):
                    try:
                        r = requests.post(f"{api_url}/api/drafts/{draft['id']}/publish", headers=headers, timeout=60)
                        r.raise_for_status(); st.success("Published to LinkedIn.")
                    except requests.RequestException as exc:
                        st.error(str(exc))

with tab_linkedin:
    st.subheader("LinkedIn account")
    if st.button("Check connection", disabled=not api_token):
        try:
            response = requests.get(f"{api_url}/api/linkedin/status", headers=headers, timeout=30)
            response.raise_for_status(); st.session_state["li_status"] = response.json()
        except requests.RequestException as exc:
            st.error(str(exc))
    if "li_status" in st.session_state:
        status = st.session_state["li_status"]
        st.write("Connected as " + status["member_name"] if status["connected"] else "No LinkedIn account connected yet.")
    if st.button("Connect LinkedIn", disabled=not api_token):
        try:
            response = requests.get(f"{api_url}/api/linkedin/authorize-url", headers=headers, timeout=30)
            response.raise_for_status()
            st.link_button("Continue to LinkedIn authorization", response.json()["url"])
        except requests.RequestException as exc:
            st.error(str(exc))

with tab_analytics:
    st.subheader("Post performance")
    if st.button("Load analytics", disabled=not api_token):
        try:
            response = requests.get(f"{api_url}/api/analytics", headers=headers, timeout=60)
            response.raise_for_status(); st.session_state["analytics"] = response.json()
        except requests.HTTPError as exc:
            try: st.error(exc.response.json().get("detail", str(exc)))
            except Exception: st.error(str(exc))
        except requests.RequestException as exc:
            st.error(str(exc))
    if "analytics" in st.session_state:
        st.json(st.session_state["analytics"])
