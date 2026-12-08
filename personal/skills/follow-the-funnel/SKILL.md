---
name: follow-the-funnel
description: Audit an Instagram, YouTube, or TikTok influencer to trace their real money streams, follow through on DM-gated or link-in-bio claims, separate verified receipts from estimates, and grade whether the account is legit or hype. Use when the user shares a creator handle or asks to audit, vet, or follow the funnel of an influencer, course seller, or viral income claim.
---

# Follow the Funnel

Produce a curious, factual consumer audit of a creator's claims, real products, and gating practices. Write every dossier to `~/follow-the-funnel/audits/<slug>/dossier.md`, where `<slug>` is the lowercase handle with dots replaced by hyphens (for example `visionaryclown-tv`).

When the user also asks to turn a completed dossier into a 60-75s vertical Reel or Short script, read [`script-template.md`](script-template.md) after finishing the dossier.

## Editorial posture

- Stay curious and factual. Grade verifiable claims and public funnels; leave character labels and accusations out.
- Separate **verified public facts** from **labeled estimates**. Every back-of-the-envelope calculation carries an explicit `ESTIMATE` tag, its exact inputs (public member count, listed price, view count, or RPM range), and conservative discount bounds.
- Highlight transparent creators who share real code, public repos, or ungated guides just as clearly as accounts that hide repackaged material behind DM funnels or high-ticket ladders.
- Use public sources, local video notes, and user-provided browser checks. Respect login walls, paywalls, and CAPTCHAs.

## 1. Gather local receipts and ingest supplied links

Check `~/notes/videos/INDEX.md` for any previously ingested Reels, carousels, or videos by the target handle, and read every matching note in full. If the user supplied new Reel, carousel, or YouTube URLs alongside the handle, ingest them first with the `instagram-reels` or `youtube` skill so claims, timestamps, and on-screen screenshots are grounded in exact frames.

Completion criterion: every local note and supplied URL for the target is read, and every specific income, result, or CTA claim is logged with its post ID and frame or timestamp.

## 2. Trace the public funnel and money streams

Run targeted web searches on the handle, real name (once identified), and brand name to map every public monetization layer:

- Storefronts and link hubs: Linktree, Stan Store, Beacons, Gumroad, Whop, Skool, Kajabi, Teachable, Circle, Patreon, App Store, or standalone SaaS/agency domains.
- Public scale and pricing: member counts on Skool/Discord, listed product tiers and prices, App Store subscription pricing and ratings, YouTube subscriber and video counts.
- Independent reception: Reddit and Trustpilot threads reporting real pricing, refund friction, or student outcomes.
- Owned-asset verification: check whether the creator publicly verifies the channels, stores, or businesses they claim to run, or relies on third-party viral outliers and unattributed screenshots.

Completion criterion: every reachable public storefront, community tier, listed price, and third-party review signal is recorded with source domains, or explicitly marked as not publicly found.

## 3. Follow through on the claim (gating check)

Test what an everyday follower actually receives when they follow the creator's CTA:

- **Ungated links (Linktree, GitHub, captions, public docs)**: fetch and inspect them directly. Check whether linked GitHub repos exist, whether guides/kits contain real working material, and whether original open-source authors are credited.
- **DM-gated or email-gated CTAs (`Comment KEYWORD`)**: check whether the promised skill, PDF, or prompt is already publicly available elsewhere (such as open-source GitHub repos or basic prompts) and flag the gating friction. Never invent what sits behind an unvisited DM; log it for Step 5.
- **Meta-loop check**: identify whether the product being sold is the claimed business itself or a course, prompt pack, or app teaching followers how to copy the creator's viral brand.

Completion criterion: the creator's CTA is classified as ungated, lightly gated, or DM/paywall-gated, and every reachable free asset is verified against reality.

## 4. Write the 4-part dossier

Write `~/follow-the-funnel/audits/<slug>/dossier.md` using these four numbered sections plus the browser checklist:

1. **The Claim**: exact quotes, post IDs, and frames or timestamps of the income, skill, or result implied.
2. **The Real Money Stream & Gating Check**: the full funnel ladder from free lead capture to highest-ticket tier, affiliate tool stacks, owned-asset verification, and the Step 3 gating result.
3. **Receipts & Math**: two distinct subsections, `Verified Public Facts` and `Back-of-the-Envelope Estimates (ESTIMATE ONLY)`. State what the math can and cannot prove.
4. **Verdict**: assign one of three factual labels with a 2-3 sentence rationale:
   - `Receipts Match`: claims align with verifiable work, transparent delivery, and honest framing.
   - `Mixed / Unverified`: real products or plausible math exist, but key income claims lack proof or gloss over a meta-loop or audience prerequisite.
   - `Hype / Mismatched`: hooks rely on inflated math, third-party outliers, or unattributed screenshots while the provable business is a coaching, course, or affiliate funnel.
5. **Browser Checklist**: 2-3 concrete, minimal checks for the user to run in a logged-in browser (or dedicated research IG account) to close any IG-only gaps, such as live bio/follower count, one-layer `Comment KEYWORD` auto-DM capture, or live storefront prices. Omit this section only when every receipt was already verified publicly.

Completion criterion: `dossier.md` is written, every figure is tagged as either verified or an explicit estimate, and no speculation is presented as fact.

## 5. Present the audit and next step

Reply with a concise summary covering all four scorecard sections, link to `dossier.md`, and list the Browser Checklist items clearly. When the user returns with browser findings or DM captures, update `dossier.md` in place, resolve any `[VERIFY IN BROWSER]` placeholders, and re-evaluate the verdict if the new evidence shifts it.
