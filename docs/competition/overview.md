# Description

## The problem

Before a paper is published, a few experts review it, but they rarely have time to re-run the code or check every number. Errors slip through, and reviews often don't show where the evidence is, so no one can easily verify them. This hackathon explores how AI can check every claim and show its work.
Your challenge

Build an AI system that reviews scientific papers. For each paper in a collection, your system reads the paper, its supplementary data, and its code (when provided), checks whether the evidence supports the main claims, and produces a review dossier in which every finding points back to its exact source.

You can use one model, several AI agents, or any workflow that combines models and code. This is an individual competition.

## What your system must do

    Review every paper. Check methods, results, figures, tables, and supplements against the paper's main claims.
    Check the data and code. When data tables or code are supplied, check whether they support or reproduce the reported results.
    Trace every finding. Cite the paper ID and exact location (section, page, figure, table, or file and line) for every claim your review makes.
    Write one dossier per paper, then a short summary of the whole collection.

## The review dossier (one per paper)

    Summary: what the paper claims, in 150 words or fewer
    Main claims: the paper's key claims, numbered
    Evidence check: for each claim, a verdict (Verified / Contradicted / Cannot be assessed) with citations
    Data and code check: what was verified, what failed, and what could not be run
    Reporting gaps: documented problems kept separate from missing information
    Questions for the authors
    Recommendation: Accept / Minor revision / Major revision / Reject, with a confidence level

Collection summary

After all dossiers are complete, summarize the collection: conflicting findings across papers, studies that share the same data, and what further evidence is needed.
