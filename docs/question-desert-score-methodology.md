# Question: how should the news desert score be defined?

**Purpose:** to get a decision on the definition of the project's headline published number before any code computes it.
**Status:** decided by the project team on 2026-10-15 for the news-window desert map; see the Decision section at the end. The questions below are kept as the record of what was weighed.

---

## 1. Why this needs a decision rather than a default

The news desert score drives the project's headline output, the map of where Maine towns lack local information.
Whatever formula produces that number will be the thing external readers argue with, so it needs a documented and citable basis rather than a reasonable-looking default chosen during implementation.

This follows the principle already adopted in the last progress update: anything we publish a number from should be produced deterministically.
Choosing the formula is the remaining half of that principle. Determinism guarantees the number is reproducible; it does not make it the right number.

## 2. What the data can currently support

Since the last update the municipal geography is in place.
All 529 Maine county subdivisions are ingested from the Census TIGERweb service with their boundaries, and town names now resolve to ten-digit GEOIDs, so results are mappable.

The breakdown matters for question 3.2 below:

| Municipal form | Count |
| --- | --- |
| Town | 430 |
| Unorganized territory | 42 |
| Plantation | 29 |
| City | 23 |
| Tribal reservation | 4 |
| Gore | 1 |

Two things are not yet available and bound what a score can currently mean:

- **No outlet data.** The collection agent has not been run against the live API, so the registry is empty. Any score computed today would mark all 529 municipalities as complete news deserts.
- **No population.** The current TIGERweb layer returns null population, so a per-capita denominator needs a separate American Community Survey ingestion. That is straightforward but not yet built.

## 3. The decisions needed

### 3.1 What counts as coverage

This determines what the score measures more than the arithmetic does.

Two options, from the last update's section 3.3:

- **Self-described coverage.** The outlet's own site says it covers a town. Available now, but it is a model reading a web page, so it is neither reproducible nor defensible to a reviewer.
- **Corpus-based mention counting.** Retrieve the outlet's published articles and count municipality mentions against a gazetteer, giving a continuous measure of coverage intensity. Reproducible and auditable, but requires the document corpus layer that is not yet built.

If the score is meant to be publishable, the second seems necessary, and the score therefore depends on building the corpus first.
Confirming that dependency would set the build order.

### 3.2 Whether unorganized territory belongs on the same scale

Maine's 42 unorganized territories have no selectboard, no town meeting, and no municipal government to report on.
Scoring them on the same scale as a town implies a kind of local news that structurally cannot exist there, and they will always rank as the most extreme deserts.

Three ways to handle it:

- Score them on the same scale, and accept that the top of the ranking is dominated by places with no town government.
- Score them separately, reported as their own category.
- Exclude them from the score and report them as a distinct finding about information access.

The same question applies, with more sensitivity, to the four tribal reservations.
Given the consultation-first approach proposed in the last update, they may warrant separate treatment on process grounds as well as methodological ones.

### 3.3 Whether informal channels count in the numerator

This is the project's central intellectual question and it should be settled deliberately.

The controlled vocabularies deliberately include municipal communications offices, state alert channels, community Facebook groups, newsletters, and local influencers, on the grounds that excluding them would misrepresent how Maine towns actually receive civic information.

So: if a town's only source of civic information is a well-run Facebook group, is that town a news desert?

- **Counted.** The score measures information access as residents experience it. But a Facebook group does not attend a budget hearing or file a public records request, and treating it as equivalent to a newsroom would understate the loss of accountability reporting.
- **Not counted.** The score measures institutional journalism capacity. Cleaner to defend, but it produces a map that says a town has nothing when residents would say otherwise.
- **Two scores.** Report institutional capacity and total information access separately. More honest, and harder to communicate in a single map.

### 3.4 Continuous index or categories

A continuous 0 to 1 index invites false precision, implying a difference between 0.61 and 0.64 that the underlying data cannot support.
Discrete categories invite arguments about thresholds instead, but those arguments are at least explicit.

