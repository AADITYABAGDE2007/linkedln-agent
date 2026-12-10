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

st.set_page_config(page_title="SmartPost AI", page_icon="✦", layout="centered")

@st.cache_resource
def _http_session() -> requests.Session:
    return requests.Session()


http = _http_session()

settings = get_settings()
ui_password = settings.smartpost_ui_password
if not ui_password:
    st.error("SMARTPOST_UI_PASSWORD is not configured. Set it in .env or Render environment.")
    st.stop()

li_callback_state = st.query_params.get("linkedin", "")
li_callback_member = st.query_params.get("member", "")

with st.sidebar:
    st.title("✦ SmartPost AI")
    st.caption("Certificate-to-LinkedIn agent with explicit approval.")
    api_url = st.text_input("Backend URL", os.getenv("SMARTPOST_API_URL", "http://localhost:8000")).rstrip("/")
    entered_password = st.text_input("UI password", type="password")
    if not hmac.compare_digest(entered_password, ui_password):
        if li_callback_state == "connected":
            st.success(f"LinkedIn connected ({li_callback_member or 'verified'})! Enter your UI password above.")
        else:
            st.info("Enter the UI password to continue.")
        st.stop()

    api_token = settings.app_access_token
    if not api_token:
        st.error("APP_ACCESS_TOKEN is not configured for the UI service.")
        st.stop()
    headers = {"X-App-Token": api_token}

    if li_callback_state in ("connected", "error") or "li_status" not in st.session_state:
        try:
            r = http.get(f"{api_url}/api/linkedin/status", headers=headers, timeout=15)
            r.raise_for_status()
            st.session_state["li_status"] = r.json()
        except requests.RequestException:
            st.session_state.setdefault("li_status", {"connected": False})

    st.divider()
    research_enabled = st.toggle("Research credential context (Tavily)", value=False)
    if st.button("＋ New chat", use_container_width=True):
        st.session_state["messages"] = []
        st.session_state["active_draft"] = None
        st.rerun()

    st.divider()
    st.subheader("LinkedIn Account")
    li = st.session_state.get("li_status", {})
    if li.get("connected"):
        st.success(f"Connected: **{li.get('member_name') or 'LinkedIn Member'}**")
        if li.get("member_sub"):
            st.caption(f"LinkedIn ID: `{li['member_sub']}`")
    elif li.get("expired"):
        st.warning("LinkedIn session expired. Please reconnect.")
    else:
        st.warning("Not connected yet.")

    c_conn, c_ref = st.columns([3, 1])
    if c_conn.button("Connect / Switch" if li.get("connected") else "Connect LinkedIn", use_container_width=True):
        try:
            r = http.get(f"{api_url}/api/linkedin/authorize-url", headers=headers, timeout=15)
            r.raise_for_status()
            st.link_button("Authorize on LinkedIn ↗", r.json()["url"], use_container_width=True)
        except requests.RequestException as exc:
            st.error(str(exc))
    if c_ref.button("↻", help="Refresh LinkedIn status", use_container_width=True):
        try:
            r = http.get(f"{api_url}/api/linkedin/status", headers=headers, timeout=15)
            r.raise_for_status()
            st.session_state["li_status"] = r.json()
            st.rerun()
        except requests.RequestException as exc:
            st.error(str(exc))

    with st.expander("Analytics & History"):
        if st.button("Load analytics", use_container_width=True):
            try:
                r = http.get(f"{api_url}/api/analytics", headers=headers, timeout=45)
                r.raise_for_status()
                st.session_state["analytics"] = r.json()
            except requests.HTTPError as exc:
                try:
                    st.error(exc.response.json().get("detail", str(exc)))
                except Exception:
                    st.error(str(exc))
            except requests.RequestException as exc:
                st.error(str(exc))
        if "analytics" in st.session_state:
            st.json(st.session_state["analytics"])

        if st.button("Load recent drafts", use_container_width=True):
            try:
                r = http.get(f"{api_url}/api/drafts?limit=10", headers=headers, timeout=20)
                r.raise_for_status()
                st.session_state["recent_drafts"] = r.json()
            except requests.RequestException as exc:
                st.error(str(exc))
        for item in st.session_state.get("recent_drafts", []):
            if st.button(f"{item['status']} · {item['id'][:8]}", key=f"load-{item['id']}", use_container_width=True):
                st.session_state["active_draft"] = item
                st.rerun()

if "messages" not in st.session_state:
    st.session_state["messages"] = []
if "active_draft" not in st.session_state:
    st.session_state["active_draft"] = None


