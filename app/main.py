import base64
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.parse import quote_plus
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent.graph import agent_graph, evaluate_post, revise_post
from app.config import get_settings
from app.database import SessionLocal, init_db
from app.linkedin import authorization_url, exchange_code, fetch_analytics, publish_text_post
from app.models import Draft, LinkedInCredential
from app.security import require_app_token

logger = logging.getLogger("smartpost")
settings = get_settings()
if settings.langsmith_api_key:
    os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key
    os.environ["LANGCHAIN_TRACING_V2"] = str(settings.langchain_tracing_v2).lower()
    os.environ["LANGCHAIN_PROJECT"] = settings.langchain_project


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="SmartPost AI", description="Certificate-to-LinkedIn-post agent with explicit approval gating.", version="0.1.0", lifespan=lifespan)


class DraftEdit(BaseModel):
    post_text: str = Field(min_length=1, max_length=3000)
    hashtags: list[str] = Field(default_factory=list, max_length=10)


class RegenerateRequest(BaseModel):
    feedback: str = Field(default="", max_length=1000)


def _serialize(draft: Draft) -> dict:
    return {
        "id": draft.id, "status": draft.status,
        "certificate": json.loads(draft.certificate_json),
        "post_text": draft.post_text, "hashtags": json.loads(draft.hashtags_json),
        "evaluation": json.loads(draft.evaluation_json),
        "approved_at": draft.approval_at.isoformat() if draft.approval_at else None,
        "published_post_urn": draft.published_post_urn,
        "created_at": draft.created_at.isoformat() if draft.created_at else None,
    }


@app.get("/health")
def health():
    return {"status": "ok", "service": "smartpost-ai"}


@app.post("/api/drafts", dependencies=[Depends(require_app_token)])
async def create_draft(
    certificate_text: str = Form(default=""),
    research: bool = Form(default=False),
    image: UploadFile | None = File(default=None),
):
    image_data_url = ""
    if image:
        content_type = image.content_type or ""
        if not content_type.startswith("image/"):
            raise HTTPException(status_code=415, detail="Upload a certificate image (PNG, JPEG, or WebP)")
        image_bytes = await image.read(settings.max_upload_mb * 1024 * 1024 + 1)
        if len(image_bytes) > settings.max_upload_mb * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"Image exceeds {settings.max_upload_mb} MB")
        if not image_bytes:
            raise HTTPException(status_code=400, detail="Uploaded image is empty")
        image_data_url = f"data:{content_type};base64,{base64.b64encode(image_bytes).decode()}"
    if not certificate_text.strip() and not image_data_url:
        raise HTTPException(status_code=400, detail="Provide certificate text, an image, or both")
    try:
        state = agent_graph.invoke({"certificate_text": certificate_text, "image_data_url": image_data_url, "research_enabled": research})
    except Exception as exc:
        logger.exception("Agent workflow failed")
        error_name = type(exc).__name__
        if error_name in {"OpenAIRateLimitError", "RateLimitError"}:
            detail = "OpenAI rejected the request because this API account has no available credits or has reached its usage limit. Check OpenAI billing/limits and retry."
        elif error_name in {"OpenAIAuthenticationError", "AuthenticationError"}:
            detail = "OpenAI rejected the API key. Check OPENAI_API_KEY in the local .env or Render environment."
        elif error_name in {"ConnectError", "ConnectionError"} or "ollama" in str(exc).lower():
            detail = f"Local LLM error ({error_name}): {exc}. Make sure Ollama is running and the model is pulled."
        elif error_name in {"ResourceExhausted", "PermissionDenied", "InvalidArgument"} or "google" in str(exc).lower() or "gemini" in str(exc).lower():
            detail = f"Gemini API error ({error_name}): {exc}. Check GOOGLE_API_KEY and quota limits."
        else:
            detail = f"Agent workflow failed ({error_name}). Check model configuration and service logs."
        raise HTTPException(status_code=502, detail=detail) from exc
    if state.get("status") == "needs_input":
        return {"status": "needs_input", "certificate": state.get("certificate", {}),
                "missing_fields": state.get("missing_fields", []),
                "message": "Some certificate details are missing or uncertain. Add corrections to the certificate text and submit again."}
    draft = Draft(id=str(uuid4()), status="pending_approval",
                  certificate_json=json.dumps(state.get("certificate", {}), ensure_ascii=False),
                  post_text=state.get("post_text", ""),
                  hashtags_json=json.dumps(state.get("hashtags", []), ensure_ascii=False),
                  evaluation_json=json.dumps(state.get("evaluation", {}), ensure_ascii=False))
    with SessionLocal() as db:
        db.add(draft)
        db.commit()
        db.refresh(draft)
        return _serialize(draft)


