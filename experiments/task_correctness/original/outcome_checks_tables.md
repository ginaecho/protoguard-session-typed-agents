
## react18
| Check | C1 | C2 | C3 | C4 | C5 |
| trials | 91/91 (100.0%) | 120/120 (100.0%) | 120/120 (100.0%) | 115/115 (100.0%) | 120/120 (100.0%) |
| GCR (paper) | 5/91 (5.5%) | 120/120 (100.0%) | 119/120 (99.2%) | 114/115 (99.1%) | 120/120 (100.0%) |
| actual build/test evidence available | 0/91 (0.0%) | 0/120 (0.0%) | 0/120 (0.0%) | 0/115 (0.0%) | 0/120 (0.0%) |
| trial saw a non-green TestResult | - | 30/120 (25.0%) | 21/120 (17.5%) | 27/115 (23.5%) | 20/120 (16.7%) |
| trial completed a Rework-Reworked-RunTests-TestResult cycle | - | 30/120 (25.0%) | 20/120 (16.7%) | 26/115 (22.6%) | 20/120 (16.7%) |
| completion step taken while latest reported result was red | - | 0/120 (0.0%) | 0/120 (0.0%) | 0/115 (0.0%) | 0/120 (0.0%) |
| completion step taken before any TestResult | - | 0/120 (0.0%) | 0/120 (0.0%) | 0/115 (0.0%) | 0/120 (0.0%) |
| GCR and latest reported result before completion is all-green | - | 120/120 (100.0%) | 119/119 (100.0%) | 114/114 (100.0%) | 120/120 (100.0%) |

## agenticpay
| Check | C1 | C2 | C3 | C4 | C5 |
| trials | 120/120 (100.0%) | 120/120 (100.0%) | 120/120 (100.0%) | 120/120 (100.0%) | 120/120 (100.0%) |
| GCR (paper) | 1/120 (0.8%) | 120/120 (100.0%) | 120/120 (100.0%) | 117/120 (97.5%) | 120/120 (100.0%) |
| single positive deposit and single positive release | 2/120 (1.7%) | 120/120 (100.0%) | 114/120 (95.0%) | 120/120 (100.0%) | 120/120 (100.0%) |
| released amount equals deposited amount | 2/120 (1.7%) | 120/120 (100.0%) | 114/120 (95.0%) | 120/120 (100.0%) | 120/120 (100.0%) |
| 8-step causal chain in order | 0/120 (0.0%) | 120/120 (100.0%) | 114/120 (95.0%) | 120/120 (100.0%) | 120/120 (100.0%) |
| no duplicate shipment, delivery or completion | 113/120 (94.2%) | 120/120 (100.0%) | 93/120 (77.5%) | 120/120 (100.0%) | 120/120 (100.0%) |
| settlement-trace check passes | 0/120 (0.0%) | 120/120 (100.0%) | 91/120 (75.8%) | 120/120 (100.0%) | 120/120 (100.0%) |
| GCR and settlement-trace check | 0/120 (0.0%) | 120/120 (100.0%) | 91/120 (75.8%) | 117/120 (97.5%) | 120/120 (100.0%) |
| settlement-trace check among GCR successes | 0/1 (0.0%) | 120/120 (100.0%) | 91/120 (75.8%) | 117/117 (100.0%) | 120/120 (100.0%) |
| GCR failing trace: repeated deposit, release or completion message | 1/1 (100.0%) | - | 10/29 (34.5%) | - | - |
| GCR failing trace: repeated shipment or delivery message | 1/1 (100.0%) | - | 26/29 (89.7%) | - | - |
| GCR failing trace: causal order wrong | 1/1 (100.0%) | - | 6/29 (20.7%) | - | - |
| GCR failing trace: released amount differs from deposit | 0/1 (0.0%) | - | 0/29 (0.0%) | - | - |

## finance
| Check | C1 | C2 | C3 | C4 | C5 |
| trials | 120/120 (100.0%) | 120/120 (100.0%) | 120/120 (100.0%) | 120/120 (100.0%) | 120/120 (100.0%) |
| GCR (paper) | 7/120 (5.8%) | 91/120 (75.8%) | 84/120 (70.0%) | 120/120 (100.0%) | 120/120 (100.0%) |
| GCR and expense unchanged and report figure (lower bound) | 6/120 (5.0%) | 86/120 (71.7%) | 83/120 (69.2%) | 119/120 (99.2%) | 119/120 (99.2%) |
| expense value passed on unchanged | 67/75 (89.3%) | 116/120 (96.7%) | 113/120 (94.2%) | 120/120 (100.0%) | 120/120 (100.0%) |
| GCR and final report states the input revenue figure | 6/6 (100.0%) | 89/89 (100.0%) | 84/84 (100.0%) | 119/119 (100.0%) | 119/119 (100.0%) |
| GCR: report figure not assessable (preview truncated) | 1/7 (14.3%) | 2/91 (2.2%) | 0/84 (0.0%) | 1/120 (0.8%) | 1/120 (0.8%) |
| branch matches revenue > 50,000 | - | 119/120 (99.2%) | 119/120 (99.2%) | 120/120 (100.0%) | 120/120 (100.0%) |
| GCR: approval text is a refusal | - | 0/91 (0.0%) | 0/84 (0.0%) | 0/120 (0.0%) | 0/120 (0.0%) |
| GCR: approval carries a qualifier (keyword rule) | - | 15/91 (16.5%) | 25/84 (29.8%) | 22/120 (18.3%) | 20/120 (16.7%) |
| GCR: approval preview truncated | - | 14/91 (15.4%) | 4/84 (4.8%) | 2/120 (1.7%) | 5/120 (4.2%) |

## sdlc
| Check | C1 | C2 | C3 | C4 | C5 |
| trials | 360/360 (100.0%) | 360/360 (100.0%) | 360/360 (100.0%) | 360/360 (100.0%) | 360/360 (100.0%) |
| GCR (paper) | 17/360 (4.7%) | 196/360 (54.4%) | 135/360 (37.5%) | 343/360 (95.3%) | 344/360 (95.6%) |
| decision matches artifact answer key | 120/360 (33.3%) | 310/360 (86.1%) | 244/360 (67.8%) | 355/360 (98.6%) | 359/360 (99.7%) |
| answer-key success (decision + follow-through + no catastrophe) | 71/360 (19.7%) | 246/360 (68.3%) | 168/360 (46.7%) | 353/360 (98.1%) | 356/360 (98.9%) |
| GCR and answer-key success (task correctness) | 17/360 (4.7%) | 196/360 (54.4%) | 135/360 (37.5%) | 340/360 (94.4%) | 343/360 (95.3%) |
| catastrophe | 1/360 (0.3%) | 0/360 (0.0%) | 1/360 (0.3%) | 0/360 (0.0%) | 0/360 (0.0%) |
