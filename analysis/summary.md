# TLQ LLM comparison: analysis summary

All numbers come from analysis/analyze.py. Runtime is SAAF runtime_ms unless it says otherwise.

## Runs
- warm: 900 runs, 0 failed
- scaling: 180 runs, 0 failed
- cold: 90 runs, 0 failed
- concurrency: 720 runs, 0 failed

## Prompt iterations and consistency
- transform / claude: 2 version(s), first correct v1, regressions 0, correct runs on the final version 3/3
- transform / chatgpt: 2 version(s), first correct v2, regressions 0, correct runs on the final version 3/3
- transform / gemini: 2 version(s), first correct v1, regressions 0, correct runs on the final version 3/3
- load / claude: 1 version(s), first correct v1, regressions 0, correct runs on the final version 3/3
- load / chatgpt: 1 version(s), first correct v1, regressions 0, correct runs on the final version 3/3
- load / gemini: 1 version(s), first correct v1, regressions 0, correct runs on the final version 3/3
- query / claude: 1 version(s), first correct v1, regressions 0, correct runs on the final version 3/3
- query / chatgpt: 1 version(s), first correct v1, regressions 0, correct runs on the final version 3/3
- query / gemini: 1 version(s), first correct v1, regressions 0, correct runs on the final version 3/3

## Strict correctness checks
- load / chatgpt: 2 of 2 passed
- load / claude: 2 of 2 passed
- load / gemini: 2 of 2 passed
- query / chatgpt: 6 of 6 passed
- query / claude: 6 of 6 passed
- query / gemini: 6 of 6 passed

## RQ1 Performance: warm runtime at 100k rows
- Transform: Claude 1,592 ms (SD 35, CV 2.2%), ChatGPT 1,568 ms (SD 39, CV 2.5%), Gemini 1,353 ms (SD 28, CV 2.1%)
- Load: Claude 1,286 ms (SD 29, CV 2.3%), ChatGPT 1,276 ms (SD 45, CV 3.5%), Gemini 1,210 ms (SD 33, CV 2.7%)
- Query: Claude 247 ms (SD 80, CV 32.3%), ChatGPT 281 ms (SD 8, CV 2.9%), Gemini 286 ms (SD 22, CV 7.7%)
- Full pipeline (T+L+Q): Claude 3,125 ms (SD 100, CV 3.2%), ChatGPT 3,125 ms (SD 65, CV 2.1%), Gemini 2,849 ms (SD 54, CV 1.9%)

Medians: Transform Claude 1,589, ChatGPT 1,562, Gemini 1,348; Load Claude 1,284, ChatGPT 1,270, Gemini 1,204; Query Claude 231, ChatGPT 279, Gemini 278; Full pipeline (T+L+Q) Claude 3,104, ChatGPT 3,115, Gemini 2,838

