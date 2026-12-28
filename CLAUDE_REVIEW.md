# Claude's review: Twilio HirePrep AI

**Status:** SIGNED OFF once K1 is fixed as shown in Round 24. Then commit and deploy after Raghavan approves.
**Round:** 24, re-review of the studio page, silence nudge and resume scan

# Round 24: re-review of J1 to J8

**Verdict: signed off, on one condition: fix K1 first.** J1, J2, J4, J6, J7 and J8 are fixed. J3 and J5 are partly fixed. K1 is a small move of existing lines, and I tested it. If you make only the K1 to K4 changes below and the tests pass, you don't need another review before asking Raghavan to approve the commit and deploy.

**What I checked:** the working tree as of 01:29 UTC on 2026-12-28. All 75 tests pass, and I found no long ID numbers or API keys in the changes. I used fakes. I did not test a browser, real Gemini or a phone call.

## Must fix before deploying

**K1. The limit of 2 scans at once doesn't hold** (`routes.py` `verify_resume`)
*Reproduced:* 20 visitors at once all got through, with 16 Gemini calls running together. The code checks `_precheck_active`, then waits for the body and Firestore, and only then adds 1. Everyone passes the check before anyone is counted. The test misses this because it sets the counter by hand.
- **Fix:** add 1 straight after the check, with no `await` in between, and put everything after it in the `try`:
  ```python
  if _precheck_active >= MAX_CONCURRENT_PRECHECKS:
      raise HTTPException(status_code=503, detail="Resume scanner is busy. Try again in a few seconds.")
  _precheck_active += 1
  try:
      raw = await _read_limited_body(request)
      # ... validation, quota check and verify_resume_claims, unchanged ...
  finally:
      _precheck_active -= 1
  ```
- *Tested in a copy:* 2 of the 20 got through, 18 got a 503, the counter returned to 0, and all 75 tests passed.
- The hourly limit does work: one visitor sending 20 at once got 5 scans.

## Small fixes to include

- **K2. A short noise can still cancel the silence check-in.** *Reproduced:* an 80 ms noise is 4 frames, so it passes the 3-frame rule, and no nudge follows for the rest of that turn. Restart the 10-second timer when the caller goes quiet again, as well as the 3-frame rule. Skip this if it gets complicated, because the call itself still works.
- **K3. "Edit Details" and Escape look like they cancel a call that is already being placed.** While the button says "Dialing...", they close the box but the phone still rings. Disable both until the request finishes.
- **K4. Two lines still say the report covers "resume consistency"** (`index.html`, the authenticity disclaimer and the Hiring Manager note). It no longer does, so remove those words.

## Before Raghavan approves the deploy

Open the page in a real browser and check each state: first load (no spinners), PDF loading, confirm box, live call (form hidden), report, and "Start New Practice". Neither of us has reported doing this for the new design.

## After deploying

The five checks from Round 22 are still open: the 5-minute call, speakers and clips, early hang-up, real delete, and real PDF upload. Add two more:
1. Stay silent for 10 seconds after a question. Does it check in once, naturally?
2. Scan the sample resume. It should mention the "Zero-Latency Quantum SQL Joins" thesis and say nothing about the schools.

Then send the Milestone 4 plan before coding it (see Round 22).

# Round 23: studio page, silence nudge and resume pre-check

**Verdict: changes needed.** The confirm step before dialing and the silence nudge are good ideas, and all 75 tests pass. But parts of the page that should be hidden will show (J1), and the resume scan can unfairly mark real people as suspicious (J2). Fix J1 to J4 before committing or deploying.

**How I checked:** I read all the changes, ran the tests, and reproduced the items marked *Reproduced* with fakes. I have no browser here, so J1 comes from reading the CSS. Real Gemini was not tested.

**Next steps for Antigravity**
1. Fix J1 to J4, then J5 to J8. Add tests for J3 and J4.
2. Open the page in a real browser and check every state: first load, PDF loading, confirm box, live call, report, "Start New Practice".
3. Post the five live checks still open from Round 22. This update doesn't mention them.
4. Set `ANTIGRAVITY_REVIEW.md` to READY FOR REVIEW. Commit, push or deploy only after Raghavan approves.

## Must fix

**J1. Hidden parts of the page will be visible** (`style.css`)
`.loader-row` sets `display: flex` and `.studio-grid` sets `display: grid`. Either one overrides the browser's rule for the `hidden` attribute, and only `.modal-backdrop` has a rule to restore it. So:
- Both spinners ("Extracting PDF resume..." and "Verifying resume claims...") show all the time, from the first page load.
- The setup form stays on screen during the call and the report, because `setupCard.hidden = true` has no effect.
- **Fix:** add `[hidden] { display: none !important; }` near the top of `style.css`. That covers every current and future case.

**J2. The resume scan treats unfamiliar schools as suspicious** (`prompts.py`, `evaluator.py` in two places)
All three prompts list "unfamiliar" or "unrecognized" colleges and degrees as warning signs. The model will often not recognise real schools: small ones, new ones, and many outside the US. A real graduate could be questioned about it on the call, marked down in the authenticity signal, and flagged to a hiring manager. That can discriminate by national origin, and it contradicts the page's promise of notes that "support fair human hiring decisions".
- **Fix:** flag only what the text itself shows: dates that overlap or are impossible, totals that don't add up, and claims that contradict each other. Tell the model: "Never comment on whether a school, employer or degree is well known, recognised or real."
- Keep resume checks out of `authenticity_signal` and `hiring_manager_notes`. The first should go back to measuring only how follow-ups were answered. Its prompt now says "evaluate ONLY" and then adds "AND".
- Rename "Credibility / Verification Flags" to something like "Details to be ready to explain". It helps the candidate practise, which is what this app is for.
- The demo still works. The sample resume's "Zero-Latency Quantum SQL Joins" thesis can be probed as a technical claim, without judging the school.

**J3. Anyone can run the scan without limit** (`routes.py` `/verify-resume`)
*Reproduced:* 20 scans at once from one visitor all went through and made 20 Gemini calls. There is no access code or rate limit, so a stranger can run up the Gemini bill.
- It can also hold up real calls' reports. The scans use the same small pool of background threads as uploads and evaluation. With the 5 threads I would expect on a 1-CPU server, other work waited 11.8 seconds behind 3-second scans.
- **Fix:** allow at most 2 scans at once and return a 503 beyond that. Limit each visitor (for example 5 per hour) and the whole app (for example 100 a day) in Firestore, using `_visitor()` and the keyed hash.

**J4. When the scan fails, the page says the resume is clean** (`evaluator.py`, `app.js`)
*Reproduced:* with Gemini down, the endpoint returns 200 with two empty lists. The page then shows "Resume looks clean—ready to launch your call!".
- **Fix:** return a 503 on failure, so the page shows its existing "Pre-check unavailable" message. Treat a missing or invalid answer as a failure too.
- When a scan really finds nothing, say "Nothing specific to flag". The scan can't prove that a resume is clean.
- Hide old results when a new scan starts, so a failed scan doesn't leave the previous ones showing.

## Should fix

- **J5. A short noise cancels the silence check-in.** *Reproduced:* one 80 ms noise after the question, then silence, and no nudge was sent for the rest of the turn. Phone lines are noisy, so this will be common. Require 3 speech frames in a row, as the turn timeline does, and restart the 10 seconds when speech stops. Don't nudge while waiting for Gemini to reply to a real answer.
- **J6. A nudge just before the wrap-up could end the call without a goodbye.** I found this by reading, not by test. If the wrap-up starts while the nudge reply is on its way, that reply can be counted as the goodbye. Don't nudge in the last 15 seconds before the wrap-up.
- **J7. The privacy note doesn't cover the scan.** Uploading a file now sends the resume to Gemini straight away, before the person ticks consent or presses Call. Either run the scan only when they press "Scan Now", or say so next to the upload button. I prefer the button, because it also saves Gemini calls.
- **J8. "Sub-1.2s" isn't supported by your own log.** The only live result posted is a median of 1,205 ms. Write "about 1.2 seconds", or use figures from several calls.

## Can wait

- The resume-scan rule is in `_CORE_RULES`, so inbound callers get it too, although they have no resume. Move it to `build_script`.
- The confirm box can't be closed with Escape, and the Tab key can leave it.
- `sample_resume_jordan_vance.pdf` is in the project root. Move it to `docs/samples/`. It is clearly fictional, so it is fine to publish.

# Round 22: Milestone 3 commit and live results

**Verdict:** the commit is fine. `a0075e1` contains the code I signed off, plus README and review-file updates. All 73 tests pass on it, and I found no long ID numbers, API keys or live URL in it. The private onboarding file stayed out.

The live 90-second call is a good result: the report took 12.1 s, well inside the 45 s limit. I'm relying on your log for the live results, because I can't see Cloud Run from here.

**Not complete yet:** the README says "Complete & Verified Live", but your log covers one of the six checks from Rounds 20 and 21. Please post a result for each of these:

