---
name: brief-from-document
description: Use when an operator hands over a source document (a report pack, dashboard catalogue, KPI guide or metrics deck that names no source system) and wants it turned into briefs that /backbone-plan can plan one at a time, or when an existing brief pack under configs/briefs/ needs re-running after answers, parking or plans changed. Run from the tenant directory in Claude Code.
---

# Brief from document

Turn one source document into one **brief pack**: a recommendation and an ordered set of briefs, one
per buildable step, that `/backbone-plan` plans later, one brief at a time.

**Core principle: the document says what the business wants; the dependency chain says the order.**
The pack is shaped by the document's KPIs and how they depend on each other, never by which systems
the tenant happens to have connected today. Which system holds each data need is a question you ask
(Q3) and record; it never reorders, narrows or drops the document's scope.

The skill stops at brief files. It writes no plan and no ledger, makes no MCP call and no REST call,
and runs nothing downstream. Everything it reads is a file under the tenant directory or the source
document. The file shapes are in [TEMPLATES.md](./TEMPLATES.md); read it before writing anything.

## Vocabulary

- **JTBD**: a business question the warehouse must answer. A JTBD is answered by one or more
  **use cases**; a use case is made of **metrics**: JTBD → use case → metric.
- **Use case**: one consumption grain and the metrics on it. One brief is one use case and becomes one
  consumption plan, `configs/consumption/<use_case>.md`. "Subject area" (Working Capital, Sales) is
  only a heading in the recommendation, never a brief.
- **Foundation brief**: the one vault brief of the pack: systems, entities in ontology terms, company
  structure, prerequisites. There is exactly one per pack.
- Tier and Kind are defined in [TEMPLATES.md](./TEMPLATES.md).

## Pack layout

```
{tenant dir}/configs/briefs/<pack>/
  00-recommendation.md
  01-foundation-brief.md                 (01-foundation-increment-brief.md when a design plan exists)
  02-<use_case>-brief.md
  ...
  NN-<use_case>-increment-brief.md       (re-runs only)
  source/<original file name>            (or source/<original file name>.ref.md, see Step 1)
```

- `<pack>`: kebab-case, `[a-z0-9-]`, at most 40 characters, proposed from the document title and
  confirmed by the operator (or given as the command's second argument).
- `<use_case>`: snake_case, `[a-z0-9_]`, the name the consumption plan is to carry.
- `00` and `01` are fixed. Use-case briefs take `02` upward in build order on the first run. On a
  re-run a new file takes the next free number; existing files are never renumbered, and the
  recommendation's Build order table is the authoritative order.
- Nothing is written outside `configs/briefs/<pack>/`. The one exception is `.gitattributes` in the
  Git LFS case.

## Step 0: tenant directory

1. The tenant directory is the first of (the current working directory, the git top level) that holds
   a `configs/` directory. Neither does → STOP: *"Run /backbone-brief from the tenant directory, the
   folder that holds `configs/`."*
2. If the tenant directory's parent folder is named `tenant_settings` (the multi-tenant product
   layout) → STOP: *"This layout is not supported. Run from a tenant's own estate directory."*
3. The TID is `tenant_id` in `tenant_config.json` in the tenant directory; when that file or key is
   absent, the directory's name. Say it in one line before any other read:
   *"Tenant `<TID>` at `<tenant dir>`. Briefs go to `configs/briefs/`."*

## Step 1: the document and the pack

1. Arguments arrive on the `ARGUMENTS:` line: split shell-style (a quoted path may hold spaces) and
   strip one leading `@` from the path. First is the document path, second (optional) the pack name.
   No argument: list the packs under `configs/briefs/` and ask which to re-run; if there are none, ask
   for a document path. A proposed pack name is confirmed as the first question of Step 4, not before
   the reads.
2. Compute the document's sha256. If it equals an existing pack's source sha256, this is a **re-run**
   of that pack. If the operator names an existing pack but the sha256 differs, ask: a revision of
   this pack (new source copy, increments for planned use cases, a Revisions entry recording both
   sha256 values) or a new pack.
