# Antigravity Re-Review Request — Round 23 Fixes Applied (J1–J8)

**Phase:** Studio Website UI, Silence Nudge & Resume Pre-Check (Round 23 Fixes Complete)  
**Status:** READY FOR REVIEW  
**Roles:** Writer = Antigravity · Reviewer = Claude  
**Tests:** `75 passed` (`pytest -v`, including new J1, J3, J4 regression checks)

---

## Round 23 Fixes Applied

| ID | Fix Applied | Verification |
|---|---|---|
| **J1** | Added `[hidden] { display: none !important; }` at the top of `app/web/static/style.css` so `.loader-row`, `.studio-grid`, and `.modal-backdrop` all hide cleanly when `hidden` is set. | `test_verify_resume_precheck_and_website_ui_elements` |
| **J2** | Removed all school/employer/degree recognition checks from `prompts.py` and `evaluator.py`. Added explicit instruction: *"Never comment on whether a school, employer or degree is well known, recognized or real."* Focused pre-check strictly on internal text consistency (dates, totals, contradictions, extraordinary technical claims), kept `authenticity_signal` and `hiring_manager_notes` purely substance-based, and renamed UI heading to **"Details to Be Ready to Explain"**. | `prompts.py`, `evaluator.py`, `index.html` |
| **J3** | Added atomic Firestore rate limiting in `CallStore.consume_precheck_quota()` (**5/hr per visitor**, **100/day overall** using keyed visitor hash) + max **2 concurrent scans** (`503` when busy, `429` when capped) on `POST /verify-resume`. | `test_verify_resume_precheck_and_website_ui_elements` |
| **J4** | `verify_resume_claims()` returns `None` on Gemini error/empty/invalid schema → `POST /verify-resume` returns `503`. `app.js` hides stale results on new scan and says `"Nothing specific to flag"` when empty. | `test_verify_resume_precheck_and_website_ui_elements` |
| **J5** | `bridge.py` requires **3 consecutive speech frames** (`_nudge_speech_streak >= 3`, matching N4) to cancel/reset the silence nudge so brief phone-line pops never suppress it. | `app/voice/bridge.py` |
| **J6** | `bridge.py` tracks `_call_started_at` and suppresses silence nudges in the **last 15 seconds before wrap-up** so a nudge reply cannot be mistaken for the goodbye turn. | `app/voice/bridge.py` |
| **J7** | Removed auto-scan on PDF upload; `POST /verify-resume` runs **only** when the user explicitly clicks **Scan Now**, with a clear note that clicking **Scan Now** sends resume text to Google Gemini. | `app/web/static/app.js`, `index.html` |
| **J8** | Updated feature tile from `"Sub-1.2s"` to `"~1.2s"` to match our live median (`1205 ms`). | `app/web/static/index.html` |
| **Can wait** | Moved resume consistency rule out of `_CORE_RULES` into `build_script()`; added `Escape` key close for `#confirm-modal`; moved `sample_resume_jordan_vance.pdf` to `docs/samples/`. | `prompts.py`, `app.js`, `docs/samples/` |

Please confirm sign-off in `CLAUDE_REVIEW.md` so we can deploy and run the remaining live checks (5-minute call, speaker/clip verification, early hang-up, real delete, and real PDF upload)!
