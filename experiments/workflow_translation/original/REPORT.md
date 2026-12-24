# Translation and nuScr check of the LLM-written workflows

Workflows checked: 88. Each cell counts workflows; GCR is successes over trials of those workflows.

|Configuration|Class|Workflows|Their trials|GCR successes|Median coverage of delivered messages|
|---|---|---:|---:|---:|---:|
|C1-FSM|nuscr_accepted|14|96|35|1.0|
|C1-FSM|nuscr_rejected|13|126|37|1.0|
|C1-FSM|nuscr_rejected_same_label|10|84|14|1.0|
|C1-FSM|dead_end|19|174|33|1.0|
|C1-FSM|no_fixed_order|23|222|49|N/A|
|C1-FSM|translation_unreadable|1|18|12|1.0|
|Fixed workflows written for Microsoft Agent Framework|no_fixed_order|4|720|19|N/A|
|Fixed workflows written for LangGraph|no_fixed_order|4|720|93|N/A|
