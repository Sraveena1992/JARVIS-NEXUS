# ⚡JARVIS NEXUS v5.0 — Voice-first AI assistant

A cyberpunk-styled, local-first Windows assistant with a browser dashboard, authenticated FastAPI endpoints, Hindi/English voice input (browser-dependent), local Ollama chat, safe allowlisted desktop launches, tasks, reminders and YouTube search/player integration.

![JARVIS NEXUS interface](reference-hero.webp)

<div align="center">

# JARVIS-AI NEXUS v5.0

**Multilingual Action-First AI Voice Assistant & Creation Studio**

Talk naturally in **Punjabi (Gurmukhi & Roman)**, **Hindi**, **English**, and more — look up contacts, open the dialer, search the web or YouTube, generate PDF/Word docs, and create with AI.

[Live App](https://jarvis-nexus-jmar.onrender.com) • [Privacy Policy](https://jarvis-nexus-jmar.onrender.com/privacy) • [Web App Manifest](https://jarvis-nexus-jmar.onrender.com/manifest.webmanifest)

</div>

---

## Why JARVIS-AI NEXUS?

Standard chatbots only give text replies. **JARVIS-AI NEXUS** is built for speed, regional language comfort, and real-world action in one mobile-first interface:

* **True Multilingual Voice:** Switch seamlessly between **Punjabi (ਪੰਜਾਬੀ Gurmukhi & Roman)**, **Hindi (हिन्दी)**, **English (India, US, UK)**, **Bengali**, **Tamil**, **Telugu**, and **Urdu** with **Auto-Listen** support.
* **Smart Contacts & Quick Dialer:** Sync your profile and Google Contacts to find names or phone numbers by voice and open the dialer immediately.
* **Action-First Commands:** Play videos, bhajans, or paath on YouTube, search Google or Wikipedia, check recent Gmail inbox items, schedule reminders, and manage tasks.
* **One-Click PDF & Word Export:** Turn any topic or live chat conversation into downloadable `.pdf` or `.docx` documents.
* **Creation Studio:** Generate poster and banner text ideas/outlines, coding and math help, web design layouts, data analysis insights, and deep research drafts.
* **Play Store Ready Privacy & Account Control:** HTTPS transport, HMAC-signed session cookies, rate limiting, a public `/privacy` page, and one-click **Delete Account** data removal.

---

## Usage Tiers (Basic · Advance · Pro)

| Capability | Basic (Free Starter) | Advance (Creator & Builder) | Pro (Studio & Deep Work) |
| :--- | :--- | :--- | :--- |
| **Voice & Languages** | Fast multilingual voice (Punjabi, Hindi, English & more) + Auto-Listen | Priority low-latency responses & higher daily quota | Maximum priority compute & extended sessions |
| **Chat, Code & Math** | Everyday AI chat, basic coding & math solver | Full-stack coding, architecture & debugging | Long multi-step reasoning & coding workflows |
| **Creation Studio** | Poster & banner text ideas/outlines + basic web/data help | Complete poster/banner studio, responsive web design & data analyst | Deep research, campaign kits & maximum context |
| **Daily Productivity** | Contacts dialer, YouTube/Google/Wikipedia search, Gmail inbox | Expanded tasks, projects & workspace notes | Custom assistant workflows & priority exports |
| **Documents** | Instant PDF & Word (`.docx`) creation and chat export | Multi-section structured reports | Full deliverables & documentation |

---

## Project Structure

```text
jarvis-nexus/
├── app.py                  # FastAPI backend (Chat, TTS, Studio, OAuth, Docs, Privacy, Account Delete)
├── index.html              # Mobile-first command center UI, Web Speech & PWA logic
├── manifest.webmanifest    # PWA / Android TWA manifest configuration
├── jarvis-nexus-logo.png   # Brand emblem (header & splash)
├── reference-hero.webp     # Command center hero banner
├── icon-192.png            # App launcher icon (192x192)
├── icon-512.png            # Play Store & splash icon (512x512)
├── requirements.txt        # Python dependencies
└── README.md               # Project documentation

