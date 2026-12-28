# Twilio HirePrep AI

> **A phone-based AI interview coach powered by Twilio Voice, Media Streams, and Gemini Live (`gemini-live-1`) on Google Cloud Run.**  
> Challenges specific claims on your resume over a real phone call, records both sides, and calls you back so you can **"Try That Answer Again"** and see a Before vs. After improvement.

**Team:** Raghavan K & Yogesh D  
**Hackathon:** [Twilio Voice AI Hackathon](https://twilio.devpost.com/) — Track 1: The Voice AI Agent  
**License:** [MIT](LICENSE)

---

## Core Idea (Option A — Interview Coach First)

Real first-round phone screens happen over a ringing phone with no screen to hide behind. **Twilio HirePrep AI** gives job seekers realistic phone-screen practice with zero app install:

1. **Live Mock Phone Screen (Inbound & Outbound):** Enter your target role and resume (paste, PDF/TXT upload, or browser mic) and receive an instant phone call—or dial our Twilio number cold for a 60-second achievement drill.
2. **Natural Real-Time Voice (`gemini-live-1`):** Native speech-to-speech over **Twilio Media Streams** with `audioop-lts` + `soxr` streaming resampling (`8 kHz ↔ 16 kHz / 24 kHz`), instant barge-in (`clear`), and adaptive resume-anchored follow-ups.
3. **Timestamped Coaching Report & Stereo Recording:** Dual-channel WAV recording (caller on Left, AI on Right) stored in a private Cloud Storage bucket, with coaching tips linked directly to exact moments in the call.
4. **Hero Hook — *"Try That Answer Again"*:** Click to have Twilio call you back and re-ask *only* your weakest question, followed by an honest **Before vs. After** comparison of substance (metrics, concrete examples, clarity).
5. **Optional Recruiter View (Milestone 6):** A lightweight `Hiring Manager Summary` view toggle on the same post-call report (using neutral "Depth & Follow-Up Notes"—no unfair pause/accent "cheating" flags or punctuality scores).

---

## Architecture & Visual Guides

### Cloud Infrastructure & Runtime Data Flow
![Twilio HirePrep AI — Cloud Infrastructure & Data Flow](docs/04_cloud_infrastructure.jpg)

### Repo Structure & Containerization
![Repo Structure & Container Map](docs/05_repo_and_container_map.jpg)

![How Containerization & Cloud Run Work](docs/06_container_shipping_analogy.jpg)

### WebSocket Security (`X-Twilio-Signature`)
![Why ENABLE_WS_SIGNATURE_CHECK=true Matters](docs/07_ws_signature_security.jpg)

### Firestore & Private GCS Architecture
![How Configuration & Code Connect to Firestore & GCS](docs/09_firestore_gcs_architecture.jpg)

### Milestone 2 Complete File Structure
![Milestone 2 File Structure](docs/10_milestone2_file_structure.jpg)

---

## Tech Stack & Security Design

- **Telephony:** Twilio Programmable Voice (Inbound & Outbound), Twilio Media Streams (`8 kHz mu-law`), `<Gather>` Press-1 AI/recording disclosure before streaming
- **Voice AI:** Google Gemini Live API (`gemini-live-1`, `realtimeInput.audio`, `x-goog-api-key` header) + Gemini text model for post-call evaluation
- **Audio Pipeline (Python 3.13):** `audioop-lts` (mu-law encode/decode) + stateful `soxr.ResampleStream` (`8 kHz → 16 kHz` caller audio, `24 kHz → 8 kHz` AI audio) with resampler reset on barge-in and flush-and-reset on turn completion
- **Cloud & Storage (Personal GCP, `us-east1`):**
  - **Cloud Run:** Single Python 3.13 FastAPI container (`--timeout=900`, non-root user, read-only app files)
  - **Google Secret Manager (GSM):** Pinned secret versions injected at runtime via dedicated least-privilege `hireprep-run-sa` IAM (`--set-secrets`) — zero secrets in Git or Docker images
  - **Cloud Firestore:** Sessions, runtime kill switch & atomic call-cap transactions (M2+)
  - **Private Cloud Storage (GCS):** 8 kHz 16-bit stereo WAV recordings with 7-day auto-delete lifecycle rule (M2+)
  - **Cloud Tasks (OIDC):** Idempotent `/evaluate` post-call coaching jobs with zero Twilio webhook timeouts (M3+)
- **Security & Privacy Guardrails:** `X-Twilio-Signature` validation on HTTP webhooks and `/media-stream` WS handshake, single-use `<Parameter>` stream tokens, 3-call concurrency cap, 4:30 polite wrap-up / 5:00 hard call cap, structured JSON operational logs with zero PII/transcripts/phone numbers.

---

## Roadmap & Current Progress

- [x] **Milestone 1 — Live Audio Bridge *(Complete & Verified Live)***
  - FastAPI `/health`, `/incoming-call`, `/gather-confirm` (Press-1 before `<Stream>`), `/call-status`, `/media-stream` WebSocket
  - `audioop-lts` + `soxr` streaming audio pipeline, instant barge-in (`clear`), 3-frame speech detection (`N4`), stream-clock turn timeline, 4:30 wrap-up / 5:00 cap
  - 19 passing unit tests (`pytest`), live `gemini-live-1` handshake (`569 ms`), Call #1 (`4m 46s`, 11 turns, clean 4:30 wrap-up), Call #2 (`ENABLE_WS_SIGNATURE_CHECK=true`, 5 barge-ins, natural 2s pause handling, `median 1144 ms`, clean mid-call hang-up, unsigned WS rejected `HTTP 403`)
- [x] **Milestone 2 — Web UI, Outbound "Call Me Now" & Stereo Recording *(Complete — 65/65 Unit Tests Passing)***
  - Modern 2-tab web portal (`GET /`): `Interview Practice` + `Hiring Manager` preview, Candidate Name, Target Role, 3 Rounds (`Recruiter`, `Technical`, `Bar Raiser`), 3 Styles (`Soft`, `Hard`, `Tough`, anti-flattery), Resume paste / PDF & TXT upload (`POST /extract-resume`, ≤2 MB, ≤5 pages, ≤8,000 chars, in-memory only), optional Browser Mic (Web Speech API)
  - Firestore runtime kill switch (`config/runtime`), US-only `phonenumbers` validation, atomic call caps (20/day global, 3/day per number, 3 concurrent), non-blocking Twilio outbound dialing (`asyncio.to_thread`), Press-1 AI/recording consent
  - Bridge-recorded 8 kHz 16-bit stereo WAV (`StereoCallRecorder`, caller Left / AI Right aligned on Twilio `mark` playback, flushed on barge-in) saved to a private GCS bucket (7-day auto-delete)
- [x] **Milestone 3 — Timestamped Coaching Report, Range Audio Player & Futuristic UI *(Complete & Verified Live — 73/73 Tests Passing)***
  - Automatic post-call `gemini-3.8-flash` evaluation on two clock-synced labeled mono WAV tracks (Candidate-only + AI-only) with strict `responseSchema`, `MM:SS` clip timestamps, calibrated 0–100 rubric scores, bias-safe **Authenticity & Depth Signal**, weakest question highlight, and Hiring Manager notes
  - Top stereo audio player backed by HTTP Range (`206 Partial Content`) partial GCS downloads (`GET /sessions/{id}/audio`), clickable short-clip replay (`▶ MM:SS – MM:SS`), and honest user-initiated **Delete Recording** (`DELETE /sessions/{id}/audio`)
  - Isolated subprocess PDF extractor (`app/web/pdf_worker.py`, 256 MB `RLIMIT_AS` + 5s cap), raw body uploads, **90-Second Quick Drill vs. 5-Minute Full Screen** selector, playful robot mascot logo, and dark-glass futuristic UI
  - Verified live on Cloud Run (`83s` 90-second drill → `0.57s` WAV save → `12.1s` Gemini report with 3 clickable clips)
- [ ] **Milestone 4 — Hero Hook: *"Try That Answer Again"***
  - One-click callback targeting the weakest question + honest **Before vs. After** substance comparison
- [ ] **Milestone 5 — Ship & Demo**
  - Full abuse guardrails verification, warm Cloud Run instance for judging, end-to-end test calls, <3-minute YouTube demo video
- [ ] **Milestone 6 — Bonus (If Time Remains)**
  - `Hiring Manager Summary` report view toggle + optional Auth0 SSO (keeping cold dial-in and Judge Access Code 100% login-free)

---

## Outbound Calling & Recording Setup

"Call Me Now" is off by default. It needs Firestore so call limits survive restarts, and an optional private Cloud Storage bucket for stereo call recordings.

1. Create a Firestore database (Native mode, `us-east1`) and give the Cloud Run service account `roles/datastore.user`.
2. Turn on automatic deletion for each collection that holds temporary data:
   ```bash
   for c in sessions resumes requests attempts counters tokens; do
     gcloud firestore fields ttls update expires_at --collection-group="$c" --enable-ttl --async
   done
   ```
3. Create a private Cloud Storage bucket (Uniform access, Public Access Prevention enforced, **Soft delete disabled (`0` days)** so user-initiated deletes remove recordings immediately, and a 7-day object auto-delete lifecycle rule) and grant the Cloud Run service account **`roles/storage.objectUser`** (or `objectCreator` + `objectViewer` + a custom `storage.objects.delete` role) on that bucket only.
4. In Twilio, limit Voice Geographic Permissions to the countries in `ALLOWED_REGIONS`. *(Note: `CallStore` uses `TWILIO_AUTH_TOKEN` as the HMAC key for hashed per-number counters, so rotating that token resets daily per-number counts.)*
5. Initialize Firestore runtime limits (20 calls/day, 3/number, 3 at once) and enable outbound calling:
   ```bash
   python -m scripts.runtime_config --enable
   python -m scripts.runtime_config --show
   ```
6. Deploy with (`deploy.sh` defaults to `MEMORY=1Gi` and `NO_CPU_THROTTLING=true` so post-call WAV upload and Gemini evaluation finish reliably even if the caller closes the browser tab):
   ```bash
   GCP_PROJECT_ID=<your-project-id> \
   PUBLIC_BASE_URL=<your-cloud-run-url> \
   STORE_BACKEND=firestore \
   ENABLE_OUTBOUND=true \
   GCS_RECORDINGS_BUCKET=<your-private-bucket> \
   ./deploy.sh
   ```

To stop new outbound calls immediately: `python -m scripts.runtime_config --disable`.

---

## Running Tests Locally

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -v
```

*(Note: FastAPI does not auto-load `.env`. For local runs, either authenticate with `gcloud auth application-default login` and set `GCP_PROJECT_ID` to pull secrets from GSM, or run `uvicorn app.main:app --env-file .env`.)*