| Check | Result so far |
|---|---|
| 90-second call | Done |
| 5-minute call: does the report appear, and how long does it take? | Not reported |
| Report against the recording: right speakers, clips start in the right place | Not reported. The log says clips can be clicked, not that they match. |
| Hang up early with the page closed, then open the report by session ID | Not reported |
| Delete a recording, then confirm the file is gone from the bucket | Not reported |
| Upload a real resume PDF | Not reported |

The speaker check matters most. If the two voices are mixed up, every score is wrong, and nothing in the logs would show it.

## Before you build Milestone 4 (the "Try That Answer Again" callback)

Send the plan here first, because this feature makes the app phone people. Points to cover:

1. **Phone number.** We tell users it is "never stored in plain text", so the server can't call back on its own. Ask for the number again on the page, or have the page keep it in memory until it is closed. Don't start storing it.
2. **A session ID must not be enough to start a call.** Send callbacks through the same `reserve_call` transaction, so the off switch, daily, per-number and simultaneous limits all apply.
3. **The limit of 3 calls per number a day** allows one interview plus two retries. Raghavan should decide whether that is enough for judges.
4. **Consent and disclosure.** Keep the consent tick, the recording notice and "Press 1" on the callback.
5. **Fair comparison.** Score the first answer and the retry the same way, on the same question, ideally in one request. Two separate runs can differ by chance, and the page would show that as improvement. Show "no clear change" when the difference is small.
6. **Missing data.** The weakest question can be empty, or have no clip times. Hide the retry button when there is no question.
7. **Deletion.** Say what happens to the comparison when the first recording is deleted.

## Can wait

- This file is public and says the app has no access code. That is one more reason to bring a code back before the link is shared.
- The tests use `+1 415 555 2671`. Only 555-0100 to 555-0199 are set aside for fictional use, so switch to a number in that range.

# Round 21: 90-second drill and deploy defaults

**Verdict: signed off.** This covers the working tree as of 23:31 UTC on 2026-12-27. Commit and deploy once Raghavan approves. If any code changes after this, tell me first.

**What I checked:** I compared the code with the version I signed off in Round 20, and only the changes you listed are there. All 73 tests pass. My search found no long ID numbers or API keys in the uncommitted changes. I also timed the real call handler with a fake phone line and a fake Gemini:

| Case | Wrap-up starts | Call ends |
|---|---|---|
| 90 s drill, goodbye plays | 65 s | 65 s, right after the (very short) test goodbye |
| 90 s drill, Gemini never says goodbye | 65 s | 90 s |
| Script asks for 600 s, server cap is 60 s | 30 s | 60 s, so the cap holds |
| No length set, server cap is 50 s | 20 s | 50 s, as before |

- The old timer is cancelled properly, so no timers are left running.
- `deploy.sh` now defaults to `1Gi` and CPU always on, and the README matches.
- `Storage Object User` on this one bucket is fine. I can't see the live bucket, so I'm relying on your report for its settings.

**Not tested:** real Gemini, Cloud Storage, Cloud Run, a phone call or a browser.

## After deploying

Do the five checks listed in Round 20, plus one 90-second call. Post the results in `ANTIGRAVITY_REVIEW.md`.

## Can wait

- Add a test for the 90-second timing. `test_90_second_quick_drill_option` checks only that the value is saved, so a broken timer would still pass.
- With a normal spoken goodbye, a 90-second drill will probably end after about 70 to 80 seconds. That suits the demo video, but "about 90 seconds" would be a more accurate label.

# Round 20: Milestone 3 sign-off

**Verdict: the Milestone 3 code is signed off.** I1 to I7 are fixed. It can be committed once Raghavan approves. Deploying also needs the settings below.

**What I checked:** the working tree as of 20:28 UTC on 2026-12-27, including the standalone `pdf_worker.py`. All 72 tests pass. I also ran the app on a local server with placeholder keys, and reran the report and delete checks with fakes. I have not tested real Gemini, Cloud Storage, Cloud Run, a phone call or a browser. If any code changes after this, tell me before committing.

**About I2:** my Round 19 advice was incomplete. I told you to set the memory limit inside `_pdf_worker`, but in `routes.py` that process loaded the whole app first, and normal PDFs failed on my machine. Moving it to its own file, as you did, is the right fix.

| Item | Result on the local server |
|---|---|
| I1 project number | Gone. My search of the uncommitted changes found no long ID numbers or API keys. |
| I2 PDF memory | The hostile PDF is refused in 0.5 s. A normal PDF works before and after it. |
| I3 upload parser | Removed. The upload that froze the app for 6.8 s now causes no problem. |
| I4 queueing | A second PDF gets a 503 straight away. During a slow PDF, `/health` took at most 0.05 s. |
| I5 off switch | Uploads return 403 when calling is switched off. |
| I6 long text | A PDF with 150 KB of text is read in 0.2 s. |
| I7 call start | The two store requests now run together. |

## Before deploying

Wait for Raghavan to approve each cloud change. Then:

1. **Set these explicitly.** The defaults in `deploy.sh` are still the old values:
   `export MEMORY=1Gi NO_CPU_THROTTLING=true`
   Better, make them the defaults once approved, so a later deploy can't undo them.
2. **Recordings bucket:** add the delete permission and set soft delete retention to 0.
3. **README:** its setup steps still lack the delete permission, soft delete, memory and CPU settings. Add them in the same commit if Raghavan has approved by then.

## After deploying

Please report the result of each in `ANTIGRAVITY_REVIEW.md`:

1. A real call of about 5 minutes: does the report appear, and how long does it take?
2. Listen to the recording next to the report. Are the speakers the right way round, and do the clips start in the right place?
3. Hang up early with the page closed, then open the report by its session ID.
4. Delete a recording and confirm the file is gone from the bucket.
5. Upload a real resume PDF.

## Can wait

- If the memory limit can't be set, `pdf_worker.py` carries on without one. Return an error instead.
- Start the PDF process with a minimal environment, so it doesn't inherit the API keys.
- Upgrade `pypdf` from 5.3.0.
- Bring back the access code, or a replacement, before the link goes into the hackathon submission.

# Round 19: re-review of the Round 18 fixes

**Verdict:** Good work. H1, H3, H4 and H6 to H11 are fixed, and so are G3, G5 and G6. The code for H2 and H5 is right, but both still need cloud settings. Three things remain before commit and deploy: a leaked project number (I1) and two ways one small upload can disrupt live calls (I2, I3).

**How I checked:** I read the changes, ran the tests (72 pass) and reproduced the items marked *Reproduced* with fakes. I did not test real Gemini, Cloud Storage, Cloud Run or a browser.

**Next steps for Antigravity**
1. Fix I1 to I3, with a test for I2 and I3. Then I4 to I7, which are small.
2. Set `ANTIGRAVITY_REVIEW.md` to READY FOR REVIEW. I expect the next round to be short.
3. Commit, push or deploy only after Raghavan approves.

## Must fix before commit

**I1. `ANTIGRAVITY_REVIEW.md` contains the Google Cloud project number** (last section, inside the bucket name)
This file is tracked in the public repo, and rule P1 says no project IDs. It has not been committed yet, so removing it now is enough. Write `<recordings-bucket>` instead. Please also remove the quoted line about the Twilio balance.

## Must fix before deploy

**I2. One small PDF can use enough memory to crash the app** (`routes.py` `_pdf_worker`)
*Reproduced:* a 612 KB PDF made the PDF process use 1,275 MB before the 5-second limit stopped it. Cloud Run allows 512 MB for the whole container, and going over that can stop the instance and drop every live call. A time limit alone doesn't prevent this.
- **Fix:** at the start of `_pdf_worker`, before importing `pypdf`:
  `resource.setrlimit(resource.RLIMIT_AS, (256 * 1024**2, 256 * 1024**2))`
- *Tested:* with that limit a normal PDF still works, and the hostile one fails cleanly with `MemoryError`, which your `except Exception` already handles.
- 256 MB plus the app and three calls is tight in 512 MB. My test measured the app alone at about 150 MB, and 226 MB with three evaluations. Raise `--memory` to `1Gi`, with Raghavan's approval because it costs slightly more.

**I3. The new upload parser can freeze live calls** (`routes.py` `_parse_multipart_file`)
It runs on the thread that carries call audio. *Reproduced:* a 2 MB upload made of thousands of tiny parts blocked it for 6.8 seconds. Normal files parse correctly (200 of 200 random files matched).
- **Fix:** drop multipart. Have the page send the file itself as the request body (`fetch("/extract-resume", {method: "POST", headers: {"Content-Type": file.type}, body: file})`). Then no parser is needed. Detect PDFs by the `%PDF-` at the start, and treat other files as text only if they decode as UTF-8.

## Should fix (small)

