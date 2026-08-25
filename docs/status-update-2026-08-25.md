# Maine News Ecosystem Mapping — Progress Update

**To:** [Professor name]
**From:** [Your name]
**Date:** 25 August 2026
**Period covered:** Initial prototype development

---

## 1. Summary

I have built a working prototype of the data collection system for **Layer A (Local Producers of News)** — the outlet registry that every other layer of the mapping project joins onto.

The prototype runs end to end: given a geographic or thematic scope such as *"Washington County, Maine"* or *"tribal media across Maine"*, it searches for information producers, extracts a structured record for each, screens duplicates, and presents candidates for human approval before anything enters the dataset.

Roughly 5,100 lines of Python, with 79 automated tests, static type checking, and linting all passing.

Two qualifications on that, stated up front because they bound what the prototype currently demonstrates:

- **It has not yet been run against the live language model API.** The architecture is verified and the logic is tested offline, but the quality of the output it produces is not yet measured. This is the immediate next step and requires a small budget.
- **It covers Layer A only.** Layers B through F, the Census and FCC data ingestion, and the ArcGIS publishing step are designed but not built.

---

## 2. Work completed

### Collection pipeline

The system is structured as a directed graph with a mandatory human review step:

```
discover → screen duplicates → extract records (parallel) → human review → record
```

Discovery and extraction are handled by a large language model (Claude Opus 5) with web search and page retrieval. Duplicate screening and validation are deterministic code. The human review step is durable — the process can stop there and resume later, so review is not time-pressured.

### Controlled vocabularies

Thirteen closed vocabularies covering 99 categories, derived directly from the project brief: medium, institutional class, publication frequency, ownership type, funding model, audience metric, operating status, coverage strength, and source type.

These are enforced at the database level rather than by convention, so the dataset cannot accumulate inconsistent category labels over time.

The vocabularies deliberately include the informal channels the brief identifies — municipal communications offices, state alert channels, community Facebook groups, newsletters, and local influencers — because excluding them would misrepresent how many Maine towns actually receive civic information.

### Geographic framework

The unit of analysis is the **municipality**: the ten-digit Census county subdivision code, covering approximately 490 Maine towns, cities, plantations, and unorganized territories.

Source data will be ingested at its native resolution and apportioned to municipalities through population-weighted crosswalk tables, rather than by assigning whole datasets to whichever municipality contains a centroid.

I considered and rejected two alternatives. Counties (16) are too coarse to identify a news desert — a single Maine county can span dozens of towns. Census tracts align well with demographic data but not with the selectboards, school boards, and municipal governments that local news actually covers.

Maine's extensive unorganized territory is preserved as a distinct category rather than treated as missing data, since the absence of local government there is itself a substantive finding about information access.

---

## 3. Methodological decisions

These are the choices I would most value your view on, since they determine how defensible the resulting dataset is.

### 3.1 No automated writes to the dataset

The system stages every discovered outlet for human approval and cannot write to the registry itself.

This is deliberate. Discovery is the step most prone to plausible-sounding errors: newspapers that closed years ago but whose websites remain online, aggregators that republish without reporting, and single outlets appearing under a legal name, a masthead, a domain, and a social media page. An incorrect record propagates into every subsequent analysis and is difficult to detect afterwards.

The cost is reviewer time. The benefit is that no published figure rests on unreviewed machine output.

### 3.2 Evidence required for every extracted value

Each field the model populates carries a source URL, a verbatim quotation from that source, a confidence score, and the identifier of the model that produced it.

The verbatim quotation is the operative part. If a newsroom disputes what the map says about its ownership or staffing, we can show the sentence the claim came from. Paraphrase would not survive that conversation.

The schema also refuses internally contradictory records — an outlet marked closed without a closure year, an audience figure without a stated unit, editorial staff exceeding total staff. "Unknown" is always a permitted answer, and unresolved fields must be listed explicitly, so the model is not pressured into guessing to complete a record.

### 3.3 Shifting published measurements away from model judgment

This is the most significant change I want to propose.

In the current prototype, coverage is assessed by asking the model to read an outlet's website and judge whether it covers a given town. That is the weakest element of the design: it is not reproducible, and it would be difficult to defend to a reviewer.

I propose replacing it with a **corpus-based measurement**. For each outlet, retrieve its published articles via RSS or sitemap, store the text, and count municipality mentions against a gazetteer:

> *The Quoddy Tides mentioned Eastport in 47 of 200 articles, Lubec in 31, and Machias in 3.*

This is deterministic, re-runnable, auditable, and produces a continuous measure of coverage intensity rather than a three-category judgment. Because coverage drives the news desert map — the project's headline output — reproducibility matters most here.

