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
  tabs.forEach((t) => t.addEventListener("click", () => selectTab(t)));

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
    audioDeck.scrollIntoView({ behavior: "smooth", block: "nearest" });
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
          missionBadge.textContent = "Report Ready";
          missionTitle.textContent = "Your Interview Coaching Report";
          missionMessage.textContent = "Listen to your stereo recording above or click any moment below to replay that clip.";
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
            missionBadge.textContent = "Analysis Timed Out";
            missionTitle.textContent = "Report took too long to generate";
            missionMessage.textContent = "The server may have restarted while grading. Please try a new practice call.";
            newSessionBtn.hidden = false;
            shouldContinue = false;
          } else {
            setStepper(2);
            missionBadge.textContent = "Gemini Evaluating";
            missionTitle.textContent = "Analyzing your interview...";
            missionMessage.textContent = "Scoring technical depth, evidence, authenticity signal, and timestamped clips (~12 seconds).";
          }
        } else if (rep === "pending" && st === "completed") {
          if (!analyzingSince) analyzingSince = Date.now();
          if (Date.now() - analyzingSince > MAX_ANALYZING_MS) {
            setStepper(3);
            missionBadge.textContent = "Analysis Timed Out";
            missionTitle.textContent = "Report did not finish";
            missionMessage.textContent = "Please try starting a new practice call.";
            newSessionBtn.hidden = false;
            shouldContinue = false;
          } else {
            setStepper(2);
            missionBadge.textContent = "Saving Audio";
            missionTitle.textContent = "Wrapping up your recording...";
            missionMessage.textContent = "Preparing your stereo audio for Gemini evaluation.";
          }
        } else if (st === "reserved" || st === "dialing" || st === "ringing") {
          setStepper(0);
          missionTitle.textContent = "Ringing your phone...";
          missionMessage.textContent = "Answer your phone and press 1 to begin the AI interview.";
        } else if (st === "answered" || st === "interviewing") {
          setStepper(1);
          missionTitle.textContent = "Live interview in progress";
          missionMessage.textContent = "Speak naturally—interrupt anytime. Your report will appear right here when you hang up.";
        } else if (st === "completed") {
          if (!completedNoneSince) completedNoneSince = Date.now();
          if (Date.now() - completedNoneSince < COMPLETED_GRACE_MS) {
            setStepper(2);
            missionBadge.textContent = "Finalizing";
            missionTitle.textContent = "Finalizing your call...";
            missionMessage.textContent = "Checking for your recording and coaching report...";
          } else {
            setStepper(3);
            missionBadge.textContent = "Call Completed";
            missionTitle.textContent = "Call finished";
            missionMessage.textContent = data.has_recording
              ? "Your stereo recording is ready above. Coaching summary was not generated for this short call."
              : "Call ended before enough audio was captured for a report.";
            newSessionBtn.hidden = false;
            shouldContinue = false;
          }
        } else if (st === "busy" || st === "no_answer" || st === "failed" || st === "canceled") {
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
      reportRoot.hidden = true;
      audioDeck.hidden = true;
      audioDeletedNote.hidden = true;
      newSessionBtn.hidden = false;
      setStepper(0);
      missionBadge.textContent = "Live Session";
      missionTitle.textContent = "Dialing your phone...";
      missionMessage.textContent = "Pick up and press 1 to start your AI practice interview.";
      stopPolling();
      pollSession(activeSessionId);
    } catch {
      isDialing = false;
      closeConfirmModal(true);
      showFormMessage("Network error. Please try again.", true);
      button.disabled = false;
    }
  });
})();
