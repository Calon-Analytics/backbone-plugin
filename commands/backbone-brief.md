---
name: backbone-brief
description: Turn a source document (a report pack, dashboard catalogue or KPI guide) into a recommendation and an ordered brief pack under configs/briefs/<pack>/, asking only the scope questions the document and the tenant cannot answer. Writes brief files only; each brief is planned later with /backbone-plan, one at a time. Claude Code only, run from the tenant directory.
argument-hint: <path/to/document.pdf> [pack-name]
---

# /backbone-brief

Run the `brief-from-document` skill. The first argument is the path to the source document; the
optional second is the pack name. With no argument the skill lists the packs under `configs/briefs/`
and re-runs the one you choose.

The skill reads the document and what the tenant already holds, asks only the questions those cannot
answer (one at a time, each with a proposed answer), and writes one pack folder:
`00-recommendation.md`, a foundation brief, and one brief per use case in dependency order, plus a
copy of the document. It writes no plan and makes no MCP call. Plan each brief afterwards with
`/backbone-plan`, one at a time, in the order the recommendation gives.

It commits only when you reply `commit`, never on `main` or a branch whose name contains `prod`
(there it prints the git commands instead), and never pushes.