def _format_draft_markdown(draft: dict) -> str:
    tags = " ".join("#" + t.lstrip("#") for t in draft.get("hashtags", []))
    score = draft.get("evaluation", {}).get("score", "—")
    passed = "Passed" if draft.get("evaluation", {}).get("passed") else "Needs review"
    return f"{draft.get('post_text', '')}\n\n{tags}\n\n*Quality check: {score}/100 ({passed})*"


st.title("✦ SmartPost AI")
if li_callback_state == "connected":
    st.success(f"LinkedIn connected successfully as **{li_callback_member or st.session_state.get('li_status', {}).get('member_name') or 'LinkedIn Member'}**!")
    st.query_params.clear()
elif li_callback_state == "error":
    st.error("LinkedIn authorization was cancelled or failed.")
    st.query_params.clear()

li_top = st.session_state.get("li_status", {})
if li_top.get("connected"):
    st.caption(f"🟢 LinkedIn Connected: **{li_top.get('member_name') or 'LinkedIn Member'}** (ID: `{li_top.get('member_sub') or '—'}`)")
else:
    st.caption("🔴 LinkedIn Not Connected — connect your account from the sidebar to publish posts.")
if not st.session_state["messages"]:
    with st.chat_message("assistant"):
        st.write(
            "Upload a **certificate image** or paste **certificate details** below. "
            "I will analyze the content, think through the facts, generate a LinkedIn post, "
            "and ask you to **Accept** or **Reject** before posting."
        )

for msg in st.session_state["messages"]:
    with st.chat_message(msg["role"]):
        if msg.get("image_bytes"):
            st.image(msg["image_bytes"], width=280)
        if msg.get("content"):
            st.markdown(msg["content"])

# Approval Card for the active draft
active = st.session_state.get("active_draft")
if active and active.get("status") != "published":
    with st.container(border=True):
        cert = active.get("certificate", {})
        st.markdown(f"**Draft Approval Required** · `{active['id'][:8]}` · Status: `{active['status']}`")
        st.caption(
            f"Recipient: {cert.get('recipient_name') or '—'} | "
            f"Credential: {cert.get('course_or_credential') or '—'} | "
            f"Issuer: {cert.get('issuer') or '—'}"
        )
        tags_line = " ".join("#" + t.lstrip("#") for t in active.get("hashtags", []))
        st.markdown(active.get("post_text", ""))
        if tags_line:
            st.caption(tags_line)

        eval_info = active.get("evaluation", {})
        if eval_info.get("issues"):
            st.warning("Review notes: " + "; ".join(eval_info["issues"]))

        with st.expander("Edit text / hashtags before accepting"):
            edited_text = st.text_area("Post copy", active.get("post_text", ""), key=f"edit-copy-{active['id']}", height=130)
            edited_tags = st.text_input(
                "Hashtags (space separated, without #)",
                " ".join(active.get("hashtags", [])),
                key=f"edit-tags-{active['id']}",
            )
            if st.button("Save edits", key=f"save-{active['id']}"):
                try:
                    r = http.patch(
                        f"{api_url}/api/drafts/{active['id']}",
                        headers=headers,
                        json={"post_text": edited_text, "hashtags": edited_tags.split()},
                        timeout=30,
                    )
                    r.raise_for_status()
                    st.session_state["active_draft"] = r.json()
                    st.success("Edits saved.")
                    st.rerun()
                except requests.RequestException as exc:
                    st.error(str(exc))

        feedback = st.text_input(
            "Optional feedback if rejecting (e.g., 'make it shorter', 'mention Python')",
            key=f"fb-{active['id']}",
        )
        col_accept, col_reject = st.columns(2)

        if col_accept.button("✓ Accept & Post", type="primary", use_container_width=True, key=f"accept-{active['id']}"):
            with st.status("Approving and posting to LinkedIn...", expanded=True) as status:
                try:
                    st.write("Recording approval...")
                    if active.get("status") != "approved":
                        r_app = http.post(f"{api_url}/api/drafts/{active['id']}/approve", headers=headers, timeout=30)
                        r_app.raise_for_status()
                        active = r_app.json()
                        st.session_state["active_draft"] = active

                    st.write("Publishing post to LinkedIn...")
                    r_pub = http.post(f"{api_url}/api/drafts/{active['id']}/publish", headers=headers, timeout=60)
                    if r_pub.status_code in (401, 409):
                        detail = r_pub.json().get("detail", "Connect LinkedIn first.")
                        status.update(label="Approved (LinkedIn not connected)", state="complete", expanded=True)
                        st.warning(f"Draft approved! {detail} Connect LinkedIn in the sidebar, then click **Accept & Post** again.")
                    else:
                        r_pub.raise_for_status()
                        published = r_pub.json()
                        st.session_state["active_draft"] = published
                        status.update(label="Posted to LinkedIn!", state="complete", expanded=False)
                        st.session_state["messages"].append({
                            "role": "assistant",
                            "content": f"✅ **Accepted & Posted to LinkedIn!**\n\nPost URN: `{published.get('published_post_urn') or 'published'}`",
                        })
                        st.rerun()
                except requests.HTTPError as exc:
                    status.update(label="Posting failed", state="error", expanded=True)
                    try:
                        st.error(exc.response.json().get("detail", str(exc)))
                    except Exception:
                        st.error(str(exc))
                except requests.RequestException as exc:
                    status.update(label="Connection error", state="error", expanded=True)
                    st.error(str(exc))

        if col_reject.button("✕ Reject & Regenerate", use_container_width=True, key=f"reject-{active['id']}"):
            if feedback.strip():
                st.session_state["messages"].append({"role": "user", "content": f"Reject & revise: {feedback.strip()}"})
            else:
                st.session_state["messages"].append({"role": "user", "content": "Reject & regenerate a better version."})
            with st.chat_message("assistant"):
                with st.status("Thinking & regenerating draft...", expanded=True) as status:
                    try:
                        st.write("Analyzing rejection feedback...")
                        st.write("Thinking through a new version...")
                        st.write("Generating & evaluating updated post...")
                        r_reg = http.post(
                            f"{api_url}/api/drafts/{active['id']}/regenerate",
                            headers=headers,
                            json={"feedback": feedback},
                            timeout=180,
                        )
                        r_reg.raise_for_status()
                        updated = r_reg.json()
                        st.session_state["active_draft"] = updated
                        status.update(label="New draft ready for review", state="complete", expanded=False)
                        st.session_state["messages"].append({"role": "assistant", "content": _format_draft_markdown(updated)})
                        st.rerun()
                    except requests.HTTPError as exc:
                        status.update(label="Regeneration failed", state="error", expanded=True)
                        try:
                            st.error(exc.response.json().get("detail", str(exc)))
                        except Exception:
                            st.error(str(exc))
                    except requests.RequestException as exc:
                        status.update(label="Connection error", state="error", expanded=True)
                        st.error(str(exc))

