# Hackathon rules check

**Source:** official rules page `https://relate.devpost.com/rules`, read on 2026-11-29 in a real browser. Automated fetchers get HTTP 403 from Devpost. The page showed updates dated Nov 13, 24 and 27, 2026. Below is a paraphrased checklist, not the rules text. Re-read the page before submitting, because the sponsor may change it.

| Requirement (paraphrased) | Status in this repo |
|---|---|
| Deadline: **Dec 11, 2026, 6:00 PM PST**. Project must be started on or after Nov 11, 2026 | ✅ Project started 2026-11-26 |
| New, original work; third-party libraries allowed if licensed; disclose reused code | ✅ No reused code; dependencies and licenses listed in README §15 |
| **Meaningful use of Relate** (embedded use qualifies) | ✅ Embedded `relate-db` is the system of record. Conflict detection, dependency traversal, impact analysis and transactional commits are all Relate/Cypher (docs/WHY_RELATE.md) |
| **Public GitHub repo tagged with topic `relate`** (required), kept public through judging; topic `relate-neo4j-hackathon` recommended | ✅ Public at https://github.com/patel-ayushi/IMPOSSIBLE with topics `relate` and `relate-neo4j-hackathon`. Keep it public through judging |
| Open-source license encouraged | ✅ MIT (`LICENSE`) |
| Teams of 1–4 | ⏳ Your call (Devpost form) |
| **AI-assisted development must be described** | ✅ README §15 and DEVPOST_SUBMISSION |
| Submission: title + description; repo link; setup instructions; **demo video ≤ 2 min** (or working demo link) + optional screenshots; statement of Relate capabilities, third-party tools and AI tools used | ✅ Draft text in DEVPOST_SUBMISSION.md; screenshots in `docs/screenshots/`; ⏳ video not recorded |
| **Paid LLM features:** judges supply their own keys; setup must name provider + model and where the key goes; no committed keys; key-dependent features should be shown working in the video | ⚠️ README §11 names provider (Anthropic), model (`claude-opus-5-5`, overridable) and where to enter the key (`ANTHROPIC_API_KEY`). **LLM mode has not been run against the live API.** Either (a) approve a small live test and show it in the video, or (b) present LLM mode as optional and unshown. The core product needs no key. |
| Video must be your own work and viewable without login or payment; third-party media only with permission | ⏳ Recording checklist in SUBMISSION_CHECKLIST |
| Brand: Relate logo/mascot must not be modified; do not imply Neo4j endorsement | ✅ No Relate logo or mascot used; the app uses its own triangle mark; README says "Built for the Relate by Neo4j Hackathon" and nothing more |
| Judging: Relate & connected context 30 · Functionality 25 · Usefulness 20 · Documentation & reproducibility 15 · Creativity 10 | Mapped in SUBMISSION_CHECKLIST → "Judging map" |
| Don't use the Product with sensitive, regulated or production data | ✅ All data synthetic |