@app.get("/api/drafts", dependencies=[Depends(require_app_token)])
def list_drafts(limit: int = 25):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    with SessionLocal() as db:
        drafts = db.scalars(select(Draft).order_by(Draft.created_at.desc()).limit(limit)).all()
        return [_serialize(item) for item in drafts]


@app.get("/api/drafts/{draft_id}", dependencies=[Depends(require_app_token)])
def get_draft(draft_id: str):
    with SessionLocal() as db:
        draft = db.get(Draft, draft_id)
        if not draft:
            raise HTTPException(status_code=404, detail="Draft not found")
        return _serialize(draft)


@app.patch("/api/drafts/{draft_id}", dependencies=[Depends(require_app_token)])
def edit_draft(draft_id: str, body: DraftEdit):
    clean_tags = [tag.lstrip("#").strip() for tag in body.hashtags if tag.strip()]
    with SessionLocal() as db:
        draft = db.get(Draft, draft_id)
        if not draft:
            raise HTTPException(status_code=404, detail="Draft not found")
        if draft.status in ("publishing", "published"):
            raise HTTPException(status_code=409, detail="A publishing or published draft cannot be edited")
        draft.post_text = body.post_text.strip()
        draft.hashtags_json = json.dumps(clean_tags[:10], ensure_ascii=False)
        draft.status = "pending_approval"
        draft.approval_at = None
        db.commit()
        db.refresh(draft)
        return _serialize(draft)


@app.post("/api/drafts/{draft_id}/approve", dependencies=[Depends(require_app_token)])
def approve_draft(draft_id: str):
    with SessionLocal() as db:
        draft = db.get(Draft, draft_id)
        if not draft:
            raise HTTPException(status_code=404, detail="Draft not found")
        if draft.status == "published":
            raise HTTPException(status_code=409, detail="This draft has already been published")
        if draft.status == "publishing":
            raise HTTPException(status_code=409, detail="This draft is currently being published")
        draft.status = "approved"
        draft.approval_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(draft)
        return _serialize(draft)


@app.post("/api/drafts/{draft_id}/regenerate", dependencies=[Depends(require_app_token)])
def regenerate_draft(draft_id: str, body: RegenerateRequest | None = None):
    feedback = (body.feedback if body else "").strip()
    with SessionLocal() as db:
        draft = db.get(Draft, draft_id)
        if not draft:
            raise HTTPException(status_code=404, detail="Draft not found")
        if draft.status in ("publishing", "published"):
            raise HTTPException(status_code=409, detail="A publishing or published draft cannot be regenerated")
        cert = json.loads(draft.certificate_json)
        prev_eval = json.loads(draft.evaluation_json)
        issues = list(prev_eval.get("issues", []))
        if feedback:
            issues.append(f"User feedback: {feedback}")
        elif not issues:
            issues.append("Write a fresh alternative angle while keeping all certificate facts accurate and concise.")
        state = {
            "certificate": cert,
            "post_text": draft.post_text,
            "hashtags": json.loads(draft.hashtags_json),
            "evaluation": {"passed": False, "score": prev_eval.get("score", 0), "issues": issues},
            "revision_count": 0,
        }
        try:
            revised = revise_post(state)
            state.update(revised)
            evaluated = evaluate_post(state)
        except Exception as exc:
            logger.exception("Draft regeneration failed")
            raise HTTPException(status_code=502, detail=f"Regeneration failed ({type(exc).__name__})") from exc
        draft.post_text = state.get("post_text", draft.post_text)
        draft.hashtags_json = json.dumps(state.get("hashtags", []), ensure_ascii=False)
        draft.evaluation_json = json.dumps(evaluated.get("evaluation", {}), ensure_ascii=False)
        draft.status = "pending_approval"
        draft.approval_at = None
        db.commit()
        db.refresh(draft)
        return _serialize(draft)


