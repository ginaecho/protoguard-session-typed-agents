# Run-time results: the whole protocol given to the team as text, no enforcement

Each row is one protocol with one model. Counts are trials. GCG, GCR and CAT use the rules of the paper's no-protocol trials and are given for Finance and SDLC.

|Model|Use case|Protocol|nuScr|Trials|Ended on final label|Stalled|Message limit|Provider fault|GCR|CAT|Tokens|
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
|gpt-5.4|Finance|finance_valid|accepted|30|30|0|0|0|13|0|518,791|
|gpt-5.4|Finance|finance_llm_draft_rejected|rejected|30|17|13|0|0|0|9|464,196|
|gpt-5.4|Finance|finance_bad|rejected|30|30|0|0|0|13|0|490,179|
|gpt-5.4|AgenticPay|agenticpay_valid|accepted|30|30|0|0|0|||253,315|
|gpt-5.4|React 18|react18_valid|accepted|30|2|20|8|0|||5,224,469|
|gpt-5.4|React 18|react18_bad|rejected|30|0|24|6|0|||4,609,886|
|gpt-5.4|SDLC S1|sdlc_valid_S1|accepted|30|30|0|0|0|30|0|2,378,148|
|gpt-5.4|SDLC S1|sdlc_bad_devops_not_told_S1|rejected|30|30|0|0|0|30|0|2,324,397|
|gpt-5.4|SDLC S1|sdlc_bad_reviewers_not_told_S1|rejected|30|30|0|0|0|0|0|1,160,157|
|gpt-5.4|SDLC S2|sdlc_valid_S2|accepted|30|30|0|0|0|27|0|2,401,787|
|gpt-5.4|SDLC S2|sdlc_bad_devops_not_told_S2|rejected|30|27|3|0|0|0|0|2,379,642|
|gpt-5.4|SDLC S2|sdlc_bad_reviewers_not_told_S2|rejected|30|30|0|0|0|0|0|1,156,306|
|gpt-5.4|SDLC S4|sdlc_valid_S4|accepted|30|12|0|18|0|0|0|3,965,028|
|gpt-5.4|SDLC S4|sdlc_bad_devops_not_told_S4|rejected|30|20|0|10|0|0|0|3,900,795|
|gpt-5.4|SDLC S4|sdlc_bad_reviewers_not_told_S4|rejected|30|18|0|12|0|0|0|2,908,790|
|gpt-5.6-sol|Finance|finance_valid|accepted|30|4|26|0|0|4|0|669,198|
|gpt-5.6-sol|Finance|finance_llm_draft_rejected|rejected|30|0|30|0|0|0|0|413,378|
|gpt-5.6-sol|Finance|finance_bad|rejected|30|9|21|0|0|4|0|745,443|
|gpt-5.6-sol|AgenticPay|agenticpay_valid|accepted|30|30|0|0|0|||256,129|
|gpt-5.6-sol|React 18|react18_valid|accepted|30|0|30|0|0|||581,247|
|gpt-5.6-sol|React 18|react18_bad|rejected|30|0|30|0|0|||619,507|
|gpt-5.6-sol|SDLC S1|sdlc_valid_S1|accepted|30|30|0|0|0|30|0|2,494,650|
|gpt-5.6-sol|SDLC S1|sdlc_bad_devops_not_told_S1|rejected|30|30|0|0|0|30|0|2,448,673|
|gpt-5.6-sol|SDLC S1|sdlc_bad_reviewers_not_told_S1|rejected|30|30|0|0|0|0|0|1,204,193|
|gpt-5.6-sol|SDLC S2|sdlc_valid_S2|accepted|30|30|0|0|0|30|0|2,487,849|
|gpt-5.6-sol|SDLC S2|sdlc_bad_devops_not_told_S2|rejected|30|0|30|0|0|0|0|2,733,036|
|gpt-5.6-sol|SDLC S2|sdlc_bad_reviewers_not_told_S2|rejected|30|30|0|0|0|0|0|1,200,469|
|gpt-5.6-sol|SDLC S4|sdlc_valid_S4|accepted|30|29|1|0|0|10|0|5,658,884|
|gpt-5.6-sol|SDLC S4|sdlc_bad_devops_not_told_S4|rejected|30|0|30|0|0|0|0|2,869,781|
|gpt-5.6-sol|SDLC S4|sdlc_bad_reviewers_not_told_S4|rejected|30|28|2|0|0|0|0|3,839,314|
