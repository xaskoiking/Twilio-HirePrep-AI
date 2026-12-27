"use strict";

const STATUS_TEXT = {
  reserved: "Placing your call…",
  dialing: "Placing your call…",
  ringing: "Your phone is ringing! Answer it and press 1 to begin.",
  answered: "You're connected. Press 1 on your phone to begin.",
  interviewing: "Your interview is in progress.",
  completed: "The call has ended. Thanks for practicing!",
  busy: "Your line was busy. You can try again.",
  no_answer: "Nobody answered. You can try again.",
  failed: "The call couldn't be placed.",
  canceled: "The call was canceled.",
};
const FINISHED = new Set(["completed", "busy", "no_answer", "failed", "canceled"]);
const POLL_MS = 2000;
const GIVE_UP_MS = 10 * 60 * 1000;
const MAX_RESUME_CHARS = 8000;

const form = document.getElementById("call-form");
const button = document.getElementById("call-button");
const message = document.getElementById("message");
const resume = document.getElementById("resume");
const resumeCount = document.getElementById("resume-count");
const resumeFile = document.getElementById("resume-file");
const uploadStatus = document.getElementById("upload-status");
const micButton = document.getElementById("mic-button");
const micLabel = document.getElementById("mic-label");

function show(text, isError = false) {
  message.hidden = !text;
  if (message.textContent !== text) message.textContent = text;
  message.classList.toggle("error", isError);
}

function showUpload(text, isError = false) {
  uploadStatus.textContent = text;
  uploadStatus.classList.toggle("error", isError);
}

// The same ID is reused when a request is retried, so one click can't place two calls.
let requestId = crypto.randomUUID();
form.addEventListener("input", () => {
  if (!button.disabled) requestId = crypto.randomUUID();
});

function updateCount() {
  resumeCount.textContent = resume.value.length.toLocaleString("en-US");
}
resume.addEventListener("input", updateCount);
updateCount();

// PDF / TXT Resume Upload (B6: extracted in memory on server, populates textarea for review)
resumeFile.addEventListener("change", async () => {
  const file = resumeFile.files && resumeFile.files[0];
  if (!file) return;
  showUpload("Reading resume file…");
  const fd = new FormData();
  fd.append("file", file);
  try {
    const resp = await fetch("/extract-resume", { method: "POST", body: fd });
    const data = await resp.json();
    if (!resp.ok) {
      showUpload(data.detail ?? "Could not extract text from that file.", true);
      return;
    }
    resume.value = data.text.slice(0, MAX_RESUME_CHARS);
    updateCount();
    requestId = crypto.randomUUID();
    showUpload(
      data.truncated
        ? "Resume loaded (trimmed to 8,000 characters). Review or edit before calling."
        : "Resume loaded! Review or edit before calling."
    );
  } catch {
    showUpload("Upload failed. You can still paste your resume text directly.", true);
  } finally {
    resumeFile.value = "";
  }
});

// Optional Browser Mic dictation (B10: Web Speech API, hidden when unsupported)
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
if (SpeechRec && micButton) {
  micButton.hidden = false;
  let recognition = null;
  let listening = false;

  const stopMic = () => {
    listening = false;
    micButton.setAttribute("aria-pressed", "false");
    micLabel.textContent = "Speak with Mic";
    if (recognition) {
      try {
        recognition.stop();
      } catch {
        // ignore
      }
      recognition = null;
    }
  };

  micButton.addEventListener("click", () => {
    if (listening) {
      stopMic();
      return;
    }
    recognition = new SpeechRec();
    recognition.lang = "en-US";
    recognition.continuous = true;
    recognition.interimResults = false;

    recognition.onstart = () => {
      listening = true;
      micButton.setAttribute("aria-pressed", "true");
      micLabel.textContent = "Listening… (Stop)";
      showUpload("Listening—speak your background or projects, then click Stop.");
    };
    recognition.onresult = (ev) => {
      let added = "";
      for (let i = ev.resultIndex; i < ev.results.length; i += 1) {
        if (ev.results[i].isFinal) {
          added += ev.results[i][0].transcript + " ";
        }
      }
      if (added.trim()) {
        const sep = resume.value && !resume.value.endsWith(" ") ? " " : "";
        resume.value = (resume.value + sep + added.trim()).slice(0, MAX_RESUME_CHARS);
        updateCount();
        requestId = crypto.randomUUID();
      }
    };
    recognition.onerror = () => {
      showUpload("Mic input stopped or unavailable. You can always type or upload.", true);
      stopMic();
    };
    recognition.onend = () => {
      if (listening) stopMic();
    };
    recognition.start();
  });
}

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function followCall(sessionId) {
  const giveUpAt = Date.now() + GIVE_UP_MS;
  while (Date.now() < giveUpAt) {
    try {
      const response = await fetch(`/session-status/${sessionId}`, { cache: "no-store" });
      if (response.ok) {
        const { status } = await response.json();
        show(STATUS_TEXT[status] ?? "Checking your call…", status === "failed");
        if (FINISHED.has(status)) return;
      }
    } catch {
      // A missed check doesn't affect the call itself.
    }
    await pause(POLL_MS);
  }
  show("We've lost track of this call. If your phone didn't ring, try again.", true);
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (button.disabled) return;
  button.disabled = true;
  show("Placing your call…");

  const data = Object.fromEntries(new FormData(form));
  data.consent = form.elements.consent.checked;
  data.request_id = requestId;
  try {
    const response = await fetch("/outbound-call", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    const result = await response.json();
    if (response.ok) {
      requestId = crypto.randomUUID();
      await followCall(result.session_id);
    } else {
      show(result.detail ?? "Something went wrong. Try again.", true);
      if (response.status === 502) requestId = crypto.randomUUID();
    }
  } catch {
    show("We couldn't reach the server. Try again; you won't be called twice.", true);
  } finally {
    button.disabled = false;
  }
});

const tabs = [...document.querySelectorAll('[role="tab"]')];
function selectTab(selected) {
  for (const tab of tabs) {
    const active = tab === selected;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    document.getElementById(tab.getAttribute("aria-controls")).hidden = !active;
  }
}
for (const [index, tab] of tabs.entries()) {
  tab.addEventListener("click", () => selectTab(tab));
  tab.addEventListener("keydown", (event) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    const next = tabs[(index + step + tabs.length) % tabs.length];
    selectTab(next);
    next.focus();
  });
}
