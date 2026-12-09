# SmartPost AI

SmartPost AI turns certificate text or an image into a reviewed LinkedIn post draft. The FastAPI service runs a LangGraph workflow for extraction, validation, optional Tavily research, drafting, and evaluation/revision. Publishing is a separate action and is blocked until a draft is explicitly approved.

## Local setup

1. Use Python 3.14 (pinned in `.python-version`).
2. If `.env` does not exist, copy `.env.example` to `.env`. If it already exists, keep it and add only the missing variables from `.env.example`; do not overwrite it. Never commit `.env`.
3. Set `APP_ACCESS_TOKEN`, `TOKEN_ENCRYPTION_KEY`, and a private `SMARTPOST_UI_PASSWORD` in `.env`.
   - For **local Ollama** (default): keep `LLM_PROVIDER=ollama`, `OLLAMA_BASE_URL=http://localhost:11434`, and `OLLAMA_MODEL=qwen2.5vl:3b` (run `ollama pull qwen2.5vl:3b` once).
   - For **OpenAI**: set `LLM_PROVIDER=openai` and provide `OPENAI_API_KEY`.
4. Create a virtual environment and install dependencies with `python -m venv .venv`, `.venv\\Scripts\\Activate.ps1` (Windows PowerShell), then `pip install -r requirements.txt`.
5. Start the API with `uvicorn app.main:app --reload`.
6. In another terminal, start the interface with `streamlit run frontend/Home.py` and enter your `SMARTPOST_UI_PASSWORD` in the sidebar.

The app uses SQLite for local development. Set `DATABASE_URL` to a managed PostgreSQL URL for deployment. Push this repository to GitHub (excluding `.env`) before deploying through a Render Blueprint. In Render, create a Postgres database first, then deploy the root `render.yaml` Blueprint (which sets `LLM_PROVIDER=openai` for cloud deployment). Render generates the API access and encryption secrets and wires the UI to the API; enter the OpenAI key, database connection string, and a private UI password when prompted. For a lasting database, use a paid Render Postgres plan: Render's free Postgres database expires after 30 days. Free web services can also sleep when idle.

After Render creates `smartpost-api`, copy its `https://...onrender.com` URL. In the API service's Environment settings, add `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET`, and `LINKEDIN_REDIRECT_URI=https://<smartpost-api-url>/auth/linkedin/callback`. Register that exact callback URL in the LinkedIn Developer Portal. Add optional `TAVILY_API_KEY` and `LANGSMITH_API_KEY` there if you want those integrations.

## Required configuration

- `OPENAI_API_KEY`: certificate extraction and post workflow.
- `APP_ACCESS_TOKEN`: private API access token; set a long random value.
- `TOKEN_ENCRYPTION_KEY`: Fernet key used to encrypt LinkedIn access tokens in the database. Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
- `LINKEDIN_CLIENT_ID` and `LINKEDIN_CLIENT_SECRET`: LinkedIn OAuth credentials.
- `PUBLIC_BASE_URL`: deployed HTTPS origin, with no trailing slash.
- `LINKEDIN_REDIRECT_URI`: exact authorized callback. Leave unset until the Render URL exists.

`TAVILY_API_KEY` enables optional context research. `LANGSMITH_API_KEY` enables tracing. Analytics needs LinkedIn's `r_member_postAnalytics` permission in addition to publishing permission; the endpoint reports a clear error if LinkedIn has not granted it.

## Safety and data handling

- Uploaded certificate images are sent to the configured OpenAI endpoint for extraction and are not saved by this app.
- Drafts and OAuth tokens are saved in the configured database; tokens are encrypted at rest.
- All application endpoints other than `/health` require `X-App-Token`.
- A generated draft is never published automatically. `POST /api/drafts/{id}/approve` records an explicit approval; only then can `POST /api/drafts/{id}/publish` publish it.
- The app only creates the requested member post. It does not like, comment, or automate engagement.

## Main endpoints

- `POST /api/drafts` — submit certificate text or an image and generate a draft.
- `GET /api/drafts` / `GET /api/drafts/{id}` — review saved drafts.
- `PATCH /api/drafts/{id}` — edit draft copy before approval.
- `POST /api/drafts/{id}/approve` — explicit human approval.
- `POST /api/drafts/{id}/publish` — publish an approved draft.
- `GET /auth/linkedin` — begin LinkedIn OAuth.
- `GET /api/analytics` — fetch aggregate performance metrics when the permission is available.
- `GET /docs` — interactive API documentation (requires `X-App-Token` for protected calls).

## LinkedIn access

Request `openid`, `profile`, and `w_member_social` for login and personal posting. Add `r_member_postAnalytics` only after Community Management API access is granted. LinkedIn product approval and scopes are controlled in the Developer Portal; enabling a product does not guarantee every permission is provisioned.

## Troubleshooting

- If draft creation returns an OpenAI quota/credit error, add API billing credits or raise the API project's usage limit. A ChatGPT subscription does not by itself provide API credits.
- If LinkedIn authorization returns an invalid-scope error, verify the scope is provisioned for the app and that the callback URL matches exactly.
- If drafts disappear on Render restarts, check that `DATABASE_URL` points to Postgres rather than local SQLite.
