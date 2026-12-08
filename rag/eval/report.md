# SkillBridge retrieval evaluation

- Queries: **53** (hand-labelled, binary relevance)
- KB version: `738710062864b444` · generated 2026-12-08 13:47
- Dense index: openai/text-embedding-3-small (dim 1536, 585 docs)


## Overall

| mode | recall@1 | recall@5 | recall@10 | hit@5 | mrr@10 | ndcg@10 |
|---|---|---|---|---|---|---|
| bm25 | 0.376 | 0.539 | 0.577 | 0.641 | 0.560 | 0.536 |
| dense | 0.511 | 0.909 | 0.958 | 0.981 | 0.876 | 0.871 |
| hybrid | 0.456 | 0.767 | 0.837 | 0.868 | 0.756 | 0.744 |

## By query type (Recall@5 / MRR@10)

| mode | branch (n=5) | keyword (n=18) | paraphrase (n=30) |
|---|---|---|---|
| bm25 | 0.80 / 0.70 | 1.00 / 0.97 | 0.22 / 0.29 |
| dense | 1.00 / 0.90 | 1.00 / 0.93 | 0.84 / 0.84 |
| hybrid | 1.00 / 1.00 | 1.00 / 0.97 | 0.59 / 0.59 |

## Misses for `hybrid` (no relevant doc in top 5)

- `p01` *how do I learn to package apps in containers* → got skill:Java, skill:Flutter, skill:Flask
- `p06` *designing app screens and user interfaces* → got skill:Layout Design, skill:Product Design, skill:Schematic Design
- `p12` *describing digital circuits in hardware description languages* → got skill:Circuit Design, role:Hardware Design Engineer, skill:Digital Electronics
- `p13` *testing new medicines on human volunteers* → got skill:Testing, skill:Sterility Testing, role:Test Engineer (Electronics)
- `p20` *simulating stress and strain on mechanical parts* → got skill:Pipe Stress Analysis, skill:Mechanical Design, branch:Mechanical
- `p24` *deploying and monitoring ML models in production* → got skill:Monitoring, skill:Machine Learning, role:ML Engineer
- `p25` *building chatbots on top of large language models* → got skill:NLP, skill:Python, skill:Kotlin

Metrics: Recall@k = share of relevant docs in the top k; Hit@k = at least one relevant in top k; MRR = 1/rank of the first relevant doc; nDCG@10 = rank-discounted gain normalised by the ideal ranking.