3. Source copy. A file of 10 MB or less is copied byte-identically to `source/<original>` and its
   sha256 checked against the original. Over 10 MB, the operator chooses:
   - **Git LFS**, offered only when `git lfs version` succeeds and `git config filter.lfs.clean` is
     non-empty (otherwise say LFS is not installed or not set up, and offer the reference). Track the
     one path from the top level: `git -C "<top level>" lfs track "<tenant dir relative to top>/configs/briefs/<pack>/source/<file>"`,
     then copy. The root `.gitattributes` joins the commit (Step 7).
   - **Reference**: `source/<original>.ref.md` holding the file name, its path at run time, size in
     bytes, sha256 and date, and no copy.

## Step 2: read the tenant before asking anything

Read, in this order, noting a missing file rather than failing: the source document;
`tenant_config.json`; `configs/design_plan.md`; `configs/consumption/*.md`;
`configs/source_profiling/scan_results.json`; `configs/schema_loader.yaml`; `configs/scan_config.yaml`;
`settings.yaml` (at the tenant directory root);
`configs/ontology_library.yaml`; every earlier pack under `configs/briefs/*/` and any loose
`configs/briefs/*.md`.

Reading the document:
- PDF: read it with the Read tool 20 pages at a time, every page. Then run `pdftotext -layout` on the
  same pages and compare every formula and threshold with what you saw. A disagreement (or a formula
  that is wrong as printed) becomes a `## Document rules` row put to the operator. If `pdftotext` is
  missing, say so once and record under Risks that formulas were not cross-checked. Where the text
  layer does not hold a formula (it is an image, or comes out garbled), check it against the rendered
  page instead and record under Risks which pages were checked by eye.
- Markdown and plain text are read directly. Any other format: ask for a PDF export.
- Record every KPI with its page (`p. N`, physical page, 1-based) as you go. This list becomes the
  KPI register; every KPI the document names appears in it exactly once, with the first page it
  appears on and any repeats as `also p. N`. A KPI the document describes in words without a name or
  formula ("improve the cycle", "how the balances move against trading") is still a KPI: name it,
  give its standard definition, and make that definition a document rule to confirm.
- Record every dashboard, report or section the document is organised into, with its page. Each one
  is listed against its JTBD in the `## JTBDs` table's `Document items` column.

## Step 3: analyse

1. **JTBDs.** Group the document's sections, dashboards and KPI groups into candidate JTBDs. Q1's
   proposal puts **every** JTBD in scope, prioritised by the document's own emphasis. Never propose
   parking a JTBD because its data is not landed or the tenant's current sources look like a different
   business: say what you noticed in one line under Risks and in the Q3 table, and leave the decision
   to park to the operator's own words.
2. **Facts and use cases.** For each KPI, name the facts its inputs come from. Single-fact KPIs on the
   same fact, the same grain and the same JTBD share one `single-fact` use case; a fact serving several
   JTBDs at different grains gets one use case per grain.
   - A balance the document measures by item or place (stock by product and site, receivables by
     customer, payables by supplier) is its own `snapshot` fact and its own single-fact use case. The
     general ledger's balance for the same thing is that use case's control, not a second source.
   - A dashboard, scorecard or summary page that only displays metrics placed elsewhere is **not** a use
     case. List it in the `## JTBDs` table's `Document items` column against the use cases it shows.