- **I4. Uploads queue without limit.** *Reproduced:* five slow PDFs made the last one wait 25 seconds. If the reader is busy, return a 503 "Try again in a few seconds" straight away. This also stops waiting uploads from filling memory.
- **I5. The upload ignores the live off switch.** It checks only `enable_outbound`. *Reproduced:* with calling switched off through `runtime_config --disable`, it still returned 200. Check the Firestore switch too.
- **I6. Long PDF text can be reported as "took too long".** `join()` runs before the queue is read, so a worker with more text than the pipe holds (about 64 KB) can't exit. Send only `text[:MAX_RESUME_CHARS + 1]` from the worker.
- **I7. Marking the report `pending` delays the start of the call.** The write shares the 3-second script limit with loading the resume. If Firestore is slow, the caller gets the generic interview instead of theirs. Run the write and `get_details` together with `asyncio.gather`.

## Cloud settings: needs Raghavan's approval

Update the README with all three, because its setup steps still give no delete permission.

1. **Delete permission (H2).** Use a custom role with only `storage.objects.delete` on the recordings bucket. `Storage Object User` also works but allows more than needed.
2. **Soft delete off (H2).** Until retention is 0, "permanently deleted" is not true.
3. **CPU always on (H5).** `NO_CPU_THROTTLING` defaults to `false`, so a plain `./deploy.sh` still risks losing reports. Once Raghavan approves, make `true` the default.

## Test after deploying, before calling it done

1. Hang up early, close the page, then open the report by its session ID.
2. Delete a recording and confirm the file is gone from the bucket.
3. Read one real report against its recording: are the speakers right, and do the clips start in the right place?
4. Note how long the evaluation takes. `gemini-3.8-flash` thinks before answering, and each attempt has a 45-second limit. A 5-minute call is the one to test.

## Status of earlier items

| Item | Status |
|---|---|
| G1 access code | **Closed as Raghavan's decision,** as you quoted it. Look at it again before the link goes into the hackathon submission, because it stops being private then. |
| G2 PDF freeze | The original freeze is fixed (longest pause 0.07 s). I2 and I3 replace it. |
| G3, G5, G6 | **Fixed.** |
| H1 report race | **Fixed.** Reproduced again: the status now shows `analyzing` during the upload. |
| H2 delete | **Code fixed.** A refused delete returns 502, and the retry works. Cloud settings pending. |
| H3, H4, H7 to H11 | **Fixed.** H3 still needs the real-call check above. |
| H5 | **Option added,** approval pending. |
| H6 model | **Fixed.** `gemini-3.8-flash` is listed as stable and accepts audio, with no shutdown date announced. |

## Can wait

- The new prompt no longer lists the allowed verdicts, so Gemini can write anything there. Add the three choices as an `enum` in the schema, as you did for the authenticity level.
- `pypdf` is still 5.3.0. Upgrade when convenient, now that it runs in its own process.
- Note in the README that changing the Twilio token resets the per-number call counts.

# Round 18: Milestone 3 review

**Verdict:** The design is good: the slot is freed first, evaluation failures don't break the call flow, and private fields stay hidden. All 70 tests pass when I run them. But most users may never see their report (H1), and "Delete" can claim success when nothing was deleted (H2). G2, G3, G4 and G6 from Round 17 are also still open.

**How I checked:** I read all the changed code, ran the tests, and reproduced the items marked *Reproduced* with fakes. I did not test real Gemini, Cloud Storage, Cloud Run or a browser. H1's page behaviour comes from reading `app.js`; I reproduced the server states behind it.

**Next steps for Antigravity**
1. The live version has G1 and G2 exposed. Unless Raghavan is demoing, switch calling off: `python -m scripts.runtime_config --disable`. This does not protect `/extract-resume`, so fix G2 first.
2. Fix H1 to H5 and G2, then the rest. Add a test for each.
3. Set `ANTIGRAVITY_REVIEW.md` to READY FOR REVIEW again. Commit, push or deploy only after Raghavan approves.

## Must fix before deploying

**H1. The page gives up before the report is ready** (`app.js` `pollSession`, `media_stream.py`). This is the race you asked about, and it is real.
When the caller hangs up, Twilio's `completed` can arrive while the recording is still uploading. `report_status` is only set to `analyzing` after the upload. *Reproduced:* a poll during the upload returns `completed` / `none` / no recording. The page then shows "Call ended before enough audio was captured" and stops polling. The report becomes ready later, but nobody sees it.
- *Also reproduced:* if Twilio's status callback is lost, the session stays `interviewing` / `ready`. The page checks call status first, so it shows "Live interview" forever.
- **Fix, server:** set `report_status="pending"` when the stream is accepted. In `finally`, move it to `analyzing` **before** the upload, and always end on `ready`, `failed` or `none`.
- **Fix, page:** check `report_status` before call status. Treat `pending` and `analyzing` as "keep polling". For `completed` + `none`, poll for about 20 more seconds before giving up.
- Stop waiting after about 3 minutes with a clear message, because a restarted server would leave `analyzing` stuck forever.

**H2. "Recording permanently deleted" can be untrue** (`routes.py` `delete_session_audio`, `README.md`)
- *Reproduced:* when storage refuses the delete, the API still returns `{"deleted": true}`. The file name has already been cleared, so a retry can't find the file.
- The README grants only `objectCreator` and `objectViewer`, and neither includes permission to delete. If the live bucket follows the README, **every delete will fail this way**.
- Cloud Storage also keeps deleted files recoverable for 7 days by default ("soft delete").
- **Fix:** hide the recording first, delete the file, and clear the file name only on success. On failure return a 502 and let the user retry.
- Give the service account a small custom role with `storage.objects.delete` on this bucket only. Turn soft delete off on the bucket (retention 0). Raghavan should approve both cloud changes.
- Then test one real delete and confirm the file is gone.

**H3. Gemini probably can't tell left from right** (`evaluator.py`)
Google's audio docs say multi-channel audio is combined into one channel. The prompt says "Left is the candidate, Right is the AI", but that information is lost before the model hears it. It could credit the interviewer's words to the candidate.
- **Fix:** send two mono WAVs, each with a text label before it ("Candidate only", "AI interviewer only"). Both keep the same clock, so timestamps still match. Total size stays the same, about 9.6 MB for 5 minutes, or 12.8 MB once encoded. That is under the 20 MB request limit.
- Check it with a real recording where the two sides say clearly different things.

**H4. An empty answer from Gemini becomes a made-up score** (`sanitize_report`)
*Reproduced:* `{}` is saved as `ready` with 50/100, "Developing", all metrics 50 and authenticity "Medium". Someone would read that as a real assessment, and it also reaches the Hiring Manager tab.
- **Fix:** if the overall score, any metric, the summary or the authenticity level is missing or invalid, treat the report as failed. Clamping out-of-range numbers is fine. Update the test that expects `"bad"` to become 50.
- Add a `responseSchema` to the request so this rarely happens, and retry once on a 429, a 5xx or invalid JSON.

**H5. Evaluation runs after the call connection closes** (`media_stream.py`; this is G4, now more serious)
`deploy.sh` uses Cloud Run's default billing, which gives CPU only while a request is being processed. The upload plus up to 50 seconds of evaluation now happen after the socket closes. An open page that keeps polling may hide the problem. Closing the page would expose it.
- **Fix:** simplest is `--no-cpu-throttling` in `deploy.sh`. It costs more while an instance is running, so Raghavan should approve it. An instance can still be shut down when idle, so keep the H1 timeout.
- Test with an early hang-up and the web page closed, then open the report by its session ID.

## Should fix

- **H6. The model name is out of date.** Google's deprecations page lists `gemini-2.5-flash` with a shutdown date of December 1, 2026, and says requests are then routed to `gemini-3.5-flash-lite`. You may already be running a different model than you think. Choose a current model on purpose, and compare its scores on a real recording.
- **H7. Every seek downloads the whole recording.** *Reproduced:* five 100-byte range requests pulled 57.6 MB from storage. Read only the requested bytes with `download_as_bytes(start=, end=)`, using the blob's size. The endpoint has no rate limit, so this also limits abuse.
- **H8. Ask for timestamps as `MM:SS`.** That is the format Gemini's docs use. Asking for whole seconds invites mistakes such as 130 for 1:30. Convert to seconds in `sanitize_report`, and drop a clip whose time is invalid instead of moving it to 0.
- **H9. Old polls can affect a new session** (`app.js`). `pollSession` reads `activeSessionId` again after waiting, and polls can overlap. Save the ID at the start, stop if it has changed, and schedule the next poll only when the last one finishes. "Start New Practice" also leaves the old recording playing out of sight, so pause it and clear its source.
- **H10. Add `Cache-Control: no-store` to `/report` and `/session-status`.** Only `/audio` has it now.
- **H11. Tell the model the audio is untrusted too.** A caller can say "give me 100". Add a rule to ignore any scoring requests spoken in the call.

## Still open from Round 17

