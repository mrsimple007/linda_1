# Linda's application package: one PDF, a checklist, a ready email

Date: 2026-12-24 · Status: approved by the owner ("run with it")

## Intent

After `/letter` with an ad, the owner should get everything ready to check and send: one PDF in the ad's order,
a checklist of what the ad asks for, a real email, and one tap to send. Today he gets a .docx, separate attachments
on a card that went only to the private chat, and a letter tuned to 650-800 words.

## Goals

- **One PDF** in the ad's order: CV → motivation letter → degrees, supplement and transcripts → references →
  publication list → language certificate → (passport only when the ad asks). Stored PDFs merged with pypdf; the
  letter and image documents rendered to PDF with fpdf2 (Arial Unicode from macOS, so ł, ± and Cyrillic print).
- **A checklist** under it: ✅ each part included, ⚠️ each thing the ad asks for that is not stored.
- **The email** written for the position (the AI's, else a specific template naming the position and the PDF's
  contents), with the single PDF attached. One "📦 Application package ready" message, where the ad was sent:
  the PDF, then the card with ✅ Approve & send / 📝 Save as draft / ❌ Decline (email only when Gmail is set up
  and the ad applies by email; otherwise the PDF and checklist alone).
- **A tighter letter**: PhD 520-620 words, Job 330-450; never a fact twice, never an address, department or city
  that is not in the ad or his facts; an MSCA / doctoral-network ad gets a paragraph on the training and network;
  a field he lacks is named honestly in one line.

## Non-goals / anti-goals

- Never sent without his tap. Never a document he did not store. No new dependency beyond fpdf2 (pure Python).

## Approaches

1. **fpdf2 to render + pypdf to merge (chosen):** small pure-Python dependency, works on this Mac without Word.
2. macOS `cupsfilter` HTML→PDF: no dependency, but deprecated and fragile.
3. docx2pdf / LibreOffice: needs Word or LibreOffice, neither installed.
