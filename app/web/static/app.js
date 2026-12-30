(() => {
  const MAX_RESUME_CHARS = 8000;
  const POLL_MS = 2500;
  const COMPLETED_GRACE_MS = 20000;
  const MAX_ANALYZING_MS = 180000;

  const form = document.getElementById("call-form");
  const button = document.getElementById("call-button");
  const message = document.getElementById("message");
  const roleInput = document.getElementById("role");
  const resumeInput = document.getElementById("resume");
  const resumeCount = document.getElementById("resume-count");
  const fileInput = document.getElementById("resume-file");
  const uploadStatus = document.getElementById("upload-status");
  const pdfLoader = document.getElementById("pdf-loader");
  const pdfLoaderText = document.getElementById("pdf-loader-text");
  const micButton = document.getElementById("mic-button");
  const micLabel = document.getElementById("mic-label");

  const siteHero = document.getElementById("site-hero");
  const liveMission = document.getElementById("live-mission");
  const setupCard = document.getElementById("setup-card");
  const missionBadge = document.getElementById("mission-badge");
  const missionTitle = document.getElementById("mission-title");
  const missionMessage = document.getElementById("mission-message");
  const analyzingCard = document.getElementById("analyzing-card");
  const analyzingTitle = document.getElementById("analyzing-title");
  const analyzingSub = document.getElementById("analyzing-sub");
  const newSessionBtn = document.getElementById("new-session-btn");
  const stepperItems = Array.from(document.querySelectorAll("#call-stepper .step"));

  const briefRole = document.getElementById("brief-role");
  const briefFormat = document.getElementById("brief-format");
  const precheckBtn = document.getElementById("precheck-btn");
  const precheckLoader = document.getElementById("precheck-loader");
  const precheckEmpty = document.getElementById("precheck-empty");
  const precheckResults = document.getElementById("precheck-results");
  const precheckFlagsWrap = document.getElementById("precheck-flags-wrap");
  const precheckFlags = document.getElementById("precheck-flags");
  const precheckClaimsWrap = document.getElementById("precheck-claims-wrap");
  const precheckClaims = document.getElementById("precheck-claims");

  const confirmModal = document.getElementById("confirm-modal");
  const confirmPhoneDisplay = document.getElementById("confirm-phone-display");
  const confirmRole = document.getElementById("confirm-role");
  const confirmSession = document.getElementById("confirm-session");
  const confirmCancelBtn = document.getElementById("confirm-cancel-btn");
  const confirmDialBtn = document.getElementById("confirm-dial-btn");

  const audioDeck = document.getElementById("audio-deck");
  const audioEl = document.getElementById("report-audio");
  const clipIndicator = document.getElementById("clip-indicator");
  const deleteAudioBtn = document.getElementById("delete-audio-btn");
  const audioDeletedNote = document.getElementById("audio-deleted-note");

  const reportRoot = document.getElementById("report-root");
  const reportScore = document.getElementById("report-score");
  const reportVerdict = document.getElementById("report-verdict");
  const reportSummary = document.getElementById("report-summary");
  const authLevel = document.getElementById("auth-level");
  const authExplanation = document.getElementById("auth-explanation");
  const weakestCard = document.getElementById("weakest-card");
  const weakestQuestion = document.getElementById("weakest-question");
  const weakestWhy = document.getElementById("weakest-why");
  const playWeakestBtn = document.getElementById("play-weakest-btn");
  const momentsList = document.getElementById("moments-list");

  const hmBadge = document.getElementById("hm-badge");
  const hmCandidate = document.getElementById("hm-candidate");
  const hmRole = document.getElementById("hm-role");
  const hmRound = document.getElementById("hm-round");
  const hmAuth = document.getElementById("hm-auth");
  const hmNotes = document.getElementById("hm-notes");

  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  let activeSessionId = null;
  let pollTimer = null;
  let clipStopAt = null;
  let audioLoadedForSession = null;
  let completedNoneSince = null;
  let analyzingSince = null;
  let isUploadingPdf = false;
  let isDialing = false;
  let pendingCallPayload = null;

  const ROUND_LABELS = { recruiter: "Recruiter", technical: "Technical", bar_raiser: "Bar Raiser" };
  const STYLE_LABELS = { soft: "Soft", hard: "Hard", tough: "Tough" };

  // --- Tabs ---
  function selectTab(tab) {
    tabs.forEach((t) => {
      const selected = t === tab;
      t.setAttribute("aria-selected", String(selected));
      t.tabIndex = selected ? 0 : -1;
      const panel = document.getElementById(t.getAttribute("aria-controls"));
      if (panel) panel.hidden = !selected;
    });
  }
  function scrollBehavior() {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
  }

  tabs.forEach((t) =>
    t.addEventListener("click", () => {
      selectTab(t);
      window.scrollTo({ top: 0, behavior: "auto" });
    })
  );

  // U2: Top CTA & Hero CTA switch to Practice Studio without resetting an active call.
  const tabPractice = document.getElementById("tab-practice");
  const navCtaBtn = document.getElementById("nav-cta-btn");
  const heroStartBtn = document.getElementById("hero-start-btn");
  function jumpToPracticeStudio() {
    const behavior = scrollBehavior();
    if (tabPractice) selectTab(tabPractice);
    if (liveMission && !liveMission.hidden) {
      liveMission.scrollIntoView({ behavior });
    } else if (setupCard) {
      setupCard.scrollIntoView({ behavior });
      if (roleInput) roleInput.focus({ preventScroll: true });
    }
  }
  if (navCtaBtn) navCtaBtn.addEventListener("click", jumpToPracticeStudio);
  if (heroStartBtn) heroStartBtn.addEventListener("click", jumpToPracticeStudio);

  // U3: Quick role preset chips fill #role and dispatch an input event so the brief updates.
  document.querySelectorAll(".chip-btn[data-role]").forEach((chip) => {
    chip.addEventListener("click", () => {
      if (!roleInput) return;
      roleInput.value = chip.dataset.role || "";
      roleInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });

  // --- Live Dossier Sync ---
  function syncBrief() {
    const fd = new FormData(form);
    const roleVal = String(fd.get("role") || "").trim();
    const roundVal = ROUND_LABELS[String(fd.get("round") || "recruiter")] || "Recruiter";
    const styleVal = STYLE_LABELS[String(fd.get("difficulty") || "hard")] || "Hard";
    const durVal = Number(fd.get("duration_seconds") || 300) === 90 ? "90 sec" : "5 min";
    briefRole.textContent = roleVal || "Not set yet";
    briefFormat.textContent = `${roundVal} · ${styleVal} · ${durVal}`;
  }
  form.addEventListener("input", syncBrief);
  form.addEventListener("change", syncBrief);
  syncBrief();

  // --- Resume Counter ---
  function updateCount() {
    resumeCount.textContent = String(resumeInput.value.length);
  }
  resumeInput.addEventListener("input", updateCount);
  updateCount();

  // --- Pre-Call AI Resume & Credibility Scan ---
  async function runResumePrecheck() {
    const text = resumeInput.value.trim();
    if (text.length < 20) {
      precheckEmpty.hidden = false;
      precheckEmpty.textContent = "Add at least 20 characters of resume text to scan.";
      precheckResults.hidden = true;
      return;
    }
    precheckBtn.disabled = true;
    precheckLoader.hidden = false;
    precheckEmpty.hidden = true;
    // J4: Hide old results while a new scan runs so a failed scan never leaves stale data showing.
    precheckResults.hidden = true;
    try {
      const resp = await fetch("/verify-resume", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: roleInput.value.trim(), resume_text: text }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        precheckEmpty.hidden = false;
        precheckEmpty.textContent = err.detail || "Pre-check unavailable right now—you can still start your call.";
        return;
      }
      const data = await resp.json();
      const flags = Array.isArray(data.verification_flags) ? data.verification_flags : [];
      const claims = Array.isArray(data.claims_to_probe) ? data.claims_to_probe : [];

      precheckFlags.replaceChildren();
      flags.forEach((f) => {
        const li = document.createElement("li");
        li.textContent = f;
        precheckFlags.appendChild(li);
      });
      precheckFlagsWrap.hidden = flags.length === 0;

      precheckClaims.replaceChildren();
      claims.forEach((c) => {
        const li = document.createElement("li");
        li.textContent = c;
        precheckClaims.appendChild(li);
      });
      precheckClaimsWrap.hidden = claims.length === 0;

      if (flags.length === 0 && claims.length === 0) {
        precheckEmpty.hidden = false;
        precheckEmpty.textContent = "Nothing specific to flag—ready to launch your call!";
        precheckResults.hidden = true;
      } else {
        precheckResults.hidden = false;
      }
    } catch {
      precheckEmpty.hidden = false;
      precheckEmpty.textContent = "Pre-check skipped due to network error—you can still call.";
    } finally {
      precheckLoader.hidden = true;
      precheckBtn.disabled = false;
    }
  }
  precheckBtn.addEventListener("click", runResumePrecheck);

  // --- PDF / TXT Resume Upload (I3: raw body + loading spinner locking Call Me Now) ---
  fileInput.addEventListener("change", async () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    isUploadingPdf = true;
    button.disabled = true;
    pdfLoader.hidden = false;
    pdfLoaderText.textContent = `Extracting "${file.name}" in isolated sandbox...`;
    uploadStatus.textContent = "";
    try {
      const resp = await fetch("/extract-resume", {
        method: "POST",
        headers: { "Content-Type": file.type || "application/octet-stream" },
        body: file,
      });
      const data = await resp.json();
      if (!resp.ok) {
        uploadStatus.textContent = data.detail || "Could not read that file.";
        return;
      }
      resumeInput.value = data.text || "";
      updateCount();
      // J7: Do not auto-send resume to Gemini on upload; let the user click Scan Now or Call Me Now.
      uploadStatus.textContent = data.truncated
        ? "Resume loaded (trimmed to 8,000 characters). Original file discarded. Click Scan Now to preview claims."
        : "Resume loaded into box. Original file discarded. Click Scan Now to preview claims.";
    } catch {
      uploadStatus.textContent = "Upload failed. Try pasting text instead.";
    } finally {
      isUploadingPdf = false;
      pdfLoader.hidden = true;
      button.disabled = false;
      fileInput.value = "";
    }
  });

  // --- Optional Browser Mic (Web Speech API) ---
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (SpeechRec) {
    micButton.hidden = false;
    let recognition = null;
    let listening = false;
    micButton.addEventListener("click", () => {
      if (listening && recognition) {
        recognition.stop();
        return;
      }
      recognition = new SpeechRec();
      recognition.lang = "en-US";
      recognition.continuous = true;
      recognition.interimResults = false;
      recognition.onstart = () => {
        listening = true;
        micButton.classList.add("recording");
        micButton.setAttribute("aria-pressed", "true");
        micLabel.textContent = "Stop Mic";
      };
      recognition.onresult = (event) => {
        let added = "";
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          if (event.results[i].isFinal) {
            added += `${event.results[i][0].transcript.trim()} `;
          }
        }
        if (added) {
          const sep = resumeInput.value && !resumeInput.value.endsWith(" ") ? " " : "";
          resumeInput.value = (resumeInput.value + sep + added.trim()).slice(0, MAX_RESUME_CHARS);
          updateCount();
        }
      };
      recognition.onend = () => {
        listening = false;
        micButton.classList.remove("recording");
        micButton.setAttribute("aria-pressed", "false");
        micLabel.textContent = "Speak with Mic";
      };
      recognition.onerror = () => {
        uploadStatus.textContent = "Mic unavailable—typing or file upload always works.";
      };
      recognition.start();
    });
  }

  // --- Helpers ---
  function fmtTime(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
  }

  function showFormMessage(text, isError) {
    message.hidden = false;
    message.textContent = text;
    message.classList.toggle("error", Boolean(isError));
  }

  function setStepper(activeIndex) {
    stepperItems.forEach((el, idx) => {
      el.classList.toggle("done", idx < activeIndex);
      el.classList.toggle("active", idx === activeIndex);
    });
  }

  function playClip(startSec, endSec, label) {
    if (!audioEl.src) return;
    clipStopAt = endSec > startSec ? endSec : null;
    audioEl.currentTime = Math.max(0, startSec);
    audioEl.play().catch(() => {});
    clipIndicator.textContent = `Playing clip ${fmtTime(startSec)} – ${fmtTime(endSec)} · ${label}`;
    audioDeck.scrollIntoView({ behavior: scrollBehavior(), block: "nearest" });
  }

  audioEl.addEventListener("timeupdate", () => {
    if (clipStopAt !== null && audioEl.currentTime >= clipStopAt) {
      audioEl.pause();
      clipStopAt = null;
      clipIndicator.textContent = "Clip finished · Left: You · Right: AI Interviewer";
    }
  });

  // --- Delete Recording (H2) ---
  deleteAudioBtn.addEventListener("click", async () => {
    const sid = activeSessionId;
    if (!sid) return;
    deleteAudioBtn.disabled = true;
    deleteAudioBtn.textContent = "Deleting...";
    try {
      const resp = await fetch(`/sessions/${sid}/audio`, { method: "DELETE" });
      if (sid !== activeSessionId) return;
      if (resp.ok) {
        audioEl.pause();
        audioEl.removeAttribute("src");
        audioEl.load();
        audioDeck.hidden = true;
        audioDeletedNote.hidden = false;
        audioDeletedNote.textContent = "Recording permanently deleted from Cloud Storage.";
        playWeakestBtn.hidden = true;
        document.querySelectorAll(".moment-clip-btn").forEach((b) => { b.hidden = true; });
      } else {
        const err = await resp.json().catch(() => ({}));
        clipIndicator.textContent = err.detail || "Could not delete recording right now. Try again.";
      }
    } catch {
      clipIndicator.textContent = "Network error while deleting recording. Try again.";
    } finally {
      deleteAudioBtn.disabled = false;
      deleteAudioBtn.textContent = "Delete Recording";
    }
  });

  // --- Render Report ---
  function setMetric(idPrefix, value) {
    const val = Math.max(0, Math.min(100, Number(value) || 0));
    const numEl = document.getElementById(`m-${idPrefix}`);
    const barEl = document.getElementById(`bar-${idPrefix}`);
    if (numEl) numEl.textContent = `${val}/100`;
    if (barEl) barEl.style.width = `${val}%`;
  }

  function renderReport(session) {
    const report = session.report;
    if (!report) return;

    reportRoot.hidden = false;
    reportScore.textContent = String(report.overall_score ?? "--");
    reportVerdict.textContent = report.verdict || "Completed";
    reportSummary.textContent = report.summary || "";

    const auth = report.authenticity_signal || {};
    const level = auth.level || "Medium";
    authLevel.textContent = level;
    authLevel.className = "auth-badge";
    if (level === "Medium") authLevel.classList.add("medium");
    if (level === "Needs Deeper Probing") authLevel.classList.add("low");
    authExplanation.textContent = auth.explanation || "";

    const m = report.metrics || {};
    setMetric("technical", m.technical_depth);
    setMetric("evidence", m.concrete_evidence);
    setMetric("clarity", m.clarity_conciseness);
    setMetric("resilience", m.followup_resilience);

    const weak = report.weakest_question || {};
    if (weak.question) {
      weakestCard.hidden = false;
      weakestQuestion.textContent = weak.question;
      weakestWhy.textContent = weak.why_weak || "";
      if (session.has_recording && weak.start_sec !== null && weak.end_sec !== null) {
        playWeakestBtn.hidden = false;
        playWeakestBtn.textContent = `▶ Replay ${fmtTime(weak.start_sec)} – ${fmtTime(weak.end_sec)}`;
        playWeakestBtn.onclick = () => playClip(weak.start_sec, weak.end_sec, "Weakest Exchange");
      } else {
        playWeakestBtn.hidden = true;
      }
    } else {
      weakestCard.hidden = true;
    }

    momentsList.replaceChildren();
    (report.moments || []).forEach((item) => {
      const card = document.createElement("article");
      card.className = "moment-card";
      const head = document.createElement("div");
      head.className = "moment-head";

      const title = document.createElement("h4");
      title.className = "moment-title";
      title.textContent = item.title || "Key Moment";
      head.appendChild(title);

      if (session.has_recording) {
        const clipBtn = document.createElement("button");
        clipBtn.type = "button";
        clipBtn.className = "clip-btn moment-clip-btn";
        clipBtn.textContent = `▶ ${fmtTime(item.start_sec)} – ${fmtTime(item.end_sec)}`;
        clipBtn.addEventListener("click", () => playClip(item.start_sec, item.end_sec, item.title));
        head.appendChild(clipBtn);
      }

      card.appendChild(head);
      if (item.strength) {
        const p = document.createElement("p");
        p.className = "moment-row";
        const b = document.createElement("strong");
        b.textContent = "What landed: ";
        p.append(b, item.strength);
        card.appendChild(p);
      }
      if (item.gap) {
        const p = document.createElement("p");
        p.className = "moment-row";
        const b = document.createElement("strong");
        b.textContent = "Gap: ";
        p.append(b, item.gap);
        card.appendChild(p);
      }
      if (item.coaching_tip) {
        const tip = document.createElement("p");
        tip.className = "moment-tip";
        tip.textContent = `Coach tip: ${item.coaching_tip}`;
        card.appendChild(tip);
      }
      momentsList.appendChild(card);
    });

    hmBadge.textContent = "Live Post-Call Summary";
    hmCandidate.textContent = session.candidate_name || "Practice Candidate";
    hmRole.textContent = session.role || "Role";
    hmRound.textContent = `${session.round || ""} · ${session.difficulty || ""}`;
    hmAuth.textContent = level;
    // T6: Clear any previous screening recording when a practice report loads.
    if (hmAudioWrap && hmAudio) {
      hmAudioWrap.hidden = true;
      hmAudio.pause();
      hmAudio.removeAttribute("src");
      hmAudio.load();
    }
    if (Array.isArray(report.hiring_manager_notes) && report.hiring_manager_notes.length) {
      hmNotes.replaceChildren();
      report.hiring_manager_notes.forEach((note) => {
        const li = document.createElement("li");
        li.textContent = note;
        hmNotes.appendChild(li);
      });
    }
  }

  function ensureAudioLoaded(sessionId, hasRecording) {
    if (!hasRecording || audioLoadedForSession === sessionId) return;
    audioLoadedForSession = sessionId;
    audioDeletedNote.hidden = true;
    audioDeck.hidden = false;
    audioEl.src = `/sessions/${sessionId}/audio`;
  }

  // --- Sequential Polling (H1, H9) ---
  function stopPolling() {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  function scheduleNextPoll(sid) {
    if (sid !== activeSessionId) return;
    stopPolling();
    pollTimer = setTimeout(() => pollSession(sid), POLL_MS);
  }

  async function pollSession(sid) {
    if (!sid || sid !== activeSessionId) return;
    let shouldContinue = true;
    try {
      const resp = await fetch(`/session-status/${sid}`);
      if (sid !== activeSessionId) return;
      if (resp.ok) {
        const data = await resp.json();
        if (sid !== activeSessionId) return;
        const st = data.status;
        const rep = data.report_status || "none";

        if (data.has_recording) ensureAudioLoaded(sid, true);

        if (rep === "ready") {
          setStepper(4);
          analyzingCard.hidden = true;
          missionBadge.textContent = "Report Ready";
          missionTitle.textContent = "Your Interview Coaching Report";
          missionMessage.textContent = "Listen to your stereo recording below or click any moment to replay that clip.";
          newSessionBtn.hidden = false;
          shouldContinue = false;
          const fullResp = await fetch(`/sessions/${sid}/report`);
          if (sid === activeSessionId && fullResp.ok) {
            const full = await fullResp.json();
            if (sid === activeSessionId) {
              ensureAudioLoaded(sid, full.has_recording);
              renderReport(full);
            }
          }
        } else if (rep === "failed") {
          setStepper(3);
          analyzingCard.hidden = true;
          missionBadge.textContent = "Call Completed";
          missionTitle.textContent = "Call finished";
          missionMessage.textContent = data.has_recording
            ? "Your stereo recording is ready above, but automated grading failed for this call."
            : "Call finished, but automated grading could not be generated.";
          newSessionBtn.hidden = false;
          shouldContinue = false;
        } else if (rep === "analyzing") {
          if (!analyzingSince) analyzingSince = Date.now();
          if (Date.now() - analyzingSince > MAX_ANALYZING_MS) {
            setStepper(3);
            analyzingCard.hidden = true;
            missionBadge.textContent = "Analysis Timed Out";
            missionTitle.textContent = "Report took too long to generate";
            missionMessage.textContent = "The server may have restarted while grading. Please try a new practice call.";
            newSessionBtn.hidden = false;
            shouldContinue = false;
          } else {
            setStepper(2);
            analyzingCard.hidden = false;
            analyzingTitle.textContent = "Building Your Coaching Report...";
            analyzingSub.textContent = "Gemini is evaluating your stereo recording (~10–15 seconds).";
            missionBadge.textContent = "Gemini Evaluating";
            missionTitle.textContent = "Analyzing your interview...";
            missionMessage.textContent = "Hold tight—your score, clips, and Hiring Manager notes will appear right here automatically.";
          }
        } else if (rep === "pending" && st === "completed") {
          if (!analyzingSince) analyzingSince = Date.now();
          if (Date.now() - analyzingSince > MAX_ANALYZING_MS) {
            setStepper(3);
            analyzingCard.hidden = true;
            missionBadge.textContent = "Analysis Timed Out";
            missionTitle.textContent = "Report did not finish";
            missionMessage.textContent = "Please try starting a new practice call.";
            newSessionBtn.hidden = false;
            shouldContinue = false;
          } else {
            setStepper(2);
            analyzingCard.hidden = false;
            analyzingTitle.textContent = "Saving Your Stereo Recording...";
            analyzingSub.textContent = "Preparing your audio tracks for Gemini evaluation.";
            missionBadge.textContent = "Saving Audio";
            missionTitle.textContent = "Wrapping up your recording...";
            missionMessage.textContent = "Preparing your stereo audio for Gemini evaluation.";
          }
        } else if (st === "reserved" || st === "dialing" || st === "ringing") {
          setStepper(0);
          analyzingCard.hidden = true;
          missionTitle.textContent = "Ringing your phone...";
          missionMessage.textContent = "Answer your phone and press 1 to begin the AI interview.";
        } else if (st === "answered" || st === "interviewing") {
          setStepper(1);
          analyzingCard.hidden = true;
          missionTitle.textContent = "Live interview in progress";
          missionMessage.textContent = "Speak naturally—interrupt anytime. Your report will appear right here when you hang up.";
        } else if (st === "completed") {
          if (!completedNoneSince) completedNoneSince = Date.now();
          if (Date.now() - completedNoneSince < COMPLETED_GRACE_MS) {
            setStepper(2);
            analyzingCard.hidden = false;
            analyzingTitle.textContent = "Finalizing Your Call...";
            analyzingSub.textContent = "Checking for your stereo recording and starting Gemini evaluation...";
            missionBadge.textContent = "Finalizing";
            missionTitle.textContent = "Finalizing your call...";
            missionMessage.textContent = "Checking for your recording and coaching report...";
          } else {
            setStepper(3);
            analyzingCard.hidden = true;
            missionBadge.textContent = "Call Completed";
            missionTitle.textContent = "Call finished";
            missionMessage.textContent = data.has_recording
              ? "Your stereo recording is ready above. Coaching summary was not generated for this short call."
              : "Call ended before enough audio was captured for a report.";
            newSessionBtn.hidden = false;
            shouldContinue = false;
          }
        } else if (st === "busy" || st === "no_answer" || st === "failed" || st === "canceled") {
          analyzingCard.hidden = true;
          missionBadge.textContent = "Call Ended";
          missionTitle.textContent = `Call did not connect (${st.replace("_", " ")})`;
          missionMessage.textContent = "Check your phone signal and try starting a new practice call.";
          newSessionBtn.hidden = false;
          shouldContinue = false;
        }
      }
    } catch {
      // Keep polling silently on transient network hiccups
    }
    if (shouldContinue && sid === activeSessionId) {
      scheduleNextPoll(sid);
    }
  }

  newSessionBtn.addEventListener("click", () => {
    stopPolling();
    activeSessionId = null;
    audioLoadedForSession = null;
    completedNoneSince = null;
    analyzingSince = null;
    clipStopAt = null;
    audioEl.pause();
    audioEl.removeAttribute("src");
    audioEl.load();
    liveMission.hidden = true;
    analyzingCard.hidden = true;
    setupCard.hidden = false;
    siteHero.hidden = false;
    reportRoot.hidden = true;
    audioDeck.hidden = true;
    audioDeletedNote.hidden = true;
    newSessionBtn.hidden = true;
    button.disabled = false;
  });

  // --- Confirmation Modal Flow (K3: disable cancel/Esc while dialing) ---
  function closeConfirmModal(force) {
    if (isDialing && !force) return;
    confirmModal.hidden = true;
    pendingCallPayload = null;
    confirmCancelBtn.disabled = false;
    confirmDialBtn.disabled = false;
    confirmDialBtn.textContent = "Confirm & Ring My Phone";
  }

  confirmCancelBtn.addEventListener("click", () => closeConfirmModal(false));
  confirmModal.addEventListener("click", (e) => {
    if (e.target === confirmModal) closeConfirmModal(false);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !confirmModal.hidden) closeConfirmModal(false);
  });

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (isUploadingPdf) {
      showFormMessage("Please wait for your PDF resume to finish loading.", true);
      return;
    }
    message.hidden = true;
    const fd = new FormData(form);
    const payload = {
      request_id: crypto.randomUUID(),
      candidate_name: String(fd.get("candidate_name") || "").trim(),
      role: String(fd.get("role") || "").trim(),
      round: String(fd.get("round") || "recruiter"),
      difficulty: String(fd.get("difficulty") || "hard"),
      duration_seconds: Number(fd.get("duration_seconds") || 300),
      topics: String(fd.get("topics") || "").trim(),
      resume_text: String(fd.get("resume_text") || "").trim(),
      phone: String(fd.get("phone") || "").trim(),
      consent: fd.get("consent") === "on",
    };

    pendingCallPayload = payload;
    confirmPhoneDisplay.textContent = payload.phone;
    confirmRole.textContent = payload.role;
    const rLabel = ROUND_LABELS[payload.round] || payload.round;
    const sLabel = STYLE_LABELS[payload.difficulty] || payload.difficulty;
    const dLabel = payload.duration_seconds === 90 ? "90 sec" : "5 min";
    confirmSession.textContent = `${rLabel} · ${sLabel} · ${dLabel}`;
    confirmModal.hidden = false;
    confirmDialBtn.focus();
  });

  confirmDialBtn.addEventListener("click", async () => {
    if (!pendingCallPayload || isDialing) return;
    const payload = pendingCallPayload;
    isDialing = true;
    confirmCancelBtn.disabled = true;
    confirmDialBtn.disabled = true;
    confirmDialBtn.textContent = "Dialing...";
    button.disabled = true;

    try {
      const resp = await fetch("/outbound-call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      isDialing = false;
      closeConfirmModal(true);
      if (!resp.ok) {
        showFormMessage(data.detail || "Could not start the call.", true);
        button.disabled = false;
        return;
      }

      activeSessionId = data.session_id;
      audioLoadedForSession = null;
      completedNoneSince = null;
      analyzingSince = null;
      setupCard.hidden = true;
      siteHero.hidden = true;
      liveMission.hidden = false;
      analyzingCard.hidden = true;
      reportRoot.hidden = true;
      audioDeck.hidden = true;
      audioDeletedNote.hidden = true;
      newSessionBtn.hidden = false;
      setStepper(0);
      missionBadge.textContent = "Live Session";
      missionTitle.textContent = "Dialing your phone...";
      missionMessage.textContent = "Pick up and press 1 to start your AI practice interview.";
      liveMission.scrollIntoView({ behavior: "auto" });
      stopPolling();
      pollSession(activeSessionId);
    } catch {
      isDialing = false;
      closeConfirmModal(true);
      showFormMessage("Network error. Please try again.", true);
      button.disabled = false;
    }
  });

  // =========================================================================
  // Hiring Manager Multi-Associate Scheduler & Live Pipeline (P1-P6, R27-28)
  // =========================================================================
  const HR_STORAGE_KEY = "hireprep_hr_pipeline_v1";
  const MAX_HR_ASSOCIATES = 5;
  const RESERVED_STUCK_MS = 120000;
  const HR_TERMINAL = new Set([
    "canceled",
    "missed",
    "expired",
    "failed",
    "busy",
    "no_answer",
  ]);

  const hrForm = document.getElementById("hr-form");
  const hrAccessCode = document.getElementById("hr-access-code");
  const hrOrganizer = document.getElementById("hr-organizer");
  const hrRoleInput = document.getElementById("hr-role-input");
  const hrRoundSelect = document.getElementById("hr-round-select");
  const hrStyleSelect = document.getElementById("hr-style-select");
  const hrDurationSelect = document.getElementById("hr-duration-select");
  const hrTopicsInput = document.getElementById("hr-topics-input");
  const hrAssocCount = document.getElementById("hr-assoc-count");
  const hrAddAssocBtn = document.getElementById("hr-add-associate-btn");
  const hrAssocList = document.getElementById("hr-associates-list");
  const hrSubmitBtn = document.getElementById("hr-submit-btn");
  const hrFormMessage = document.getElementById("hr-form-message");
  const hrPipelineList = document.getElementById("hr-pipeline-list");
  const hrPipelineEmpty = document.getElementById("hr-pipeline-empty");
  const hrClearFinishedBtn = document.getElementById("hr-clear-finished-btn");
  const hmAudioWrap = document.getElementById("hm-audio-wrap");
  const hmAudio = document.getElementById("hm-audio");

  let hrRows = [];
  let hrPipeline = [];
  let hrPollTimer = null;

  function loadHrPipeline() {
    try {
      const raw = sessionStorage.getItem(HR_STORAGE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  function saveHrPipeline() {
    try {
      // P6: Store only session_id, display name, role, and status (NEVER phone numbers!).
      const safe = hrPipeline.map((p) => ({
        session_id: p.session_id,
        name: p.name,
        role: p.role,
        status: p.status,
        report_status: p.report_status,
        has_recording: p.has_recording,
        scheduled_for: p.scheduled_for,
        reserved_since: p.reserved_since || null,
        stuck_reserved: Boolean(p.stuck_reserved),
        completed_none_since: p.completed_none_since || null,
        completed_no_summary: Boolean(p.completed_no_summary),
        analyzing_since: p.analyzing_since || null,
        analyzing_timed_out: Boolean(p.analyzing_timed_out),
      }));
      sessionStorage.setItem(HR_STORAGE_KEY, JSON.stringify(safe));
    } catch {
      // sessionStorage may be disabled in private mode
    }
  }

  function createAssocRow() {
    if (hrRows.length >= MAX_HR_ASSOCIATES) return;
    const row = {
      id: crypto.randomUUID(),
      requestId: crypto.randomUUID(),
      scheduledSessionId: null,
      el: null,
    };
    const card = document.createElement("div");
    card.className = "assoc-card";

    const head = document.createElement("div");
    head.className = "assoc-card-head";
    const title = document.createElement("span");
    title.className = "assoc-title";
    head.appendChild(title);

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "mini-btn";
    removeBtn.textContent = "Remove";
    removeBtn.addEventListener("click", () => {
      if (hrRows.length <= 1) return;
      hrRows = hrRows.filter((r) => r.id !== row.id);
      card.remove();
      refreshAssocHeaders();
    });
    head.appendChild(removeBtn);
    card.appendChild(head);

    const pair1 = document.createElement("div");
    pair1.className = "pair";

    const fField = document.createElement("div");
    fField.className = "field";
    const fLabel = document.createElement("label");
    fLabel.htmlFor = `assoc-${row.id}-first`;
    fLabel.textContent = "First name";
    const fInput = document.createElement("input");
    fInput.id = fLabel.htmlFor;
    fInput.name = "first_name";
    fInput.maxLength = 30;
    fInput.required = true;
    fInput.placeholder = "Jordan";
    fField.append(fLabel, fInput);

    const lField = document.createElement("div");
    lField.className = "field";
    const lLabel = document.createElement("label");
    lLabel.htmlFor = `assoc-${row.id}-last`;
    lLabel.textContent = "Last name (optional)";
    const lInput = document.createElement("input");
    lInput.id = lLabel.htmlFor;
    lInput.name = "last_name";
    lInput.maxLength = 30;
    lInput.placeholder = "Vance";
    lField.append(lLabel, lInput);
    pair1.append(fField, lField);
    card.appendChild(pair1);

    const pair2 = document.createElement("div");
    pair2.className = "pair";

    const pField = document.createElement("div");
    pField.className = "field";
    const pLabel = document.createElement("label");
    pLabel.htmlFor = `assoc-${row.id}-phone`;
    pLabel.textContent = "Phone (+1 US)";
    const pInput = document.createElement("input");
    pInput.id = pLabel.htmlFor;
    pInput.type = "tel";
    pInput.name = "phone";
    pInput.maxLength = 32;
    pInput.required = true;
    pInput.placeholder = "+1 404 555 0123";
    pField.append(pLabel, pInput);

    const dField = document.createElement("div");
    dField.className = "field";
    const dLabel = document.createElement("label");
    dLabel.htmlFor = `assoc-${row.id}-delay`;
    dLabel.textContent = "Schedule";
    const dSelect = document.createElement("select");
    dSelect.id = dLabel.htmlFor;
    dSelect.name = "delay_seconds";
    [
      ["0", "Call Now (queued)"],
      ["60", "In 1 minute"],
      ["120", "In 2 minutes"],
      ["300", "In 5 minutes"],
      ["900", "In 15 minutes"],
    ].forEach(([val, lbl]) => {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = lbl;
      dSelect.appendChild(opt);
    });
    dField.append(dLabel, dSelect);
    pair2.append(pField, dField);
    card.appendChild(pair2);

    const rField = document.createElement("div");
    rField.className = "field";
    const rLabel = document.createElement("label");
    rLabel.htmlFor = `assoc-${row.id}-resume`;
    rLabel.textContent = "Resume / background notes (optional)";
    const rArea = document.createElement("textarea");
    rArea.id = rLabel.htmlFor;
    rArea.name = "resume_text";
    rArea.rows = 3;
    rArea.maxLength = MAX_RESUME_CHARS;
    rArea.placeholder = "Paste candidate highlights for resume-anchored screening...";
    rField.append(rLabel, rArea);
    card.appendChild(rField);

    const msgEl = document.createElement("p");
    msgEl.className = "assoc-error";
    msgEl.hidden = true;
    card.appendChild(msgEl);

    // Reset request_id if user edits the phone/name after an earlier scheduled call
    [fInput, lInput, pInput, dSelect].forEach((inp) => {
      inp.addEventListener("input", () => {
        if (row.scheduledSessionId) {
          row.scheduledSessionId = null;
          row.requestId = crypto.randomUUID();
        }
      });
    });

    row.el = card;
    row.inputs = { fInput, lInput, pInput, dSelect, rArea, msgEl, title, removeBtn };
    hrRows.push(row);
    hrAssocList.appendChild(card);
    refreshAssocHeaders();
  }

  function refreshAssocHeaders() {
    hrAssocCount.textContent = String(hrRows.length);
    hrAddAssocBtn.disabled = hrRows.length >= MAX_HR_ASSOCIATES;
    hrRows.forEach((r, idx) => {
      r.inputs.title.textContent = `Associate #${idx + 1}`;
      r.inputs.removeBtn.hidden = hrRows.length <= 1;
    });
  }

  if (hrAddAssocBtn) {
    hrAddAssocBtn.addEventListener("click", createAssocRow);
    createAssocRow();
  }

  function setAssocRowLocked(row, locked) {
    row.locked = locked;
    const { fInput, lInput, pInput, dSelect, rArea, removeBtn } = row.inputs;
    fInput.disabled = locked;
    lInput.disabled = locked;
    pInput.disabled = locked;
    dSelect.disabled = locked;
    rArea.disabled = locked;
    removeBtn.disabled = locked;
  }

  function hrStatusDisplay(item) {
    if (item.stuck_reserved) return { text: "We couldn't confirm this call", cls: "err" };
    if (item.completed_no_summary) return { text: "Call ended, no summary", cls: "warn" };
    if (item.analyzing_timed_out) return { text: "Summary timed out", cls: "err" };
    if (item.report_status === "ready") return { text: "Summary Ready", cls: "done" };
    if (item.report_status === "analyzing") return { text: "Analyzing Audio", cls: "warn" };
    if (item.report_status === "failed") return { text: "Call Ended (No Summary)", cls: "warn" };
    const st = item.status || "scheduled";
    if (st === "scheduled") {
      if (item.scheduled_for) {
        const ms = Date.parse(item.scheduled_for) - Date.now();
        if (ms > 1000) return { text: `Scheduled (${fmtTime(ms / 1000)})`, cls: "" };
        return { text: "Waiting for a line...", cls: "warn" };
      }
      return { text: "Scheduled", cls: "" };
    }
    if (st === "reserved") return { text: "Starting Call...", cls: "warn" };
    if (st === "dialing" || st === "ringing") return { text: "Ringing...", cls: "warn" };
    if (st === "answered" || st === "interviewing") return { text: "Live Screening", cls: "done" };
    if (st === "completed") return { text: "Finalizing...", cls: "warn" };
    if (st === "canceled") return { text: "Canceled", cls: "err" };
    if (st === "missed") return { text: "Missed (Lines Busy)", cls: "err" };
    if (st === "expired") return { text: "Expired", cls: "err" };
    return { text: st.replace("_", " "), cls: "err" };
  }

  function isHrTerminal(item) {
    if (item.stuck_reserved || item.completed_no_summary || item.analyzing_timed_out) return true;
    if (item.report_status === "ready" || item.report_status === "failed") return true;
    return HR_TERMINAL.has(item.status);
  }

  async function viewHrSummary(sessionId) {
    try {
      const resp = await fetch(`/sessions/${sessionId}/report`);
      if (!resp.ok) return;
      const session = await resp.json();
      const report = session.report || {};
      const auth = report.authenticity_signal || {};

      // P5: Never show overall score/verdict as a hiring recommendation on screening summaries!
      hmBadge.textContent = "Screening Summary · Human Review Required";
      hmCandidate.textContent = session.candidate_name || "Associate";
      hmRole.textContent = session.role || "Role";
      hmRound.textContent = `${ROUND_LABELS[session.round] || session.round} · ${STYLE_LABELS[session.difficulty] || session.difficulty}`;
      hmAuth.textContent = auth.level || "N/A";

      if (session.has_recording) {
        hmAudioWrap.hidden = false;
        hmAudio.src = `/sessions/${sessionId}/audio`;
      } else {
        hmAudioWrap.hidden = true;
        hmAudio.removeAttribute("src");
      }

      hmNotes.replaceChildren();
      const notes = Array.isArray(report.hiring_manager_notes) ? report.hiring_manager_notes : [];
      if (notes.length) {
        notes.forEach((n) => {
          const li = document.createElement("li");
          li.textContent = n;
          hmNotes.appendChild(li);
        });
      } else {
        const li = document.createElement("li");
        li.textContent = "No notes generated for this call. Review the recording directly.";
        hmNotes.appendChild(li);
      }
      document.getElementById("hr-summary-card").scrollIntoView({ behavior: scrollBehavior() });
    } catch {
      // Ignore transient fetch errors
    }
  }

  function renderHrPipeline() {
    hrPipelineList.replaceChildren();
    if (!hrPipeline.length) {
      hrPipelineList.appendChild(hrPipelineEmpty);
      hrPipelineEmpty.hidden = false;
      hrClearFinishedBtn.hidden = true;
      return;
    }
    hrPipelineEmpty.hidden = true;
    hrClearFinishedBtn.hidden = !hrPipeline.some(isHrTerminal);

    hrPipeline.forEach((item) => {
      const row = document.createElement("div");
      row.className = "pipe-row";

      const info = document.createElement("div");
      const nameEl = document.createElement("p");
      nameEl.className = "pipe-name";
      nameEl.textContent = item.name || "Associate";
      const metaEl = document.createElement("p");
      metaEl.className = "pipe-meta";
      metaEl.textContent = item.role || "";
      info.append(nameEl, metaEl);
      if (item.cancel_error) {
        const errEl = document.createElement("p");
        errEl.className = "assoc-error";
        errEl.textContent = item.cancel_error;
        info.appendChild(errEl);
      }

      const actions = document.createElement("div");
      actions.className = "pipe-actions";

      const badge = document.createElement("span");
      const disp = hrStatusDisplay(item);
      badge.className = `pipe-badge ${disp.cls}`.trim();
      badge.textContent = disp.text;
      actions.appendChild(badge);

      if (item.status === "scheduled" && !item.stuck_reserved) {
        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "danger-btn";
        cancelBtn.textContent = "Cancel";
        cancelBtn.addEventListener("click", async () => {
          item.cancel_error = "";
          const code = (hrAccessCode && hrAccessCode.value.trim()) || "";
          if (!code) {
            item.cancel_error = "Enter the Recruiter access code on the left to cancel.";
            renderHrPipeline();
            return;
          }
          cancelBtn.disabled = true;
          try {
            const resp = await fetch(`/hr/cancel-scheduled/${item.session_id}`, {
              method: "POST",
              headers: { "X-HR-Access-Code": code },
            });
            if (resp.ok) {
              item.status = "canceled";
              item.cancel_error = "";
            } else {
              const err = await resp.json().catch(() => ({}));
              item.cancel_error = err.detail || "Already dialing.";
            }
          } catch {
            item.cancel_error = "Couldn't cancel. This call may still go out.";
          } finally {
            saveHrPipeline();
            renderHrPipeline();
          }
        });
        actions.appendChild(cancelBtn);
      }

      if (item.report_status === "ready") {
        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "clip-btn";
        viewBtn.textContent = "View Summary";
        viewBtn.addEventListener("click", () => viewHrSummary(item.session_id));
        actions.appendChild(viewBtn);
      }

      row.append(info, actions);
      hrPipelineList.appendChild(row);
    });
  }

  async function pollHrPipeline() {
    const active = hrPipeline.filter((p) => !isHrTerminal(p));
    if (!active.length) {
      hrPollTimer = null;
      return;
    }
    for (const item of active) {
      try {
        const resp = await fetch(`/session-status/${item.session_id}`);
        if (!resp.ok) continue;
        const data = await resp.json();
        item.status = data.status;
        item.report_status = data.report_status || "none";
        item.has_recording = Boolean(data.has_recording);
        if (data.scheduled_for) item.scheduled_for = data.scheduled_for;

        if (item.status === "reserved") {
          if (!item.reserved_since) item.reserved_since = Date.now();
          if (Date.now() - item.reserved_since > RESERVED_STUCK_MS) {
            item.stuck_reserved = true;
          }
        } else {
          item.reserved_since = null;
        }

        // T1: Apply the same 20s grace for completed+none and 3m cap for pending/analyzing.
        if (item.status === "completed" && item.report_status === "none") {
          if (!item.completed_none_since) item.completed_none_since = Date.now();
          if (Date.now() - item.completed_none_since >= COMPLETED_GRACE_MS) {
            item.completed_no_summary = true;
          }
        } else {
          item.completed_none_since = null;
        }

        if (
          item.report_status === "analyzing" ||
          (item.report_status === "pending" && item.status === "completed")
        ) {
          if (!item.analyzing_since) item.analyzing_since = Date.now();
          if (Date.now() - item.analyzing_since > MAX_ANALYZING_MS) {
            item.analyzing_timed_out = true;
          }
        } else {
          item.analyzing_since = null;
        }
      } catch {
        // Ignore transient errors
      }
    }
    saveHrPipeline();
    renderHrPipeline();
    if (hrPipeline.some((p) => !isHrTerminal(p))) {
      hrPollTimer = setTimeout(pollHrPipeline, POLL_MS);
    } else {
      hrPollTimer = null;
    }
  }

  function ensureHrPolling() {
    if (!hrPollTimer && hrPipeline.some((p) => !isHrTerminal(p))) {
      hrPollTimer = setTimeout(pollHrPipeline, 1000);
    }
  }

  if (hrClearFinishedBtn) {
    hrClearFinishedBtn.addEventListener("click", () => {
      hrPipeline = hrPipeline.filter((p) => !isHrTerminal(p));
      saveHrPipeline();
      renderHrPipeline();
    });
  }

  if (hrForm) {
    hrForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      hrSubmitBtn.disabled = true;
      hrFormMessage.hidden = true;

      let scheduledCount = 0;
      let errorCount = 0;

      // Send associates one at a time, each with their own persistent request_id (R28).
      for (const row of hrRows) {
        const { fInput, lInput, pInput, dSelect, rArea, msgEl } = row.inputs;
        msgEl.hidden = true;
        if (row.scheduledSessionId) continue;

        const payload = {
          request_id: row.requestId,
          access_code: hrAccessCode.value.trim(),
          organizer_name: hrOrganizer.value.trim(),
          first_name: fInput.value.trim(),
          last_name: lInput.value.trim(),
          role: hrRoleInput.value.trim(),
          round: hrRoundSelect.value,
          difficulty: hrStyleSelect.value,
          duration_seconds: Number(hrDurationSelect.value || 300),
          topics: hrTopicsInput.value.trim(),
          resume_text: rArea.value.trim(),
          phone: pInput.value.trim(),
          delay_seconds: Number(dSelect.value || 0),
          consent: true,
        };

        try {
          const resp = await fetch("/hr/schedule-call", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
          const data = await resp.json().catch(() => ({}));
          setAssocRowLocked(row, false);
          if (!resp.ok) {
            errorCount += 1;
            msgEl.className = "assoc-error";
            msgEl.textContent = data.detail || "Could not schedule this associate.";
            msgEl.hidden = false;
            continue;
          }

          scheduledCount += 1;
          row.scheduledSessionId = data.session_id;
          msgEl.className = "assoc-ok";
          msgEl.textContent = "Scheduled! Watch live progress in the Screening Pipeline.";
          msgEl.hidden = false;

          const fullName = `${payload.first_name} ${payload.last_name}`.trim();
          if (!hrPipeline.some((p) => p.session_id === data.session_id)) {
            hrPipeline.unshift({
              session_id: data.session_id,
              name: fullName,
              role: payload.role,
              status: "scheduled",
              report_status: "none",
              has_recording: false,
              scheduled_for: new Date(Date.now() + payload.delay_seconds * 1000).toISOString(),
              reserved_since: null,
              stuck_reserved: false,
              completed_none_since: null,
              completed_no_summary: false,
              analyzing_since: null,
              analyzing_timed_out: false,
            });
          }
        } catch {
          errorCount += 1;
          // T3: Lock row after network error so the user cannot edit the phone while reusing request_id.
          setAssocRowLocked(row, true);
          msgEl.className = "assoc-error";
          msgEl.textContent = "Network error. Fields locked—click Schedule again to safely retry this associate.";
          msgEl.hidden = false;
        }
      }

      saveHrPipeline();
      renderHrPipeline();
      ensureHrPolling();

      hrFormMessage.hidden = false;
      hrFormMessage.classList.toggle("error", errorCount > 0 && scheduledCount === 0);
      if (scheduledCount === 0 && errorCount === 0) {
        hrFormMessage.textContent = "Everyone listed is already scheduled. Add or edit an associate.";
      } else if (errorCount > 0) {
        hrFormMessage.textContent = `Scheduled ${scheduledCount} associate(s); ${errorCount} had an error (fix and retry).`;
      } else {
        hrFormMessage.textContent = `Scheduled ${scheduledCount} associate(s) successfully! Keep this tab open to monitor.`;
      }
      hrSubmitBtn.disabled = false;
    });

    // Restore any in-flight scheduled sessions on refresh (P6: sessionStorage, zero phone numbers)
    hrPipeline = loadHrPipeline();
    renderHrPipeline();
    ensureHrPolling();
  }
})();
