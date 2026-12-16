# Privacy policy: RFP Response Agent

Last updated: December 15, 2026

RFP Response Agent is a portfolio demo built by Eric Shia. It drafts answers to an RFP spreadsheet from a knowledge base of documents. This page explains what happens to the data you give it.

## What the app accesses

- **Files you upload** (an RFP spreadsheet and knowledge base documents).
- **Google account, only if you choose to sign in.** The app asks for your email address and the `drive.file` permission. That permission covers only:
  - files you pick yourself with the Google file picker, and
  - files the app creates for you (the draft responses sheet).

  It cannot see or open anything else in your Google Drive.

## How it's used

- The RFP questions and knowledge base text are sent to Anthropic's API (Claude) to draft the answers. Under Anthropic's commercial terms, API data isn't used to train models and is deleted within 30 days.
- With Google sign-in, the app reads the RFP sheet and documents you picked and writes the drafted answers into your chosen sheet or a new sheet in your Drive.
- Your email address is shown in the app so you can see which account is signed in.

## What's stored

Nothing long term. Uploaded files, drafted answers and your Google sign-in live only in your browser session and are discarded when you close the page or sign out. Two short exceptions, both in the app's memory only: Google sign-in happens in a popup, so your sign-in is held for a few seconds until the window that opened the popup picks it up (at most 15 minutes if it never does); and if you use the new-tab fallback instead, your uploaded files are held for up to 30 minutes until that tab picks them up. Both are removed as soon as they're picked up. The app has no database and keeps no logs of your content. Sheets the app creates stay in your own Google Drive, under your control.

## What isn't done

Your data isn't sold, shared with anyone else, used for advertising, or used to train AI models.

## Revoking access

You can remove the app's Google access at any time at https://myaccount.google.com/permissions.

## Contact

Questions: contact Eric Shia on [LinkedIn](https://www.linkedin.com/in/ericshia/).