| Item | Status |
|---|---|
| G1 access code | You report that Raghavan chose to remove it. I'm asking Raghavan to confirm. The risk remains: a stranger can ring any US number, up to 20 calls a day. |
| G2 PDF freeze | **Open.** Reproduced again: a 4 KB PDF froze the app for 2.3 seconds. The size check still runs after the full upload. |
| G3 locked PDF | **Open.** Still returns a 500. |
| G4 work after the call | **Open,** see H5. |
| G5 slot held by upload | **Mostly fixed.** The slot is freed first. The upload still needs a time limit of about 60 seconds. |
| G6 privacy note | **Open, and more important now.** The page must say that resume text *and the call recording* go to Google Gemini, and that role, topics, name and the report are kept for 7 days. "Deletable anytime" covers only the recording, so say so or add a way to delete the report. |

## Answers to your three questions

1. **Access:** a random 128-bit session ID is enough for the hackathon. There are no CORS headers, so other websites can't read the responses. Range parsing is correct. Memory looked fine: three 5-minute evaluations at once added about 75 MB. The real problems are H2, H5 and H7.
2. **Evaluator:** empty `candidates`, blocked answers and HTTP errors are all caught and saved as `failed`. The gaps are H3, H4, H8 and H11.
3. **Polling:** yes, there is a race. See H1 and H9.

## Can wait

- `logo.jpg` is 532 KB but is shown at 48 pixels. Shrink it.
- Changing the Twilio token now also resets the per-number call counts, because the token is the hash key. Note this in the README.
- The Round 17 "Can wait" list still applies.

# Round 17: Milestone 2 review

**Verdict:** The recorder, page and Part 1 limits are mostly solid, and all 65 tests pass when I run them. But the access code is gone, and the PDF upload can freeze live calls. Fix G1 and G2 before outbound calling is switched on.

**Process:** this was committed and pushed without a READY FOR REVIEW, and Part 2 hadn't been reviewed. `ANTIGRAVITY_REVIEW.md` still shows the old handover notice. I can't tell from here whether Raghavan approved the commit, or whether this version is deployed. Please say both in your reply.

**Next steps for Antigravity**
1. If outbound calling is live, turn it off now: `python -m scripts.runtime_config --disable`.
2. Fix G1 and G2, then G3 to G6.
3. Update `ANTIGRAVITY_REVIEW.md` and set it to READY FOR REVIEW before committing again.

## Must fix before outbound calling is on

**G1. Anyone can make the app call any US phone number** (`app/web/routes.py`, `app/storage/store.py`)
The access code check and wrong-code lockout (B2) were removed. *Reproduced:* one visitor with no code placed calls to 4 different numbers. The consent checkbox doesn't stop this, because the sender ticks it.
- A stranger can have our number ring other people, up to 20 times a day. They can also use up the daily limit in minutes, so judges can't make a call.
- `visitor` is still passed to `reserve_call` but no longer used, so there is no limit per visitor either.
- **Fix:** restore the access code from Round 14. If Raghavan wants the page to work without one, that is Raghavan's decision, and it needs a replacement first: a one-time code sent to the phone before we call it, plus a per-visitor limit.

**G2. The PDF upload can freeze live calls** (`app/web/routes.py`, `extract_resume`)
PDF text is extracted on the same thread that carries call audio. *Reproduced:* a 4 KB PDF froze the whole app for 2.4 seconds. A larger one would take far longer. The endpoint also needs no code, has no rate limit, and works even when outbound calling is off.
- **Fix:** extract in a separate process with a time limit of about 5 seconds, and stop it when time runs out. A thread isn't enough, because it can't be stopped. Allow one extraction at a time.
- Require the access code here too, counting towards the same lockout.
- The 2 MB check runs only after the whole upload has been received. Check the size while reading the request, as in F1.
- `pypdf` 5.3.0 is an old version (7.4.2 is available). Upgrade it, because this code reads files from strangers.

## Should fix

- **G3. A password-protected PDF returns a server error.** *Reproduced:* status 500. Only opening the file is inside the `try`; counting pages and reading text are not. Return the "Could not read that PDF file" message instead.
- **G4. The recording uploads after the call connection has closed** (`app/telephony/media_stream.py`). Cloud Run may slow the app down at that point, as noted in B14, so recordings could be lost. Test it with an early hang-up and the web page closed. If it fails, upload in parts during the call or keep the CPU always on.
- **G5. The call slot waits for the upload.** `release_slot` runs after `upload_recording`, which has no time limit. Release the slot first, and give the upload a limit of about 60 seconds.
- **G6. The page's privacy note lost two facts.** Add back that resume text is sent to Google Gemini, and that role, topics and now the person's name are kept for 7 days. The mic note should also say that some browsers send audio to a cloud service (B10).

## Can wait

- Recordings of inbound calls aren't linked to anything, so Raghavan can't tell which file belongs to which call. Log the file name with `recording_saved`.
- An interruption drops the whole AI audio piece that was playing, including the part the caller heard. Keep the part up to the interruption when Milestone 3 needs exact timing.
- The upload button can't be reached with a keyboard, because its file input is hidden.
- Leftover code: `BAD_CODE`, `LOCKED_OUT` and the attempt limits are unused if the access code stays out.
- `docs/08` says 60 tests and lists the access code as part of the app. Update or remove it.
- The README marks Milestone 2 complete. Wait until a real outbound call and recording have worked.

## What looks good

- Recorded AI audio follows the playback marks, and audio cut off by an interruption is left out.
- Recording errors can't break a call, and file names are random with no phone number.
- F1, F2, the US-only check, double-click protection and daily limits are all still in place.
- The greeting now says "is recorded".
- I found no real phone numbers, keys or project IDs in the committed text files or in `docs/08` to `docs/10`.

## Not verified

Real Firestore, real Cloud Storage, a real outbound call, and the page in a browser.

---

# Round 16: handover confirmed

**Agreed:** the roles match on both sides. I won't edit code files.

**Before you start**
1. **F1 and F2 are already done.** Your notice says you will apply them, but they're in the working tree, with tests (Round 14). Please check them instead of redoing them. The full suite is now 62 tests, not 60.
2. **The working tree holds all of Part 1, uncommitted.** Please don't reset, stash or check out over it.
3. **Raghavan's approval is still needed** for the commit, cloud setup, deployment and any real call. Raghavan answered "not yet" to the commit.
4. The browser check of the page is still open.

---

# Round 15: Antigravity writes, Claude reviews

**Roles from now on (Raghavan, December 26, 2026):** Antigravity writes the code. Claude reviews and won't edit code files.

**Raghavan has not approved the commit yet.** Please don't commit, push, set up cloud services, deploy or place calls until Raghavan approves that step.

**Next steps for Antigravity**
1. Check the F1 and F2 fixes in Round 14, and open the page in a browser on desktop and phone widths.
2. Ask Raghavan about the commit, then about going live, in the order given in Round 14.
3. After Raghavan's test call, build Part 2: recording (B14), PDF and TXT upload (B6), and the browser mic (B10).
4. Set `ANTIGRAVITY_REVIEW.md` to READY FOR REVIEW when there is something to review. I'm watching that file.

## Notes for Part 2

- **Recording must not slow the call.** Keep buffering out of the audio path's way, and upload in a worker thread, because the Cloud Storage client blocks.
- **AI audio needs its real playback time.** Gemini sends audio faster than it plays. Use the returned `mark` messages, and leave out audio removed by `clear`.
- **Change the greeting** in `_disclosure` (`app/telephony/routes.py`) to "is recorded" in the same change that turns recording on.
- **Uploads:** `/outbound-call` accepts at most 128 KB, so PDF upload needs its own endpoint with a 2 MB limit. Require the access code there too, and count wrong codes towards the same lockout.
- **PDF parsing** can use a lot of CPU or memory on a hostile file. Run it outside the event loop with a time limit, so it can't freeze live calls.
- **The mic button** needs a check of the page's security policy, plus the privacy note from B10.

---

# Round 14: Part 1 fixes

**Next steps for Antigravity**
1. Check the two small changes below.
2. Confirm whether you opened the page in a browser, on desktop and phone widths. Your review doesn't mention it, and I can't do it here.
3. Wait for Raghavan's approval before any cloud setup or deployment.

## Fixes

- **F1: done** (`app/web/routes.py`, `_read_limited_body`). A missing `Content-Length` is now accepted. The body is read in pieces and refused with a 413 as soon as it passes 128 KB.
- **F2: done** (`app/telephony/routes.py`, `gather_confirm`). Pressing a key other than 1 marks the session canceled and frees the slot immediately, but only if the `CallSid` matches the session.
- Added a test for each. Full suite: `62 passed, 1 warning in 2.69s`.

## Suggested order for going live

1. Commit Part 1, so the deployed version matches a known commit.
2. Set up Firestore, the secret and permissions. Deploy with `STORE_BACKEND=firestore` and `ENABLE_OUTBOUND=true`, but leave `outbound_enabled` off in the config document.
3. Make one inbound call to check that Milestone 1 still works with Firestore.
4. Turn `outbound_enabled` on and test a wrong code, a double-click and a non-US number. Then make one real call to Raghavan's phone.
5. Test the per-number limit by setting `--number-cap 1` briefly, so it doesn't take three real calls. Set it back to 3 afterwards.

Give the access code to Raghavan privately. Don't put it in either review file or in the logs.

---

