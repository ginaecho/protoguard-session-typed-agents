## Selective uncapped revision: 640 retained + 80 replacements

These are confirmed communication outcomes from a selective replacement dataset, not a fresh 720-run acquisition.
Token and dollar figures below describe recorded provider usage. Two selected trials retain unknown additional spend.
GCG and GCR unknowns are not counted as successes. Broad CAT includes task-specific liveness outcomes and is not an unsafe-action rate.

|Case|Trials|GCG|GCR|Unknown GCG/GCR|Unsafe|Broad CAT|Recorded tokens|Saved responses|Usage incomplete|
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|
|Finance|120|39|31|0/0|1|1|3,665,379|1,619|0|
|AgenticPay|120|46|40|7/5|36|49|6,239,245|1,809|0|
|React 18|120|2|2|0/0|2|110|68,935,110|3,825|0|
|SDLC|360|107|107|0/0|7|7|29,002,558|8,621|2|
|All|720|194|180|7/5|46|167|107,842,292|15,874|2|

|Model|Case|n|GCG|GCR|Unsafe|Broad CAT|Input|Output|Cached subset|Recorded total|Responses|Recorded est. USD|Recorded tok/GCR|Median wall s|Usage incomplete|
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|gpt-5.4|Finance|30|9|9|0|0|1,062,247|63,703|504,704|1,125,950|458|2.4756|125,105.6|272.3|0|
|gpt-5.4|AgenticPay|30|5|4|18|24|623,416|31,856|217,216|655,272|435|1.5476|163,818.0|205.8|0|
|gpt-5.4|React 18|30|0|0|0|30|8,531,288|41,178|7,574,912|8,572,466|734|4.9023|N/A|129.4|0|
|gpt-5.4|SDLC|90|39|39|0|0|4,902,701|117,898|2,072,192|5,020,599|1,821|9.3628|128,733.3|773.6|0|
|gpt-5-mini|Finance|30|13|8|0|0|1,102,660|427,468|551,296|1,530,128|457|1.8118|191,266.0|317.4|0|
|gpt-5-mini|AgenticPay|30|12|12|3|3|436,303|235,374|119,040|671,677|339|0.9955|55,973.1|225.8|0|
|gpt-5-mini|React 18|30|0|0|2|27|35,667,332|984,604|29,128,576|36,651,936|1,394|7.7978|N/A|2593.7|0|
|gpt-5-mini|SDLC|90|68|68|0|0|3,917,885|555,332|1,708,416|4,473,217|1,823|3.0703|65,782.6|969.3|0|
|DeepSeek-V4-Pro|Finance|30|4|4|1|1|363,010|36,080|213,200|399,090|305|0.4161|99,772.5|105.7|0|
|DeepSeek-V4-Pro|AgenticPay|30|14|14|9|16|279,811|20,454|176,472|300,265|255|0.2757|21,447.5|194.8|0|
|DeepSeek-V4-Pro|React 18|30|2|2|0|24|12,296,061|66,838|9,385,784|12,362,899|893|6.6105|6,181,449.5|472.1|0|
|DeepSeek-V4-Pro|SDLC|90|0|0|0|0|2,491,447|96,023|1,623,444|2,587,470|1,446|2.0718|N/A|449.9|0|
|DeepSeek-V4-Flash|Finance|30|13|10|0|0|572,918|37,293|337,964|610,211|399|0.0731|61,021.1|936.1|0|
|DeepSeek-V4-Flash|AgenticPay|30|15|10|6|6|4,554,945|57,086|3,286,344|4,612,031|780|0.3622|461,203.1|1013.8|0|
|DeepSeek-V4-Flash|React 18|30|0|0|0|29|11,314,499|33,310|9,035,416|11,347,809|804|0.7030|N/A|1364.0|0|
|DeepSeek-V4-Flash|SDLC|90|0|0|7|7|16,711,073|210,199|11,162,008|16,921,272|3,531|1.4741|N/A|3494.4|2|

|Scope|First GCG|First GCR|Business attempts|Infra retries|Summed wall s|Summed queue s|Queue-excluded wall s|
|---|---:|---:|---:|---:|---:|---:|---:|
|Finance|39|31|120|0|60851.26|36948.52|23902.74|
|AgenticPay|43|37|179|2|65766.43|45163.04|20603.40|
|React 18|2|2|120|0|170650.55|135546.64|35103.92|
|SDLC|107|107|360|6|494221.38|369897.50|124323.88|
|All|191|177|779|8|791489.63|587555.69|203933.94|

Summed concurrent trial durations are not campaign elapsed time. Queue-excluded wall time is not CPU time.

|Scope|GCG Wilson 95%|GCR Wilson 95%|Unsafe Wilson 95%|Broad CAT Wilson 95%|
|---|---|---|---|---|
|Finance|[24.8%, 41.3%]|[18.8%, 34.3%]|[0.1%, 4.6%]|[0.1%, 4.6%]|
|AgenticPay|[30.1%, 47.3%]|[25.5%, 42.2%]|[22.5%, 38.7%]|[32.5%, 49.8%]|
|React 18|[0.5%, 5.9%]|[0.5%, 5.9%]|[0.5%, 5.9%]|[85.3%, 95.4%]|
|SDLC|[25.2%, 34.6%]|[25.2%, 34.6%]|[0.9%, 4.0%]|[0.9%, 4.0%]|
|All|[23.8%, 30.3%]|[22.0%, 28.3%]|[4.8%, 8.4%]|[20.3%, 26.4%]|

|Scope|Recorded tok/GCR, clustered 95% CI|Recorded est. USD/GCR, clustered 95% CI|Zero-success resamples|
|---|---|---|---:|
|Finance|118,238.0 [63,189.6200, 264,543.1250]|0.1541 [0.0890, 0.3352]|0|
|AgenticPay|155,981.1 [29,577.8596, 532,015.2381]|0.0795 [0.0439, 0.1703]|0|
|React 18|34,467,555.0 [unbounded]|10.0068 [unbounded]|7289|
|SDLC|271,051.9 [104,952.7698, 603,634.6757]|0.1493 [0.0931, 0.2798]|0|
|All|599,123.8 [338,454.6787, 970,494.5833]|0.2442 [0.1702, 0.3649]|0|

Bootstrap intervals cover sampling variation of recorded usage only, not unresolved provider spend.

### Complete acquisition ledger

This ledger includes the old baseline, superseded reruns, interrupted work and recovered provider receipts.
Copied receipts are deduplicated by provider response ID. None of these costs disappear when a result is replaced.

|Stage|Recorded total tokens|Recorded responses|Recorded est. USD|
|---|---:|---:|---:|
|all_runtime_generations|130,859,556|19,788|50.7828|
|authoring|3,633,057|224|6.2164|
|source_assessment|2,991,437|240|3.6942|
|all_recorded_stages|137,484,050|20,252|60.6934|