### 3.5 If weighted, on what basis

If outlets are weighted by locality, publication frequency, or staffing, those weights need a source.
Is there a standard in the local journalism literature we should adopt, or should the score stay unweighted specifically to avoid inventing one?

This is the same question raised about the beat taxonomy in the last update, and an existing standard would be preferable to a devised one in both cases.

### 3.6 How an unsurveyed town should appear

A town that has not been surveyed and a town with genuinely no coverage must not render identically.
The current design refuses to draw a municipality that has not been surveyed, and states what has been surveyed alongside every answer.

Confirming that this is the right default would be useful, since the alternative, drawing the whole state and shading unsurveyed towns as unknown, is more visually complete but easier to misread.

## 4. What I would suggest in the meantime

Leave the score undefined in code rather than shipping a placeholder formula.
A provisional score tends to get screenshotted and quoted, and a number in a repository acquires authority it has not earned.

Build order that follows from the above, if 3.1 resolves toward corpus-based measurement:

1. American Community Survey ingestion for the population denominator. Deterministic, no dependency on this decision.
2. Document corpus layer, retrieving and storing article text with provenance.
3. Corpus-based mention counting, with disambiguation for the Maine towns named China, Mexico, Norway, Paris, Peru, Poland, Denmark, Sweden, Naples, Rome, Belfast, and Lisbon.
4. The score itself, once 3.1 through 3.6 are settled.

## 5. What I need

1. A decision on 3.1, since it sets the build order.
2. A view on 3.3, which is the question most likely to draw external comment.
3. Guidance on 3.5, and any standard from the literature we should adopt rather than devise.
4. Confirmation of 3.2 and 3.6, which I have implemented one way and can change cheaply now.

## 6. Decision (2026-10-15)

Taken by the project team, without waiting for the external methodology review, once the news window had enough tagged stories to measure from. Implemented in `src/news/deserts.py`; shown as the **Deserts** view of the News map (`?tab=map&view=deserts`) and answered by the Ask tab's `news_desert_status` tool.

- **3.1 What counts as coverage: corpus-based, civic.** A place's coverage is the stories Claude tagged with it as the main subject. The bar is stories whose main topic is local government or schools, the accountability gap the project is about. Other stories lift a place from "news desert" to "civic desert" but no further.
- **3.2 Unorganized territory and tribal reservations: separate.** The 42 unorganized territories and the gore are shown as "no town government"; the four reservations as "tribal nation, reported separately pending consultation". Neither is ever on the desert scale.
- **3.3 Informal channels: not yet in the numerator.** The news window holds only outlets in Media Cloud's index, so the map measures institutional journalism as indexed. The caveat on the map says so. A second, information-access measure waits on the registry.
- **3.4 Categories, not an index.** Covered (about one civic story a month or more, scaled to the window), thin (some), civic desert (stories, none civic), news desert (no story).
- **3.5 Unweighted.** No outlet weighting by staffing or frequency; nothing to cite for weights yet.
- **3.6 Unsurveyed is not a desert.** A zero is shown as "can't tell" where the index cannot see the place: no outlet based in its county appears in the index, or the town's own catalogued papers do not. Covered places in those areas still show as covered.

Two conditions on reading it:

- **Provisional until 90 days.** The news window now keeps 90 days (`MNEM_NEWS_WINDOW_DAYS`). Until it holds 90, the map says provisional, because a town whose select board meets monthly can go weeks without a story by chance.
- **Population** comes from the Census Population Estimates (July 1, 2024), not the ACS: the ACS API now requires a key, and the estimates are a year newer. `python main.py geo population`.

First reading (15 days, Sep 30 to Oct 14, 2026, provisional): 125 places covered; 102 civic deserts and 116 news deserts, home to 275,323 residents (19.7% of residents of towns, cities and plantations); 139 places "can't tell", 236,301 residents, mostly in Knox, Oxford, Piscataquis, Sagadahoc, Somerset, Waldo and York counties, whose local papers Media Cloud does not index.