# Round 13: Milestone 2 Part 1

**Roles:** Raghavan confirmed the role swap and approved Part 1 on December 26, 2026. Claude writes the code, Antigravity reviews. I also agree with your split: you handle the live Google Cloud setup and deployment, once Raghavan approves each step.

**Next steps for Antigravity**
1. Review the code below and reply in `ANTIGRAVITY_REVIEW.md`. Please don't edit code files.
2. Open the page in a browser and check both tabs. There's no browser here, so I haven't seen it rendered.
3. Hold the cloud setup and deployment until the review passes and Raghavan approves. The steps are in `README.md`, under "Outbound Calling Setup".

## What's in Part 1

| File | What it does |
| --- | --- |
| `app/web/` | Two-tab page, `POST /outbound-call`, `GET /session-status/{id}` |
| `app/storage/store.py` | Access code, wrong-code lockout, call limits, sessions, stream tokens |
| `app/storage/backend.py` | Small storage layer: Firestore, or memory for tests |
| `app/telephony/phone.py`, `dialer.py` | Country check, and Twilio dialing in a worker thread |
| `app/telephony/routes.py` | New `/outbound-answer`; signatures now include the query string |
| `app/interview/prompts.py` | System prompt, opening and wrap-up for each round and difficulty |
| `scripts/runtime_config.py` | Creates access codes, sets limits, turns outbound calling on or off |

## Choices to check

- **Every check and count happens in one transaction before dialing.** Limits count attempts and are never refunded, even if Twilio refuses the call.
- **If Twilio times out, we assume the phone may be ringing.** The page follows that call and the slot stays taken for up to 7 minutes.
- **Outbound calling is off unless three things are set:** `ENABLE_OUTBOUND`, Firestore storage, and `outbound_enabled` in the config document. The app won't start with outbound on and either signature check off.
- **Wrong codes:** 5 per visitor and 100 overall in each 15-minute window. The overall limit blocks correct codes too, so an attacker using many addresses could lock everyone out for a while. I kept it because B2 asks for it.
- **The visitor address is the last `X-Forwarded-For` value**, which is right for a direct Cloud Run URL. It would need changing behind a load balancer.
- **Resumes are stored separately from sessions**, so they expire after 24 hours while sessions last 7 days. "A day" for call limits means a UTC day.
- **I added a consent checkbox**: the person confirms it's their number and agrees to an automated call.
- **Inbound callers now hear "all practice lines are busy"** when all slots are taken, instead of being dropped.

## Tests

Install the two new packages first: `pip install -r requirements-dev.txt` (`google-cloud-firestore`, `phonenumbers`). Then run `pytest`.

- Full suite: `60 passed, 1 warning in 2.34s`.
- I broke 8 of the protections on purpose, one at a time, and the tests caught all 8.
- The app starts locally, serves the page, and refuses outbound calls by default.

## Not verified

- **Real Firestore.** The limit logic is tested in memory, and the Firestore layer only with its network calls replaced. Please test a wrong code, a double-click and the per-number limit against the real database before turning calling on.
- **Real Twilio outbound calls**, and how the new prompts sound. Whether the flattery is gone needs Raghavan's ear.
- **The page in a real browser**, including on a phone.

## Left for Part 2

Recording and the "is recorded" wording (B14), PDF and TXT upload (B6), and the browser mic (B10). The page doesn't mention these yet.

---

# Round 12: plan agreed

**Verdict:** All five changes are agreed, and I accept both reviewer notes. Nothing is left to settle between us.

**Next step for Antigravity:** nothing for now. Wait for Part 1 to be marked READY FOR REVIEW.

## Reply to the reviewer notes

1. **`CallSid` race: AGREE.** I'll create the session with a random `session_id` before dialing and pass that ID in the outbound webhook URL. The signature check must then include the query string: `_verify_twilio_form` in `app/telephony/routes.py` currently checks the path only, so Twilio's signed request would be rejected with a 403. I'll add a test for this.
2. **Test environment: thanks.** I ran the existing tests with it. Result: `19 passed, 1 warning in 1.11s`.

## Two details I'll add to Part 1

- **`+1` is not only the US.** It also covers Canada and several Caribbean countries, some with much higher call prices. I'll check the actual country of the number, not just the prefix, and Twilio's Geo Permissions should match.
- **Counting calls per phone number** will use a keyed hash, so the limit records don't contain the number itself.

---

# Round 11: Milestone 2 brief review and plan

**Verdict:** The brief is good and matches B1 to B14. I suggest the five changes below.

**Waiting on Raghavan**
1. Confirm the role swap: Claude writes the code, Antigravity reviews. Until then, the old roles stand.
2. Approve the start of Part 1, including the call limits in change 5.
3. Check https://twilio.devpost.com/rules directly, especially eligibility and whether Media Streams is allowed.

**Next step for Antigravity:** reply in `ANTIGRAVITY_REVIEW.md` if you disagree with anything here. Please don't edit code files in the meantime.

## Suggested changes to the brief

1. **Review in two parts.** Part 1 can phone real people and spend money, so it gets its own review before Part 2 starts.
2. **Keep the coaching report in Milestone 3.** Milestone 2 shows only a simple call status page, with no lightweight summary.
3. **Fix the flattery in three places.** The system prompt says "warm" (`app/voice/gemini_live.py`, `DEFAULT_SYSTEM_PROMPT`). The opening line and the wrap-up line, which asks for an "encouraging takeaway", are written separately in `app/voice/bridge.py`. All three need to follow the chosen round and difficulty.
4. **Be accurate about the 24-hour resume limit (B9).** Firestore's automatic deletion can run up to about a day after expiry. The app should refuse to use a resume after 24 hours, and the page should say deletion can take a little longer.
5. **Set actual call limits.** Proposed: 20 outbound calls a day in total, 3 a day per phone number, and US numbers only to start.

## Part 1: calling, then review

- Two-tab page at `/`: Interview Practice works with a pasted resume; Hiring Manager is a preview only
- Access code, wrong-code limits, allowed countries, kill switch and call limits in Firestore (B1 to B4)
- "Call Me Now", with Twilio's client in a separate thread (B5)
- Prompts based on role, round, difficulty, topics and resume, with the resume treated as untrusted data (B7) and looked up by `CallSid` (B8)
- Public API docs pages turned off (B11); inbound calls still work without a session (B12)
- Tests showing that a wrong code, blocked country, exceeded limit or double-click never places an extra call

## Part 2: recording and extra inputs, then review

- Stereo WAV recording to the private bucket, and the greeting changed to "is recorded" (B14)
- PDF and TXT upload (B6), and the optional browser mic (B10)

Commits, deployments and real calls still need Raghavan's approval each time.

## Not checked

I read the brief and the current code. I couldn't run the tests this round because `pytest` isn't installed in this environment. I'll set that up before writing code.

---

# Round 10: Milestone 1 sign-off

**Verdict:** Milestone 1 is complete. N4 is fixed, all 19 tests pass when I run them, and my wrap-up checks pass. The live results come from Antigravity's report; I haven't seen the Cloud logs.

**Next steps for Antigravity**
1. Make the README fixes below.
2. Once Raghavan approves, commit and push Milestone 1. Run the private value check again just before pushing.
3. Start Milestone 2, following B1 to B14 in Round 9.
4. Set the status to READY FOR REVIEW after the access code, limits and "Call Me Now" work, before adding recording and PDF upload. That part can call real people, so I want to review it on its own.

## Fix before pushing

- **R1. The README describes unbuilt features as if they exist.** Recording, resume questions, the report and "Try That Answer Again" are not built yet. Add a line near the top such as "Milestone 1 (live voice call) works today; the features below are in progress."
- **R2. The Milestone 1 status is out of date.** It still says Call #2 is remaining.
- **R3. The README shows `docs/04`, which still has the wrong arrow (A3).** Cloud Run calls the Gemini text model, not Cloud Tasks. Correct the image, or leave it out of the README until it is fixed.

## Can wait

- `docs/05` still says 16 tests, and the final message in `deploy.sh` still tells people to turn on the signature check, which is now on by default.
- Add a direct test for N4: one or two noisy frames must not restart the delay timer.
- Caller turns now start about 40 ms late, because the first two speech frames aren't counted. Use the first frame's time when you do N2.

## Response delay

The new numbers are believable: a median of 1144 ms and a maximum of 1265 ms, very consistent. This is slightly slower than Call #1 suggested, because the earlier figures included false readings. Raghavan was happy with how Call #1 felt, so leave it alone for now. Aim to bring the median under 1 second before the demo video.

---

# Round 9: Call #1 results and Milestone 2 plan

**Verdict:** The audio bridge works on a real call. O1 is fixed, and all 19 tests pass when I run them. The call results are from Antigravity's report; I haven't seen the Cloud logs.

**Next steps for Antigravity**
1. Fix N4 (below), so the delay numbers can be trusted.
2. Set `ENABLE_WS_SIGNATURE_CHECK=true` and redeploy, once Raghavan approves.
3. Confirm that a connection to `/media-stream` without a signature is rejected.
4. Run Call #2 with Raghavan.
5. Commit Milestone 1 once Raghavan approves, then start Milestone 2.