# ChatGPT-style bottom input bar with image attachment
prompt = st.chat_input(
    "Paste certificate details or attach a certificate image...",
    accept_file=True,
    file_type=["png", "jpg", "jpeg", "webp"],
)

if prompt:
    user_text = (prompt.text or "").strip()
    uploaded = prompt.files[0] if prompt.files else None
    image_bytes = uploaded.getvalue() if uploaded else None

    st.session_state["messages"].append({
        "role": "user",
        "content": user_text or "(Uploaded certificate image)",
        "image_bytes": image_bytes,
    })

    with st.chat_message("user"):
        if image_bytes:
            st.image(image_bytes, width=280)
        if user_text:
            st.markdown(user_text)

    with st.chat_message("assistant"):
        with st.status("Analyzing certificate content...", expanded=True) as status:
            try:
                st.write("1. Analyzing content & extracting certificate facts...")
                st.write("2. Thinking & validating required fields...")
                st.write("3. Generating LinkedIn post & running quality check...")
                files = {"image": (uploaded.name, image_bytes, uploaded.type)} if uploaded else None
                response = http.post(
                    f"{api_url}/api/drafts",
                    headers=headers,
                    data={"certificate_text": user_text, "research": str(research_enabled).lower()},
                    files=files,
                    timeout=180,
                )
                if response.ok:
                    result = response.json()
                    if result.get("status") == "needs_input":
                        status.update(label="Need more certificate details", state="complete", expanded=False)
                        missing = ", ".join(result.get("missing_fields", [])) or "unclear fields"
                        reply = (
                            f"I analyzed the input, but some details are missing or uncertain (**{missing}**).\n\n"
                            f"Please reply with the exact recipient name, course/credential title, and issuer."
                        )
                        st.markdown(reply)
                        st.session_state["messages"].append({"role": "assistant", "content": reply})
                    else:
                        status.update(label="Draft ready — please Accept or Reject below", state="complete", expanded=False)
                        st.session_state["active_draft"] = result
                        reply = _format_draft_markdown(result)
                        st.session_state["messages"].append({"role": "assistant", "content": reply})
                        st.rerun()
                else:
                    status.update(label="Generation failed", state="error", expanded=True)
                    detail = response.json().get("detail", response.text)
                    st.error(detail)
                    st.session_state["messages"].append({"role": "assistant", "content": f"⚠️ Error: {detail}"})
            except requests.RequestException as exc:
                status.update(label="Could not reach backend", state="error", expanded=True)
                st.error(f"Could not reach backend: {exc}")