@app.post("/api/drafts/{draft_id}/publish", dependencies=[Depends(require_app_token)])
async def publish_draft(draft_id: str):
    with SessionLocal() as db:
        draft = db.get(Draft, draft_id)
        if not draft:
            raise HTTPException(status_code=404, detail="Draft not found")
        if draft.status != "approved" or not draft.approval_at:
            raise HTTPException(status_code=409, detail="Explicitly approve this draft before publishing")
        draft.status = "publishing"
        db.commit()
        commentary = draft.post_text + ("\n\n" + " ".join("#" + tag.lstrip("#") for tag in json.loads(draft.hashtags_json)) if draft.hashtags_json else "")
    try:
        post_urn = await publish_text_post(commentary)
    except Exception:
        with SessionLocal() as db:
            draft = db.get(Draft, draft_id)
            if draft and draft.status == "publishing":
                draft.status = "approved"
                db.commit()
        raise
    with SessionLocal() as db:
        draft = db.get(Draft, draft_id)
        draft.status = "published"
        draft.published_post_urn = post_urn
        db.commit()
        db.refresh(draft)
        return _serialize(draft)


@app.get("/api/linkedin/status", dependencies=[Depends(require_app_token)])
def linkedin_status():
    with SessionLocal() as db:
        item = db.get(LinkedInCredential, 1)
        if not item:
            return {"connected": False, "member_name": None, "member_sub": None, "expires_at": None, "expired": False}
        exp = item.expires_at if item.expires_at.tzinfo else item.expires_at.replace(tzinfo=timezone.utc)
        expired = exp < datetime.now(timezone.utc)
        return {
            "connected": not expired,
            "member_name": item.member_name,
            "member_sub": item.member_sub,
            "expires_at": item.expires_at.isoformat(),
            "expired": expired,
        }


@app.get("/api/linkedin/authorize-url", dependencies=[Depends(require_app_token)])
def linkedin_authorize_url():
    from secrets import token_urlsafe

    state = token_urlsafe(32)
    return {"url": authorization_url(state)}


@app.get("/auth/linkedin/callback")
async def linkedin_callback(code: str | None = None, state: str | None = None, error: str | None = None):
    frontend = get_settings().frontend_url.strip().rstrip("/")
    if error:
        if frontend:
            return RedirectResponse(url=f"{frontend}/?linkedin=error&reason={quote_plus(error)}", status_code=302)
        return {"status": "not_connected", "message": "LinkedIn authorization was declined or failed."}
    if not code or not state:
        raise HTTPException(status_code=400, detail="LinkedIn callback is missing code or state")
    name, sub, _, _ = await exchange_code(code, state)
    if frontend:
        return RedirectResponse(
            url=f"{frontend}/?linkedin=connected&member={quote_plus(name)}&sub={quote_plus(sub)}",
            status_code=302,
        )
    return {"status": "connected", "member_name": name, "member_sub": sub, "message": "LinkedIn connected. Return to SmartPost AI."}


@app.get("/api/analytics", dependencies=[Depends(require_app_token)])
async def analytics():
    return await fetch_analytics()


@app.get("/", include_in_schema=False)
def root():
    return {"service": "SmartPost AI", "docs": "/docs", "health": "/health"}