The general principle I would like to adopt: **anything we publish a number from should be produced deterministically.** The language model's role narrows to the two tasks no other method can perform — discovering that an outlet exists at all, and reading ownership structure out of prose.

One Maine-specific complication worth noting: the state contains towns named China, Mexico, Norway, Paris, Peru, Poland, Denmark, Sweden, Naples, Rome, Belfast, and Lisbon. Any place-name matching requires disambiguation logic, or the results will be badly wrong in ways that are not immediately obvious.

---

## 4. Issues requiring your guidance

### 4.1 Research ethics review for social media data — most urgent

Layers D and F call for sentiment analysis of local Facebook groups, Reddit communities, and town forums, and for identifying which groups act as a community's information broker.

This is text written by identifiable private individuals who have not consented to research use. I do not think I should build collection for it until we have established:

- whether this requires IRB review, and under what category
- whether we may store raw posts, or only aggregates with personal information removed at ingestion
- whether platform terms of service permit the collection we intend

I have deliberately not written any social media collection code pending your direction on this. **This is the item I would most like to discuss.**

### 4.2 Beat taxonomy needs domain input

The brief calls for identifying high-need reporting beats and community interest topics. The prototype currently stores topics as free text, which does not support the analysis the brief requires — specifically the *Community Needs vs. News Supply Overlay*, which is a join between a health or economic indicator and a coverage count. Free-text labels cannot be counted reliably.

I need a fixed taxonomy of beats. My draft list includes categories a generic taxonomy would omit: working waterfront and fisheries, forestry and mills, Wabanaki and tribal affairs, the seasonal tourism economy, opioid response, broadband access, immigration and New Mainers, and offshore wind.

I would value your input on this list, and on whether existing local journalism scholarship offers a standard taxonomy we should adopt instead of devising our own.

### 4.3 Political orientation

The brief lists political orientation as a field to collect. It is the most contestable value in the schema and the one most likely to draw criticism.

I have included it in the data model but deliberately implemented no collection for it. I do not think an automated system should assign it without a documented, citable methodology. Options include declining to collect it, restricting it to self-declared positions only, or adopting an established measure from the media bias literature.

### 4.4 Tribal media consultation

The brief includes Wabanaki media outlets and newsletters. Given the history of extractive research practices involving tribal nations, I think outreach and consent should precede data collection about tribal media, rather than following it. I would welcome guidance on the appropriate protocol and whether existing university relationships apply.

---

## 5. Known limitations

Stated plainly, as several affect what the current prototype can support.

| Limitation | Consequence |
| --- | --- |
| Output quality unmeasured | No live API run yet; accuracy and error rates are unknown |
| Municipality codes unresolved | Coverage claims carry town names but no geographic identifier, so nothing is mappable yet |
| Duplicate detection is conservative | Catches name variants and shared domains; will miss a rebranded outlet. Tuned to prefer duplicates reaching review over incorrectly merging two real outlets |
| No document corpus | Nothing retrieved is stored, so no corpus-based analysis is currently possible. This blocks §3.3 |
| Cost figures are estimates | Based on a static pricing table, not billing records |

---

## 6. Proposed next steps

In dependency order. Effort figures are my estimates and the overall schedule needs your input.

1. **Validation run against the live API** (small) — measure output quality on one county, hand-check every record, and report precision. This is the gate: it tells us whether the approach works at all before more is built on it.
2. **Document corpus layer** (moderate) — retrieve and store article text with provenance. Prerequisite for everything in §3.3 and for any topic analysis.
3. **Corpus-based coverage measurement** (moderate) — the gazetteer and place-mention scoring described above, with Maine disambiguation.
4. **Census and TIGER ingestion** (moderate) — municipal boundaries and the demographic indicators needed to interpret Layer A. Fully deterministic, no language model involved.
5. **Layers B and C** (larger) — infrastructure and community information needs.
6. **Publishing to ArcGIS Enterprise** (moderate) — hosted feature layers for the map outputs.

Layers D and F are excluded from this sequence pending the ethics question in §4.1.

---

## 7. Requests

1. A decision on the ethics review pathway for social media data (§4.1).
2. Your review of the beat taxonomy, and any standard from the literature we should use instead (§4.2).
3. Your position on collecting political orientation (§4.3).
4. Guidance on tribal media consultation protocol (§4.4).
5. Approval of a small API budget for the validation run — on the order of tens of dollars, not hundreds.
6. Confirmation of the overall timeline and which layers are in scope for this term.

I am happy to walk through the running system, and the codebase is documented if you would like to review the collection logic or the validation constraints directly.
