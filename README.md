# Twilio HirePrep AI

> **Real-time AI phone screening & interview preparation powered by Twilio Voice, Media Streams, and Gemini Live on Google Cloud Run.**

**Team:** Raghavan K & Yogesh D  
**Hackathon:** [Twilio Voice AI Hackathon](https://twilio.devpost.com/) — Track 1: The Voice AI Agent  
**Status:** Concept & Architecture (Work in Progress)

---

## Concept & User Journey

**Twilio HirePrep AI** is a dual-tab voice platform that works over any regular phone call—no app install required:

- **Tab 1 — Recruiter Portal:** Upload a Job Description, candidate resumes, and phone numbers (1 to 100+ calls). Candidates receive an SMS invite and can dial in on time (tracking punctuality), or if they miss the window, Twilio automatically calls them back. After the call, recruiters receive a fit score, authenticity signals, and clickable timestamps on the actual Twilio call recording.
- **Tab 2 — Interview Prep Mode:** Job seekers enter their target company, role, resume, and phone number to receive a realistic live mock phone screen with adaptive follow-up questions and post-call coaching feedback.

![Twilio HirePrep AI — Concept & User Journey](docs/01_concept_overview.jpg)

---

## Technical Architecture & Plan

![Twilio HirePrep AI — Technical Architecture & Cost Plan](docs/02_technical_architecture.png)

### Planned Stack
- **Telephony:** Twilio Programmable Voice (Inbound & Outbound), Twilio Media Streams (`8kHz mu-law`), Call Recording, and optional SMS
- **Voice AI:** Google Gemini Live API (native speech-to-speech for low-latency, natural turn-taking & interruptions) + Gemini text model for post-call scorecard evaluation
- **Backend & Hosting:** Python FastAPI (WebSocket audio bridge + scheduler + 2-tab web portal) deployed as a single container on Google Cloud Run

---

## Next Steps
- [ ] Scaffold FastAPI WebSocket bridge (`Twilio Media Streams <-> Gemini Live`)
- [ ] Build 2-tab web portal (Recruiter Portal + Interview Prep Mode)
- [ ] Add inbound Caller-ID punctuality check + auto-callback scheduler
- [ ] Add post-call scorecard, authenticity signals & Twilio recording playback
- [ ] Deploy to Cloud Run and record demo video
