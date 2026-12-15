# Security, Privacy and Brand Safety Summary

Prepared: February 2026 (covers calendar year 2025)
Owner: Privacy and Trust

## SOC 2

Company X completed a SOC 2 Type II audit covering the period January 1 to December 31, 2025, with no exceptions noted. The report is available to prospective clients under NDA.

The audit for calendar year 2026 is in progress. Its report is expected in Q1 2027.

## Infrastructure and hosting

- Platform hosted on AWS in the United States (us-east-1, with failover to us-west-2)
- Data encrypted in transit (TLS 1.2+) and at rest (AES-256)
- Annual third-party penetration test; the most recent was completed in November 2025

## Privacy

- Company X complies with US state privacy laws, including the CCPA as amended by the CPRA.
- The platform honors Global Privacy Control (GPC) signals.
- For traffic from the EEA and UK, Company X reads IAB TCF consent strings and does not bid where required consent is absent.
- Company X does not process sensitive personal data categories for targeting (health conditions, religion, sexual orientation, precise geolocation of sensitive locations).

## Brand safety and fraud

- Pre-bid brand safety and invalid-traffic (IVT) filtering through integrated third-party verification vendors
- Company X holds the TAG Certified Against Fraud seal, renewed in 2026
- Made-for-advertising (MFA) sites are excluded by default through a PathScore exclusion list that is updated weekly; clients can opt out of the default list
- Clients can apply their own inclusion lists and exclusion lists at the advertiser or campaign level