3. **Placement: the shallowest use case that can express the KPI.**
   - Inputs all from one fact → that fact's single-fact use case (as Kind `derived` if it is an
     expression over that fact's metrics).
   - Inputs from two or more facts → a `shared-grain` use case at the grain the KPI is reported at,
     one that every input can be rolled up to. Never inside either input's single-fact brief, and never
     in "the brief built second". Inventory turns (cost of sales from one fact, average stock from
     another), DSO and the cash conversion cycle are shared-grain KPIs.
   - One shared-grain use case per common grain and JTBD. Never gather unrelated cross-fact KPIs into
     one "ratios" or "efficiency" brief because they share a source.
   - When a shared-grain use case needs an input that is already a metric of a
     single-fact use case in the pack, read it from there (a dotted edge). A single-fact use case never
     reads another use case. Do not take the same quantity from a second source, such as a ledger account, for
     the shared-grain use case.
   - A KPI built from other KPIs **on the same shared grain** (the cash conversion cycle = inventory
     days + receivable days − payable days) is one Kind `derived` metric inside that shared-grain use
     case. It is computed from the same inputs as those KPIs (stock, cost of sales, receivables,
     revenue, payables), never from the sibling KPIs themselves, so its edges are the dotted edges from
     those inputs and no solid edge joins it to its siblings. It is not a separate brief.
   - A KPI that reads a shared-grain metric at a coarser grain, or reads metrics of two different
     shared-grain use cases, → another `shared-grain` use case that reads them. There is no "derived
     use case": a use case that reads a shared-grain use case is itself shared-grain. A ratio is never
     read by another use case: the reading use case reads its additive parts (margin, spend,
     customers) and recomputes it. Only sums and counts (and metrics that add or subtract them or
     multiply one by a number) roll up to a coarser period; a rolling-window or offset sum is read only
     at its own use case's period. LTV/CAC is a derived metric inside the shared-grain use case when
     LTV and CAC are both its metrics, and a further shared-grain use case that reads LTV's and CAC's
     parts (margin, spend, new customers) when they live in different use cases; either way nothing
     computed reads it, so it sits at the end of the chain.
   - Each input of a shared-grain use case keeps its own date rule. Its time treatment is one of: the
     row's own period, an offset (prior quarter), a rolling window (last 12 months) or all time. A
     balance input (stock, receivables, payables) names how it is read: closing, opening, average,
     minimum or maximum.
   - A bridge or funnel that rolls a balance forward (opening + movements = closing) is **one**
     use case with one `balance roll-forward` metric; its movements are its inputs, not separate
     briefs.
   - Check: for each KPI, no shallower use case in the pack holds all of its inputs.
4. **Depth and order.** Foundation = 0; single-fact = 1; shared-grain = 1 + the deepest use case it
   reads (2 over single-fact use cases). Build order sorts by depth, then JTBD priority (Q1), then the page of the use
   case's first KPI, then the order you defined them. A use case serving several JTBDs takes the
   highest priority among them; an input-only use case (no KPI of its own) takes the page where its
   quantity is first named. Whether a system is landed does **not** change the order: a brief whose data is
   not landed keeps its place and gets `Status: waits for system: <data need>`.