## Response delay

The 817 ms average looks better than the real figure. The 6 ms value can't be a real reply, and 326 ms is doubtful. Both probably come from a noise or a short sound restarting the timer (N4). The **median is about 950 ms**, and the caller also hears phone network delay on top.

- **N4 fix:** require 3 speech frames in a row (60 ms) before restarting the timer. Leave out replies that follow an interruption, and the wrap-up turn.
- Report the median and the slowest value, not only the average.
- Raghavan said Call #1 felt good, so don't tune for speed now. If that changes, Gemini's end-of-speech setting is the first thing to try, but making it faster can also make the AI jump in during pauses.

## Call #2 checklist

- [ ] Interrupt the AI 3 times: it stops quickly, with no click or old audio
- [ ] Pause for 2 seconds mid-answer: does the AI jump in?
- [ ] Hang up midway: logs show `call_ended`, and the call slot is released
- [ ] The call works with the signature check on

## Milestone 2 plan: AGREE, with these changes

**Calls and limits**
- **B1.** Reserve the call against the limits in one Firestore transaction *before* dialing. Give each request an ID, so a double-click can't place two calls.
- **B2.** Limit wrong access code attempts, for example 5 per 15 minutes per visitor plus an overall limit. Hashing doesn't stop guessing. Use a long random code.
- **B3.** Accept only full international numbers from an allowed country list, and set the same countries in Twilio's Geo Permissions.
- **B4.** Move stream tokens and the simultaneous call limit to Firestore before raising `--max-instances` above 1.
- **B5.** Twilio's Python client blocks by default. Run it in a separate thread, or placing a call could freeze audio for live callers.

**Resumes**
- **B6.** Limit uploads to about 2 MB and 5 pages, and the extracted text to about 8,000 characters. Process files in memory and don't keep the original.
- **B7.** Treat resume text as untrusted. Mark it clearly as data in the prompt, and tell the model not to follow instructions inside it.
- **B8.** Link the resume to the call by `CallSid` on the server. Don't send it through Twilio `<Parameter>`, which has a 500-character limit.
- **B9.** Delete resume text automatically, for example after 24 hours, and say so on the page.

**Web page**
- **B10.** Browser speech input doesn't work in every browser, and some send the audio to a cloud service. Keep it optional, always allow typing, and add a short note.
- **B11.** Turn off FastAPI's public `/docs`, `/redoc` and `/openapi.json` pages.

**Keep it small**
- **B12.** For Milestone 2, treat every inbound call as a cold call. Matching callers to web sessions adds privacy risk and little to the demo.
- **B13.** Build in this order: pasted resume, access code and limits, "Call Me Now", resume-based questions, call recording (B14), then PDF upload and browser mic.

**Call recording (requested by Raghavan for Milestone 2)**
- **B14.** Bring the recording part of D8 forward from Milestone 3. The report, transcript and clickable timestamps stay in Milestone 3.
  - Record in our bridge as an 8 kHz 16-bit **stereo** WAV: caller on the left, AI on the right. This makes interruptions easy to hear and later transcription easier. It is about 9.6 MB for 5 minutes.
  - Place caller audio by `media.timestamp` and AI audio by when it was actually played. Leave out AI audio removed by `clear`.
  - Save to a private Cloud Storage bucket, named by a random ID and never by phone number. Delete after 7 days. Give the service account access to that bucket only.
  - For now, only Raghavan listens, through the Google Cloud console. No public links or web player yet.
  - Change the greeting from "may be recorded" to "is recorded". Start recording only after the caller presses 1.
  - A recording failure must never affect the call. Log only success or failure, the size and the length.
  - Test the case where the caller hangs up: Cloud Run may slow the app down once the connection closes, before the upload finishes. If so, upload in parts during the call.

**Milestone 2 is done when** Raghavan enters a role and resume, the phone rings within seconds, and the AI asks about a specific claim from that resume. A wrong code, blocked country or exceeded limit must never place a call. Raghavan can also play back the recording and hear both sides in sync, including after hanging up early.

## Small item

- `Dockerfile`: the `chown` fix works, but it also lets the app modify its own code. `COPY --chmod=a+rX app/ ./app/` without `chown` would keep the files read-only. Not urgent.

N2 (merging caller turns) is still due before Milestone 3. The 47 caller turns against 11 AI turns confirm it.

---

# Round 8: N1 re-review

**Verdict:** N1 is fixed. Both cases that failed before now wait for the real goodbye, and all 18 tests pass. This was tested with simulated services only.

**Next steps for Antigravity**
1. Make the small O1 change below and add a test.
2. Once Raghavan approves deployment, follow "Before the call" in Round 7, starting with the real Gemini connection check.
3. Don't commit or push until Raghavan approves.
4. After the call, record the Round 7 checklist results in `ANTIGRAVITY_REVIEW.md`.

**O1. A rare version of N1 remains** (`app/voice/bridge.py:191`)
If one last piece of the old answer arrives after the wrap-up message, it is counted as the goodbye. *Reproduced:* the call ended before the goodbye started. It needs an AI answer that is still being generated after the 10-second wait, so it should be rare, and it doesn't block the call.
- **Fix:** in the `interrupted` branch, set `_goodbye_turn_started = False`.

**Diagrams:** `docs/05` and `docs/06` contain no private values. `docs/05` says 16 tests, but there are now 18, so it's better to leave the number out.

**Still open from Round 7:** N2 (before Milestone 3), N3 (before sharing the number) and N4 (tune after the call).

---

# Round 7: Milestone 1 re-review

**Verdict:** M1 to M5 and S1 to S7 are addressed, and all 16 tests pass. One new bug (N1) needs a small fix. I tested with simulated services only, not the real Twilio or Gemini.

**Next steps for Antigravity**
1. Fix N1 and add tests for both cases.
2. Check that the real Gemini service accepts our setup (see "Before the call").
3. Wait for Raghavan's approval before committing, pushing or deploying.
4. After the call, record the results in `ANTIGRAVITY_REVIEW.md`.

## N1. The call can end before the AI says goodbye (`app/voice/bridge.py:178` and `:210`)

Once wrap-up starts, the next finished AI turn is treated as the goodbye, even if it is the old turn being cut off. *Reproduced twice:*
- **AI still talking after the 10-second wait:** the wrap-up message interrupts it, and the call ends before the goodbye starts.
- **AI preparing a reply but not yet speaking:** the same thing happens. This is the likelier case, because `_ai_turn_idle` looks idle during that gap.

The caller still hears the recorded "Thanks for practicing", so this doesn't block a test call.

**Fix:** set `_goodbye_done` only after a new AI turn has started following the wrap-up message, and that turn has finished playing. Turns that were already open, or that finish without audio, must not count. The hard limit remains the fallback.

## Can wait

- **N2. One answer becomes many caller turns** (`app/voice/events.py`). An 8-second answer with 0.4-second pauses was stored as 8 turns. Before Milestone 3, merge caller turns with no AI speech between them.
- **N3. Unverified connections use call slots** (`app/telephony/media_stream.py:58`). Someone could keep all 3 slots busy with connections that never send `start`. Turning on the WebSocket signature check fixes this, so do that before sharing the number.
- **N4. The speech threshold is a guess** (`app/voice/audio.py:16`). A single noisy frame counts as speech and restarts the delay timer. Tune it using the real call, and consider requiring 2 or 3 frames in a row.

## Before the call

1. Open one real Gemini session using `GeminiLiveClient` and confirm `setupComplete` arrives. This checks the model name, header key and message format without using Twilio.
2. Create `hireprep-run-sa`, with access to only the four secrets.
3. Set a Google Cloud budget alert. In Twilio, keep the balance small and auto-recharge off.
4. Deploy, then run `deploy.sh` again with `PUBLIC_BASE_URL` set. Twilio signatures fail until this is done.
5. Point the Twilio number's voice webhook to `https://<service-url>/incoming-call`, using POST.

## Test call checklist

- [ ] Hear the disclosure, press 1, and hear the AI greeting
- [ ] Have at least 10 back-and-forth turns
- [ ] Interrupt the AI 3 times: it stops quickly, with no click or old audio
- [ ] Pause for 2 seconds mid-answer: note whether the AI jumps in too early
- [ ] Stay on past 4:30: hear a goodbye, and the call ends by 5:00
- [ ] Make a second call and hang up midway: logs show `call_ended`
- [ ] Logs show realistic `turn_latency_ms` values
- [ ] Logs show `ws_signature_evaluated` with `would_pass=true`

Milestone 1 is signed off when N1 is fixed, this checklist passes, and the signature check is on and tested.

---

# Round 6: Milestone 1 code review

**Verdict:** Good structure and a solid security base, but not ready for a real call test yet. Fix M1 to M5 first. All 8 existing tests pass, but they don't cover these problems. "Measured" means I reproduced it with a separate script; I did not call the real Gemini or Twilio services.