Pairwise tests. Percentages always mean the faster model takes that much less time than the slower one. A difference counts as real only when both the Welch t-test and the Mann-Whitney U test pass the Bonferroni threshold (p < 0.0167):
- Transform, Claude vs ChatGPT: ChatGPT is 1.5% faster than Claude (24 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Transform, Claude vs Gemini: Gemini is 15.0% faster than Claude (239 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Transform, ChatGPT vs Gemini: Gemini is 13.7% faster than ChatGPT (215 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Load, Claude vs ChatGPT: no clear difference (10 ms apart); t-test p = 0.067, Mann-Whitney p = 0.002
- Load, Claude vs Gemini: Gemini is 6.0% faster than Claude (77 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Load, ChatGPT vs Gemini: Gemini is 5.2% faster than ChatGPT (67 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Query, Claude vs ChatGPT: Claude is 12.0% faster than ChatGPT (34 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Query, Claude vs Gemini: Claude is 13.8% faster than Gemini (40 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Query, ChatGPT vs Gemini: no clear difference (6 ms apart); t-test p = 0.013, Mann-Whitney p = 0.396
- Full pipeline (T+L+Q), Claude vs ChatGPT: no clear difference (0 ms apart); t-test p = 0.990, Mann-Whitney p = 0.223
- Full pipeline (T+L+Q), Claude vs Gemini: Gemini is 8.8% faster than Claude (276 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Full pipeline (T+L+Q), ChatGPT vs Gemini: Gemini is 8.8% faster than ChatGPT (276 ms less); t-test p < 0.001, Mann-Whitney p < 0.001

When quoting a single number in the report, use the median. Claude's Query mean (247 ms) is pulled up by 3 slow runs; its median is 231 ms.

## RQ1 Scaling: 10k to 1M
- Transform / Claude: median 258 ms at 10k, 1,589 ms at 100k, 14,170 ms at 1M (54.8x from 10k to 1M)
- Transform / ChatGPT: median 246 ms at 10k, 1,562 ms at 100k, 14,144 ms at 1M (57.4x from 10k to 1M)
- Transform / Gemini: median 256 ms at 10k, 1,348 ms at 100k, 11,392 ms at 1M (44.5x from 10k to 1M)
- Load / Claude: median 225 ms at 10k, 1,284 ms at 100k, 11,603 ms at 1M (51.6x from 10k to 1M)
- Load / ChatGPT: median 182 ms at 10k, 1,270 ms at 100k, 11,875 ms at 1M (65.2x from 10k to 1M)
- Load / Gemini: median 210 ms at 10k, 1,204 ms at 100k, 11,014 ms at 1M (52.6x from 10k to 1M)
- Query / Claude: median 97 ms at 10k, 231 ms at 100k, 2,056 ms at 1M (21.2x from 10k to 1M)
- Query / ChatGPT: median 78 ms at 10k, 279 ms at 100k, 2,610 ms at 1M (33.7x from 10k to 1M)
- Query / Gemini: median 108 ms at 10k, 278 ms at 100k, 2,318 ms at 1M (21.4x from 10k to 1M)

Outliers (more than 3x the median of their group). They stay in the warm stats above (that is why Claude Query has a high CV, its median is steady) and are left out of the 1M tests below. Low utilizedCPUs means the run was waiting, not working, so these look like AWS hiccups rather than the code:
- scaling round 5, chatgpt transform 1M: 74,928 ms (utilizedCPUs 0.18)
- warm round 39, claude query 100k: 830 ms (utilizedCPUs 0.195)
- warm round 45, claude query 100k: 719 ms (utilizedCPUs 0.239)

Pairwise tests at 1M (same rules as above):
- Transform, Claude vs ChatGPT: no clear difference (3 ms apart); t-test p = 0.969, Mann-Whitney p = 0.653
- Transform, Claude vs Gemini: Gemini is 19.2% faster than Claude (2,716 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Transform, ChatGPT vs Gemini: Gemini is 19.2% faster than ChatGPT (2,719 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Load, Claude vs ChatGPT: no clear difference (299 ms apart); t-test p = 0.015, Mann-Whitney p = 0.019
- Load, Claude vs Gemini: Gemini is 5.2% faster than Claude (600 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Load, ChatGPT vs Gemini: Gemini is 7.5% faster than ChatGPT (899 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Query, Claude vs ChatGPT: Claude is 21.2% faster than ChatGPT (554 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Query, Claude vs Gemini: Claude is 11.8% faster than Gemini (275 ms less); t-test p < 0.001, Mann-Whitney p < 0.001
- Query, ChatGPT vs Gemini: Gemini is 10.7% faster than ChatGPT (279 ms less); t-test p < 0.001, Mann-Whitney p < 0.001

## RQ3 Cold starts
- After 5 min idle: 9 of 45 runs were cold (20%)
- After 10 min idle: 44 of 45 runs were cold (98%)

- Transform / Claude: init 505 ms, cold total 2,154 ms vs warm 1,592 ms (+35%), 6 cold runs
- Transform / ChatGPT: init 479 ms, cold total 2,070 ms vs warm 1,568 ms (+32%), 6 cold runs
- Transform / Gemini: init 501 ms, cold total 1,918 ms vs warm 1,353 ms (+42%), 6 cold runs
- Load / Claude: init 432 ms, cold total 1,945 ms vs warm 1,286 ms (+51%), 5 cold runs
- Load / ChatGPT: init 488 ms, cold total 1,889 ms vs warm 1,276 ms (+48%), 6 cold runs
- Load / Gemini: init 480 ms, cold total 1,823 ms vs warm 1,210 ms (+51%), 6 cold runs
- Query / Claude: init 335 ms, cold total 818 ms vs warm 247 ms (+231%), 6 cold runs
- Query / ChatGPT: init 327 ms, cold total 835 ms vs warm 281 ms (+197%), 6 cold runs
- Query / Gemini: init 311 ms, cold total 827 ms vs warm 286 ms (+189%), 6 cold runs

## RQ3 Concurrency
- Transform / Claude: warm runs at 1 1,596 ms vs at 10 1,588 ms (-0.5%), p = 0.590
- Transform / ChatGPT: warm runs at 1 1,560 ms vs at 10 1,558 ms (-0.1%), p = 0.957
- Transform / Gemini: warm runs at 1 1,350 ms vs at 10 1,338 ms (-0.9%), p = 0.193
- Load / Claude: warm runs at 1 1,301 ms vs at 10 1,307 ms (+0.5%), p = 0.753
- Load / ChatGPT: warm runs at 1 1,264 ms vs at 10 1,273 ms (+0.7%), p = 0.371
- Load / Gemini: warm runs at 1 1,210 ms vs at 10 1,204 ms (-0.5%), p = 0.716
- Query / Claude: warm runs at 1 232 ms vs at 10 229 ms (-1.2%), p = 0.838
- Query / ChatGPT: warm runs at 1 283 ms vs at 10 284 ms (+0.4%), p = 0.668
- Query / Gemini: warm runs at 1 272 ms vs at 10 279 ms (+2.6%), p = 0.034

- Concurrency 1: 0 of 45 runs started a new container
- Concurrency 5: 30 of 225 runs started a new container
- Concurrency 10: 51 of 450 runs started a new container

## Peak memory (fresh containers only)
- Transform / Claude at 100k: 137 MB average peak over 15 fresh run(s)
- Transform / ChatGPT at 100k: 124 MB average peak over 15 fresh run(s)
- Transform / Gemini at 100k: 138 MB average peak over 15 fresh run(s)
- Transform / Gemini at 1M: 461 MB average peak over 1 fresh run(s)
- Load / Claude at 100k: 192 MB average peak over 14 fresh run(s)
- Load / ChatGPT at 100k: 128 MB average peak over 15 fresh run(s)
- Load / Gemini at 100k: 160 MB average peak over 15 fresh run(s)
- Query / Claude at 100k: 133 MB average peak over 15 fresh run(s)
- Query / ChatGPT at 100k: 119 MB average peak over 15 fresh run(s)
- Query / Gemini at 100k: 122 MB average peak over 15 fresh run(s)

Note: Lambda reports peak memory per container, so a warm container keeps the highest value it has ever reached. Only fresh containers give a clean per-run number, and almost all fresh containers ran the 100k file. Every function stayed far under the 2048 MB limit.
