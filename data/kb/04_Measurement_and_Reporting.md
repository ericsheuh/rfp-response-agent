# Measurement and Reporting

Last updated: September 2026
Owner: Analytics Product

## Standard reporting

- Dashboard reporting refreshes every 15 minutes.
- A custom report builder lets users choose any combination of dimensions (advertiser, campaign, line item, deal, supply path, creative, device, geo) and metrics.
- Reports can be scheduled daily, weekly or monthly and delivered by email or to a cloud storage bucket.

## Log-level data

Through **Ledger**, clients can receive impression-level log files delivered hourly to Amazon S3 or Google Cloud Storage. Each record includes the media cost, every fee line (platform fee, data cost, SSP fee where disclosed by the SSP) and the supply path used.

## Reporting API

The Reporting API (REST) supports on-demand and scheduled report requests. Rate limit: 120 requests per minute per client account.

## Attribution

- Post-click and post-view attribution
- Attribution windows are configurable from 1 to 30 days
- Default model is last touch; a position-based model is also available

## Incrementality testing

Company X runs incrementality tests using a ghost-bid holdout methodology. Incrementality testing is available for campaigns with a media budget of $100,000 or more.

## Third-party measurement

Company X integrates with major third-party ad verification vendors (pre-bid and post-bid), brand lift study partners, and offline sales measurement partners. Brand lift and offline sales studies are contracted directly between the client and the measurement partner.