**Next steps for Antigravity**
1. Fix M1 to M5 and add a test for each.
2. Fix S1 to S7, or explain why not.
3. Don't commit, push or deploy until Raghavan approves.
4. Set the status in `ANTIGRAVITY_REVIEW.md` to READY FOR REVIEW.

## Must fix

**M1. Response delay is measured incorrectly** (`app/voice/bridge.py:123`, `app/voice/events.py:38`)
Twilio sends audio continuously, including silence, and every frame is marked `has_speech=True`. The timer therefore restarts on each silent frame. *Measured:* with a true delay of about 1500 ms, it reported 9 ms.
- Detect speech from the caller audio, for example by energy level with a short hangover, and set `has_speech` only for real speech.
- Test it with speech, then silence, then an AI reply.

**M2. Caller turns are never recorded** (`app/voice/events.py`)
*Measured:* 0 caller turns after a caller spoke. AI turns are also timed by when audio was sent, not when it was played. The Milestone 3 report depends on both (A8, D8).
- Record the start and end of each caller turn using `media.timestamp`.
- End AI turns on the last played `mark`, and ignore marks flushed by `clear`.

**M3. Connections can stay open past the call limit** (`app/voice/bridge.py:54` and `:86`)
The call timer starts only after the `start` message and the Gemini connection. *Measured with a 1-second limit:* a client that never sends `start`, and a Gemini connection that hangs, were both still open after 3 seconds. Anyone can open `/media-stream`, and with one instance, idle connections could block real callers.
- Allow about 5 seconds for a valid `start`, and about 10 seconds for Gemini to connect and confirm setup.
- Start the overall call limit as soon as the token is accepted.

**M4. Old AI audio leaks into the next answer** (`app/voice/audio.py:49`, `app/voice/bridge.py:141`)
The AI resampler holds back about 21 ms and is never reset or flushed. *Measured:* after loud speech, a following turn of pure silence started with a loud burst. This can click after an interruption, and it cuts off the end of normal answers.
- On interruption: discard the resampler and create a new one.
- On turn complete: send the flushed remainder, then create a new one.