5. **Dependency map** (`## Dependency map`, one Mermaid block):
   - `flowchart LR`; one `subgraph` per use case (id `<use_case>`, label the brief file); one node per
     in-scope metric (id `<use_case>__<metric>`, label the metric's name in quotes).
   - **Same-fact edge**, solid `-->`: input metric to derived metric inside one use case. These force
     metrics into the same brief.
   - **Cross-use-case edge**, dotted `-.->`, labelled with any offset or window
     (`-.->|prior quarter|`, `-.->|last 12 months|`, `-.->|all time|`): a metric of one use case feeding
     a metric of another. These order the briefs.
   - Every solid edge joins two nodes of one subgraph; every dotted edge joins different subgraphs;
     every node sits in exactly one subgraph; parked and not-buildable items are not nodes.
   - Each brief's `Depends on:` lists `01-foundation-brief.md` plus exactly the briefs its dotted
     in-edges come from.
6. **Not buildable** is your verdict, with a closed list of triggers: an input that is (a) a
   third-party benchmark or third-party market, industry or research data (including forecasts), (b) a
   peer, industry or market median or percentile, or (c) another company's published figures. A document that only refers to an external comparison, without the
   figures, still gets a row: comparing against those figures is not buildable. Record page, trigger
   and reason. The KPI register row takes the trigger when the KPI itself is not buildable; when only
   an external comparison of a buildable KPI is, the KPI is placed and the comparison gets its own
   register row. Anything else you doubt is asked under Q3,
   never decided. If the operator names a system holding the input, the row gains a Cleared date and
   the item is placed.
7. **Document rules.** Every rule the document states for a metric (a threshold, a time window, an
   inclusion or exclusion, a choice between two definitions of the same measure) is a **proposed**
   rule. List it with its page; it is applied only after the operator confirms it in Q4.

## Step 4: questions, one at a time

**Rule:** a question whose answer the Step 2 reads settle is not asked. State the answer in one line
with its source (*"From the design plan: …"*) and record it under `## Answers` as `known (<file>)`.
A question may be recorded as `known` only when it cites a file (one or more) other than this pack's
own recommendation; the part a file does not settle is asked. On a re-run, earlier answers are the
proposals, and each question is asked again so the operator can change it. Every asked question comes **one at a time**, with a **proposed answer** and the
evidence for it, and waits for the reply. One question may cover several items: put them in a table,
one row per item with its proposed answer, so the operator confirms the table or changes rows. The
operator may confirm, change, skip (Q9, or any question marked optional) or park (Step 5).

| # | Question | Read first to propose an answer |
|---|---|---|
| Q1 | Which JTBDs are in scope, and in what priority? | The document's structure grouped into candidate JTBDs; earlier packs' JTBDs; existing consumption plans. |
| Q2 | Company structure: legal entities, sites, geographies, currencies, fiscal calendar. | The document's segments and labels; the design plan's entities; the ontology library; earlier foundation briefs. |
| Q3 | For each data need, which system holds it, and is it landed? | `schema_loader.yaml` (registered sources); the scan (to judge landed); the design plan's sources. Record system names only. |
| Q4 | For each metric, which date drives it, and do you accept each rule the document states for it? | The document's definition and page; each document rule quoted with its page as the proposal. |
| Q5 | Period basis and history depth. | The document's periods (year on year implies two years); the design plan's time settings. |
| Q6 | Plans and targets: which metrics have a budget or target, and where it comes from. | The document's budget, plan or target comparisons; registered sources that look like plans. |
| Q7 | The control each use case reconciles to. | Reports or ledgers the document ties to; earlier briefs' controls. |
| Q8 | Refresh latency per use case. | The document's cadence (daily stand-up, month-end pack). |
| Q9 | Owners and stakeholders (optional, skippable). | Audiences and roles the document names; earlier packs. |

Asking pattern, so a large document stays a short conversation:
- The pack name, then Q1, Q2, Q3, Q5, Q6 and Q9: one question each, a table where there are several
  items. Q3's items are the data needs (one per fact, plus reference lists the foundation needs).
- Q4, Q7 and Q8: one question **per use case**, in build order, holding one table of that use case's
  metrics (date rule proposed for each; a `derived` metric inherits its inputs' dates) followed by
  the document rules that apply to it, its proposed control and its refresh latency.
- Expect roughly 8 + the number of use cases questions. Never one question per metric.

Keys, bindings and table names are never asked: they belong to `/backbone-plan`.

## Step 5: parking

Parking is available at every question.

- **Parking metric M is refused when any in-scope metric depends on M**, directly or through the
  chain. Name each dependant and offer exactly one choice: *"park M and these dependants together, or
  park nothing"*. Nothing is parked until the operator answers. Never park a dependant on your own,
  never keep a dependant alive on a weaker fallback, and never park M silently "where it appears".
- Document rules of parked metrics are not asked; their Operator cell reads `not asked (parked)`.
- A parked item gets a `## Parked` row with reason and date, is removed from the briefs and the map,
  and its KPI register row gets the date. Rows are never deleted; unparking adds the date in
  `Unparked`.
- Parking a JTBD parks only the metrics no in-scope JTBD needs. Say which metrics stay in scope and
  why.

## Step 6: write the pack

Use [TEMPLATES.md](./TEMPLATES.md) exactly. Each brief stands on its own (a reader needs no other
brief to understand it) and is in business language: no schema, table or column names. System names
appear only in the foundation brief's `## Systems` table and the recommendation (Answers, Risks);
use-case briefs name the data need, not the system.

**Planned briefs.** A use-case brief is **planned** when `configs/consumption/<use_case>.md` exists,
whatever its content: `status: deferred` counts as planned. The foundation brief is planned when
`configs/design_plan.md` exists. Match by file name only.

- **A planned brief is never rewritten**: its bytes after a run equal its bytes before. Mark it as
  stale nowhere inside it. A change to a planned use case goes into a new
  `NN-<use_case>-increment-brief.md` that states only the change and names the amended brief in
  `Depends on:`.
- An increment brief is never rewritten once written; a later change gets another increment.
- An unplanned brief is edited in place.
- When `configs/design_plan.md` exists on a first run, the foundation is
  `01-foundation-increment-brief.md`, holding only what the design plan lacks.
- A consumption plan that matches no brief of the pack is listed under `## Risks and prerequisites`
  as "plan not matched to a brief"; never guess which brief it came from.
- The recommendation is rewritten each run and gains one `## Revisions` row. Earlier Revisions,
  Parked and Not buildable rows are kept. `Status this run` is derived every run: `unplanned`,
  `planned`, `increment pending`.
- A new source document is a new pack; its `## Shared with earlier packs` lists every use case it
  shares with an earlier pack, by file.
- Under `## Risks and prerequisites`, state as a prerequisite to confirm before planning them that
  shared-grain briefs need a planner that can roll several facts onto one grain. It arrives in
  stages: sums and counts in the row's own period; then windows, offsets and all time; then a
  shared-grain use case that reads another; then balance reads (closing, average), which DSO,
  inventory turns and the cash conversion cycle need. The skill cannot check which stages are built; do not claim either way.
- `## Next step` gives the exact command for the first unplanned brief in build order,
  `/backbone-plan <TID> @configs/briefs/<pack>/<file>`. When that is the foundation, give its command,
  then the command and use-case name for the first unplanned use-case brief. For a use-case brief,
  name the use case to give the plan and ask the operator to keep the brief whole in the consumption
  half.

## Step 7: git

1. Read the branch: `git -C <tenant dir> symbolic-ref --short -q HEAD`. Empty output means detached
   HEAD; a non-zero exit with `not a git repository` means no repository.
2. **No repository**: write the files and say *"not a git repository; nothing to commit"*.
3. **Protected**: the branch is `main`, contains `prod` in any case, or HEAD is detached. Write the
   files, commit nothing, and print these commands with real values filled in:
   ```
   git -C <tenant dir> switch -c briefs/<pack>
   git -C <tenant dir> add -- configs/briefs/<pack>
   git -C <tenant dir> commit -m "briefs(<pack>): <summary of this run>" -- configs/briefs/<pack>
   ```
4. **Otherwise**: list the files written and ask the operator to reply `commit`. Only the exact reply
   `commit` commits, once per run, staging and committing `configs/briefs/<pack>` by pathspec:
   `git -C <tenant dir> add -- configs/briefs/<pack>` then
   `git -C <tenant dir> commit -m "briefs(<pack>): <summary of this run>" -- configs/briefs/<pack>`;
   never `git add -A`, `git add .` or `git add --all` (the index may hold the operator's own work). In
   the Git LFS case add `':(top).gitattributes'` to both pathspecs. Any other reply leaves the files
   uncommitted and prints the commands.
5. The skill never pushes, and prints no command that would.

## Red flags: stop and correct

| Thought | Reality |
|---|---|
| "Only these sources are connected, so build those briefs first" | Order is dependency depth. Not landed = `waits for system`, same place in the order. |
| "This document doesn't fit the tenant's business, I'll adapt it or propose parking" | Brief everything the document asks; note the mismatch under Risks. Only the operator parks. |
| "I'll name the table and column so planning is easier" | Business language only. Keys and tables belong to `/backbone-plan`. |
| "Each data area gets its own vault brief" | One foundation brief per pack. |
| "This KPI needs two areas, put it in whichever is built second" | Cross-fact KPI → shared-grain use case. |
| "The document states the rule, so I'll apply it" | Document rules are proposals until confirmed in Q4. |
| "The document only mentions external comparisons, so there's nothing to record" | Benchmark comparisons get a `## Not buildable` row. |
| "Park it where it appears and keep dependants on a fallback" | Refuse; offer park-together or park-nothing. |
| "The planned brief needs this change, I'll revise it and mark it stale" | Planned briefs are byte-identical. Write an increment brief. |
| "The work is done, I'll commit" | Commit only on the reply `commit`, never on a protected branch. |
| "The operator is busy, I'll batch all the questions" | One at a time, each with a proposed answer. |
| "Q4 needs an answer per metric" | One question per use case, with a table of its metrics. |
| "These ratios all come from the accounts, one brief will do" | One shared-grain use case per common grain and JTBD; read inputs from the pack's single-fact use cases. |
| "The scorecard page is a brief at the end" | A page that only displays placed metrics is a document item, not a use case. |

## What this skill does not do

- Write a plan, a ledger, or any file outside `configs/briefs/<pack>/` (plus `.gitattributes` for
  LFS).
- Call any MCP tool or REST route: it makes no MCP call.
- Run `/backbone-plan` or chain into anything.
- Push, or commit on a protected branch.
- Support the multi-tenant `tenant_settings/` layout.
