# Drafting rounds until nuScr accepts

Each row is 10 drafting episodes of one model on one use case, with at most 8 rounds per episode. Every count is episodes out of 10. The intent column is filled for Finance and SDLC only.

|Model|Use case|First draft accepted|Accepted within 8 rounds|Rounds needed by the accepted ones|Accepted and meets the intent rules|Accepted and same role pairs as the paper's protocol|Tokens|
|---|---|---:|---:|---|---:|---:|---:|
|gpt-5.4|Finance|0|9|3, 3, 3, 3, 3, 4, 4, 6, 6|9|0|50,383|
|gpt-5.4|AgenticPay|10|10|1, 1, 1, 1, 1, 1, 1, 1, 1, 1|not checked|10|4,843|
|gpt-5.4|React 18|0|9|3, 3, 3, 3, 4, 4, 4, 6, 6|not checked|9|80,871|
|gpt-5.4|SDLC|0|4|2, 3, 4, 5|3|1|263,140|
|gpt-5.6-sol|Finance|2|10|1, 1, 2, 2, 2, 2, 2, 2, 2, 2|10|0|22,542|
|gpt-5.6-sol|AgenticPay|10|10|1, 1, 1, 1, 1, 1, 1, 1, 1, 1|not checked|10|9,846|
|gpt-5.6-sol|React 18|2|10|1, 1, 2, 2, 2, 2, 2, 2, 3, 3|not checked|10|37,706|
|gpt-5.6-sol|SDLC|3|10|1, 1, 1, 2, 3, 3, 4, 4, 4, 4|10|0|90,935|

## Share of episodes accepted by each round

Each cell is the share of episodes in which nuScr had accepted a draft by that round. Round 1 is the first draft, with no feedback. "All four use cases" counts the 40 episodes of that model together.

**gpt-5.4**

|Use case|Episodes|Round 1|Within 2 rounds|Within 3 rounds|Within 4 rounds|Within 8 rounds|
|---|---:|---:|---:|---:|---:|---:|
|Finance|10|0%|0%|50%|70%|90%|
|AgenticPay|10|100%|100%|100%|100%|100%|
|React 18|10|0%|0%|40%|70%|90%|
|SDLC|10|0%|10%|20%|30%|40%|
|**All four use cases**|40|25%|27.5%|52.5%|67.5%|80%|

**gpt-5.6-sol**

|Use case|Episodes|Round 1|Within 2 rounds|Within 3 rounds|Within 4 rounds|Within 8 rounds|
|---|---:|---:|---:|---:|---:|---:|
|Finance|10|20%|100%|100%|100%|100%|
|AgenticPay|10|100%|100%|100%|100%|100%|
|React 18|10|20%|80%|100%|100%|100%|
|SDLC|10|30%|40%|60%|100%|100%|
|**All four use cases**|40|42.5%|80%|90%|100%|100%|