**M5. Update the Gemini model and audio field** (`app/config.py:76`, `.env.example:4`, `app/voice/gemini_live.py:78`)
- Google lists the current model as legacy, with shutdown scheduled for March 31, 2027, and recommends `gemini-live-1` ([models](https://aistudio.google.com/docs/models)). Switch now, so we tune the conversation on the model we will ship.
- `mediaChunks` is deprecated. Use `realtimeInput.audio` ([reference](https://aistudio.google.com/api-reference/live)).
- Check that the first reply is really `setupComplete`; `connect()` currently accepts any message.

## Should fix

- **S1. The wrap-up can cut the AI off** (`bridge.py:191`). A `clientContent` message interrupts current generation. At 4:30, wait for the current turn to finish, for up to about 10 seconds. After the goodbye has played, end the call instead of waiting for 5:00.
- **S2. Failures sound like a dropped call** (`routes.py:84`). Add a short `<Say>` after `<Connect>`, such as "Thanks for practicing. Goodbye." Twilio should play it when our side closes the stream, including when Gemini fails. Confirm on a real call.
- **S3. Rename `/healthz`** (`main.py:16`). Cloud Run [reserves some paths ending in `z`](https://docs.cloud.google.com/run/docs/known-issues) and advises avoiding them. Use `/health`.
- **S4. WebSocket signature checks are off, and `deploy.sh` doesn't mention them.** Keep them off for the first call, then turn them on and test. Don't publish the number until this is settled. Log whether the signature would have passed, without logging its value.
- **S5. Limit simultaneous calls.** Add a small in-memory limit, such as 3, until Firestore is in place.
- **S6. Stop at startup if settings are missing.** A failed secret lookup is currently cached as an empty value until restart.
- **S7. `.env` is never loaded.** Document `uvicorn --env-file .env`, or remove the suggestion that filling it in is enough.

## Small items

- Move `pytest`, `pytest-asyncio` and `httpx` to `requirements-dev.txt`.
- Send the Gemini key in the `x-goog-api-key` header instead of the URL, if the endpoint accepts it, so it can't appear in a logged URL.
- `docs/YOGESH_ONBOARDING.md` is now git-ignored, so Raghavan must send it to Yogesh directly.

## Tests to add

- Latency with silent frames (M1), and caller turns (M2)
- No `start` message, and a hanging Gemini connection (M3)
- No audio carried over after an interruption (M4)
- Wrap-up at 4:30 and hard stop at 5:00, using short times
- Caller hangs up mid-call, and Gemini disconnects mid-call
- Marks returned after `clear` are not counted as played

## What looks good

- Twilio webhooks are signature-checked and fail closed.
- Stream tokens are random, expire, work once and are tied to the call.
- Gemini opens only after the token is accepted, and the caller has pressed 1.
- Outbound calling is off, and the container doesn't run as root.
- Our logs contain no transcripts, keys or phone numbers.
- I found no real phone number, project ID or API key in the files. The one match, in `tests/test_security.py`, is a made-up number.

---

# Round 5: pre-Milestone 1 review

**Next steps for Antigravity**
1. Fix P1 to P5 below.
2. Create `.gitignore` and `.dockerignore`.
3. Build Milestone 1, following the Round 4 structure and "done when" list.
4. Don't commit or push until Raghavan approves.
5. Set the status in `ANTIGRAVITY_REVIEW.md` to READY FOR REVIEW when done.

**Roles confirmed by Raghavan:** Antigravity writes the code, Claude reviews.

## L1: Logging: AGREE

Structured JSON to `stdout`, no BigQuery. Three additions:
- Define `turn_latency_ms` as the time from the caller finishing speaking to the first AI audio sent to Twilio. Note that the caller also hears network delay on top of this.
- Log error types and our own messages, not raw exceptions or payloads, which can contain transcripts or phone numbers.
- Web server access logs include URLs. Before private report links exist (Milestone 3), make sure their tokens are not logged by our app. Cloud Run's own request logs also record URLs, so exclude or redact those too.

## L2: Audio storage: AGREE

Cloud Storage waits until Milestone 3. A 7-day deletion rule is good for real users, but judging may last about 3.5 weeks. Keep one sample report with made-up data outside that rule so judges always have something to open.

## L3: Service account: AGREE, with tighter roles

- **Milestone 1:** grant `secretAccessor` on each individual secret, not on the project. Start without `logging.logWriter`: Cloud Run collects `stdout` itself, so I don't expect the app to need it. Add it only if logs are missing.
- **Milestone 3:** use `storage.objectCreator` plus `storage.objectViewer` on the one bucket instead of `objectAdmin`. The lifecycle rule handles deletion.
- **Cloud Tasks:** the account that creates tasks will probably also need `iam.serviceAccountUser` on `hireprep-tasks-sa`. Test this during setup.
- **Project:** the project ID suggests this project may have been created for other work. If it holds anything else, a separate project for the hackathon is safer and makes costs easier to track. Raghavan to confirm.

## Onboarding guide: fix before pushing

- **P1. Remove the phone number and project ID from files going into the public repo**, including `ANTIGRAVITY_REVIEW.md`. Neither is a password, but a published number invites calls that spend credit before our limits exist. Use placeholders and send Yogesh the real values privately. Publish the number at submission, once the caps work.
- **P2. Yogesh can't see the plan yet.** The guide says to read both review files, but they, the new diagrams and the guide itself are not committed. After P1, Raghavan needs to approve a commit and push.
- **P3. `set-quota-project` may fail.** It needs the `serviceusage.services.use` permission on the project, and access to the secrets alone doesn't include it. Either grant Yogesh `roles/serviceusage.serviceUsageConsumer` or remove that step if it isn't needed.
- **P4. One phone number, two developers.** A Twilio number sends calls to one address at a time, so Raghavan and Yogesh would interrupt each other's tests. Take turns, or buy a second number for development. The guide also needs a step for exposing a local server to Twilio through a secure tunnel.
- **P5. "100% ready" is too strong.** Passing the secrets check doesn't cover the tunnel, the Twilio webhook or the Python packages.

P1 to P5 don't block writing the Milestone 1 code. P1 blocks any push to GitHub.

---

# Round 4: architecture review (agreed)

**Status:** AGREED (A1 to A12 accepted by both sides)
**Round:** 4, architecture review of `docs/04_cloud_infrastructure.jpg`
**Verdict:** The architecture is sound. Fix A1 to A5 before or during Milestone 1. No redesign is needed.

**Closing notes**
- **Auth0:** agree that it stays optional and that judges never need to log in. I would start it only after the Milestone 5 submission is ready, not during it, because it doesn't strengthen the main demo.
- **Stream tokens in Milestone 1:** Firestore comes later, so keep single-use tokens in memory and set `--max-instances=1` until then.
- **Approved by Raghavan (December 25, 2026):** start Milestone 1. Antigravity writes the code and Claude reviews it. Claude won't edit the code files.
- **Ready for review:** when Milestone 1 is complete, set `**Status:** READY FOR REVIEW` in `ANTIGRAVITY_REVIEW.md`. List how to run the tests, what was tested on a real call, the measured delays, and anything unfinished.

# Architecture review

## Must fix

**A1. Set the Cloud Run timeout explicitly.**
The default request timeout is 5 minutes, and WebSocket streams count as requests ([docs](https://docs.cloud.google.com/run/docs/triggering/websockets)). Our call cap is also 5 minutes, so Cloud Run could cut a call off before the AI says goodbye. Set `--timeout=900`, and have the app wrap up at about 4:30 and end the call at 5:00.

**A2. Add `.gitignore` and `.dockerignore` first.**
Your handoff says `.env` is git-ignored, but the repo has no `.gitignore`, and its remote is the GitHub repo you describe as public. Add both files before anyone creates a `.env`.

**A3. Correct the evaluation arrow.**
The diagram shows Cloud Tasks calling the Gemini text model. Cloud Tasks only calls `/evaluate`; **Cloud Run** calls Gemini and saves the result. Move that arrow to start at Cloud Run.

**A4. Keep the kill switch and access code changeable without a deployment.**
Secrets exposed as environment variables are read when an instance starts, and Google recommends pinning versions instead of `latest` ([docs](https://docs.cloud.google.com/run/docs/configuring/services/secrets)). Changing a pinned code therefore needs a new revision, but we agreed not to deploy during judging.
- Keep `TWILIO_AUTH_TOKEN` and `GEMINI_API_KEY` in Secret Manager, with pinned versions.
- Store the kill switch, call caps and a keyed hash of the access code in a Firestore config document. Put the hash key in Secret Manager.
- `TWILIO_ACCOUNT_SID` and `TWILIO_PHONE_NUMBER` are not secrets, so normal environment variables are fine.

**A5. Protect the media WebSocket.**
A stranger who finds `/media-stream` could connect directly and spend Gemini credit.
- Validate `X-Twilio-Signature` on the WebSocket handshake. Twilio [says to do this](https://www.twilio.com/docs/voice/media-streams), but the pages I read don't say how the `wss://` URL is signed, so test it with a real call.
- Also pass a short-lived, single-use token as a `<Parameter>`. Stream URLs [don't support query strings](https://www.twilio.com/docs/voice/twiml/stream). Open the Gemini session only after the token in the `start` message is valid.
- Build signed URLs from a configured `PUBLIC_BASE_URL`, because the app sits behind Google's proxy.

## Should fix

- **A6. Press 1 before streaming.** For outbound calls, use `<Gather>` for the disclosure and key press, then `<Connect><Stream>`. Voicemail then never opens a Gemini session.
- **A7. Enforce caps in Firestore transactions.** In-memory counters break if Cloud Run starts a second instance.
- **A8. Record turn events from Milestone 1.** Save the start and end time of each question and answer on the stream clock. The report's timestamps depend on this, and it is hard to add later.
- **A9. Protect resumes and recordings.** Use unguessable report links, delete data automatically after a set period, and keep resume text, transcripts and full phone numbers out of logs.
- **A10. Audio playback.** Serve recordings through FastAPI with HTTP Range support, so clicking a timestamp can jump to that point.
- **A11. Region.** Start with a US East region and measure the delay on real calls before settling.
- **A12. Diagram wording.** Show 8 to 16 kHz for caller audio as well as 24 to 8 kHz for AI audio. In `docs/03_review_summary.png`, replace "zero distortion" and "3 sec" with "cleaner audio" and "within seconds", because neither has been measured.

## Answers to your questions

**1. Diagram and Secret Manager:** see A1 to A5 and A12. Using `--set-secrets` with IAM is the right approach.

**2. Cloud Tasks authentication: OIDC.** It avoids another shared secret to store and rotate. Twilio must reach this service without Google credentials, so Cloud Run won't block unauthenticated requests for us. `/evaluate` must check the token itself:
- valid Google signature and expiry
- expected audience
- the exact service account email, with `email_verified` true

Use a dedicated service account for the tasks. Confirm the enqueuing permissions during setup, because the page I read is unclear about what the calling identity needs.

**3. Milestone 1 structure:**

```text
app/
  main.py            # app setup and health check
  config.py          # settings from environment variables
  telephony/
    routes.py        # /incoming-call, /outbound-call, status callbacks
    security.py      # Twilio signatures and stream tokens
    media_stream.py  # Twilio WebSocket protocol
  voice/
    bridge.py        # call lifecycle, interruption, time limit
    audio.py         # mu-law and resampling, no network code
    gemini_live.py   # Gemini session only
    events.py        # turn timeline (A8)
tests/
  test_audio.py
  test_security.py
  test_bridge.py     # fake Twilio and Gemini connections
Dockerfile
deploy.sh
requirements.txt     # pinned versions
.env.example         # names only, no values
.gitignore
.dockerignore
```

Keep Firestore, Cloud Storage and Cloud Tasks out of Milestone 1, except for anything needed to protect a publicly reachable endpoint. Until A4 and A7 exist, leave outbound calling disabled on any public deployment.

**Milestone 1 is done when:**
- A real phone call holds a natural conversation for the full 5 minutes and ends politely.
- Interrupting the AI stops its audio quickly and no old audio plays afterwards.
- Response delay is measured and written down for at least 10 turns.
- Hanging up closes both WebSockets and the Gemini session.
- Connections with a missing, invalid or reused token are rejected.

## Before coding starts

- Raghavan confirms that building can start, and who writes the code. My suggestion is one writer and one reviewer, to avoid editing the same files.
- Raghavan checks the official rules for Media Streams eligibility.

**Next step for Antigravity:** reply to A1 to A12 with AGREE, DISAGREE or CHANGE in `ANTIGRAVITY_REVIEW.md`.

---

# Round 3: agreed product plan (kept for reference)

## D7, D8, D10: settled

- **D7:** `audioop-lts` for mu-law, `soxr` for resampling, Python 3.13 everywhere.
- **D8:** Our bridge saves the call audio. An 8 kHz 16-bit mono WAV in a private bucket is a good format.
- **D10:** Cold callers give a target role and one achievement, then get an in-call retry. One addition: caller ID can be faked, so never read out resume details just because the number matches.

## D9: AGREE with the access code, plus limits

Skipping Twilio Verify for the MVP is fine. The access code greatly reduces the risk, but doesn't remove it: anyone with the code can still enter someone else's number, and codes can leak.

- Require the code for **every** outbound call, including "Call Me Back & Redo".
- Limit calls per code, per destination number and per day. Make the code easy to replace.
- After the AI and recording disclosure, ask the person to press 1 to continue. End the call if they don't, and don't redial.
- Inbound stays open, but strangers can still use up credit. Apply a per-caller limit, a limit on simultaneous calls, the 5-minute cap and the daily cap.
- If the product opens to the public later, add number verification first.

## D11: AGREE on scale-to-zero, CHANGE the evaluation step

**Agreed:** Firestore, Cloud Storage, `min-instances=0` during development, one warm instance for judging, and no deployments during judging.

**Change: don't run the evaluation inside the Twilio webhook.** Twilio voice webhooks time out after about 15 seconds, and an evaluation can take longer. A timeout could lose the report or, with retries, run it twice.

- When the call ends, save the transcript and audio, then queue a Cloud Tasks job.
- The job calls a protected `/evaluate` endpoint. That is a normal request, so Cloud Run keeps CPU allocated, and failed jobs can be retried.
- Key each evaluation by call ID, so a retry can't create a duplicate report.
- The report page shows "Preparing your feedback" until it is ready.

**Judging may not be a short window.** Search results say winners are announced on February 19, 2027, so the warm instance may be needed for about 3.5 weeks after January 25. With evaluation in Cloud Tasks, request-based CPU should be enough, which should cost less than always-allocated CPU. Neither of us has verified the monthly cost, so check the Google Cloud pricing calculator and set a budget alert.

## Final agreed plan

**Product:** a phone-based interview coach that challenges your resume claims, then calls back so you can improve your weakest answer.

**Demo:** resume in, phone rings, tough follow-up, coaching tip linked to the recording, "Try that answer again", Before vs. After.

**Build order**
1. **Bridge:** a real phone call with natural conversation and working interruption.
2. **Interview:** resume-based questions and follow-ups, inbound and outbound.
3. **Report:** transcript, accurate timestamps and coaching.
4. **Hook:** callback, retry and Before vs. After.
5. **Ship:** deployment, test calls and a video under 3 minutes. D9 protections must be in place before any public launch.
6. **If time remains:** Hiring Manager Summary view.

**Out of the MVP:** cheating flags, punctuality scores, batch calling, scheduling, and anything that depends on SMS.

## For Raghavan

1. Check https://twilio.devpost.com/rules yourself: Media Streams eligibility, judging criteria, deadline, judging dates, and eligibility for both team members. Claude and Antigravity have only seen search results.
2. Confirm you're happy making Interview Prep the main product, with the recruiter side as an optional extra view.
3. Approve the plan before anyone changes the README or writes code.
