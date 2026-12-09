# Verifying claims against sources
tags: verification,facts,evidence

A claim is only trustworthy if code can check it. `fetch_url` caches every
page under `pages/`. To verify a claim: fetch (or read the cached) source,
quote the exact sentence containing the claim's numbers, and check the numbers
match. Only verified claims go into outputs; everything else is labelled
unverified. Never mark your own output as verified.
