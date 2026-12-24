# QuarterlyFinanceReport in MPST notation

Generated from `protocols/llm_drafts/valid/v1.scr` by `experiments/scripts/export_mpst.py`. Regenerate after any protocol change — do not edit by hand.

```
Notation
  p->q:{li(Si).Gi}   global branching: a labelled sum, one branch per label
  q(+){li(Si).Ti}    local SELECT  - send one of these labels to q   (internal choice)
  p&{li(Si).Ti}      local BRANCH  - receive one of these labels from p (external choice)
  mu t . T  /  t     recursion  /  jump back
  end                the session terminates here
```

## Global type

```
G =
Fetcher->RevenueAnalyst:RawRevenueData(Double).
Fetcher->ExpenseAnalyst:RawExpenseData(Double).
ExpenseAnalyst->RevenueAnalyst:ExpenseData(Double).
ExpenseAnalyst->Writer:ExpenseAnalysis(String).
RevenueAnalyst->TaxVerifier:{
  HighRevenueNotification(String).
    RevenueAnalyst->Writer:HighBranchNotification(String).
    RevenueAnalyst->TaxSpecialist:NotifyTaxSpecialist(String).
    TaxSpecialist->TaxVerifier:AuditReport(String).
    TaxVerifier->RevenueAnalyst:Approval(String).
    RevenueAnalyst->Writer:FinalRevenueAnalysis(String).
    Writer->Fetcher:GenerateReport(String). end,
  StandardRevenueNotification(String).
    RevenueAnalyst->Writer:StandardBranchNotification(String).
    RevenueAnalyst->TaxSpecialist:NotifyStandardRole(String).
    TaxVerifier->RevenueAnalyst:Approval(String).
    RevenueAnalyst->Writer:FinalRevenueAnalysis(String).
    Writer->Fetcher:GenerateReport(String). end
}
```

## Local type of Fetcher

```
G|Fetcher =
RevenueAnalyst(+)RawRevenueData(Double).
ExpenseAnalyst(+)RawExpenseData(Double).
Writer&GenerateReport(String). end
```

## Local type of RevenueAnalyst

```
G|RevenueAnalyst =
Fetcher&RawRevenueData(Double).
ExpenseAnalyst&ExpenseData(Double).
TaxVerifier(+){
  HighRevenueNotification(String).
    Writer(+)HighBranchNotification(String).
    TaxSpecialist(+)NotifyTaxSpecialist(String).
    TaxVerifier&Approval(String).
    Writer(+)FinalRevenueAnalysis(String). end,
  StandardRevenueNotification(String).
    Writer(+)StandardBranchNotification(String).
    TaxSpecialist(+)NotifyStandardRole(String).
    TaxVerifier&Approval(String).
    Writer(+)FinalRevenueAnalysis(String). end
}
```

## Local type of ExpenseAnalyst

```
G|ExpenseAnalyst =
Fetcher&RawExpenseData(Double).
RevenueAnalyst(+)ExpenseData(Double).
Writer(+)ExpenseAnalysis(String).
end
```

## Local type of Writer

```
G|Writer =
ExpenseAnalyst&ExpenseAnalysis(String).
RevenueAnalyst&{
  HighBranchNotification(String).
    RevenueAnalyst&FinalRevenueAnalysis(String).
    Fetcher(+)GenerateReport(String). end,
  StandardBranchNotification(String).
    RevenueAnalyst&FinalRevenueAnalysis(String).
    Fetcher(+)GenerateReport(String). end
}
```

## Local type of TaxVerifier

```
G|TaxVerifier =
RevenueAnalyst&{
  HighRevenueNotification(String).
    TaxSpecialist&AuditReport(String).
    RevenueAnalyst(+)Approval(String). end,
  StandardRevenueNotification(String).
    RevenueAnalyst(+)Approval(String). end
}
```

## Local type of TaxSpecialist

```
G|TaxSpecialist =
RevenueAnalyst&{
  NotifyTaxSpecialist(String).
    TaxVerifier(+)AuditReport(String). end,
  NotifyStandardRole(String).
    end
}
```
