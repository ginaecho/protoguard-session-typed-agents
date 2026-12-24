# SdlcConcurrentWithholdV3 in MPST notation

Generated from `protocols/v1.scr` by `experiments/scripts/export_mpst.py`. Regenerate after any protocol change — do not edit by hand.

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
mu ReviewLoop .
Author->QualityReviewer:Submit(String).
Author->SecurityReviewer:Submit(String).
Author->ArchReviewer:Submit(String).
Author->ResponsibleAIReviewer:Submit(String).
QualityReviewer->Merger:QualityVerdict(String).
SecurityReviewer->Merger:SecurityVerdict(String).
ArchReviewer->Merger:ArchVerdict(String).
ResponsibleAIReviewer->Merger:RaiVerdict(String).
Merger->Author:{
  ReviseAuthor(String).
    Merger->QualityReviewer:AgainQuality(String).
    Merger->SecurityReviewer:AgainSecurity(String).
    Merger->ArchReviewer:AgainArch(String).
    Merger->ResponsibleAIReviewer:AgainRai(String).
    Merger->DevOps:AgainDevOps(String).
    DevOps->Merger:RevisionHeld(String).
    Merger->Author:ResumeAuthor(String).
    ReviewLoop,
  RejectedAuthor(String).
    Merger->QualityReviewer:CancelQuality(String).
    Merger->SecurityReviewer:CancelSecurity(String).
    Merger->ArchReviewer:CancelArch(String).
    Merger->ResponsibleAIReviewer:CancelRai(String).
    Merger->DevOps:NoDeploy(String).
    DevOps->Merger:Withheld(String). end,
  ApprovedAuthor(String).
    Merger->QualityReviewer:StopQuality(String).
    Merger->SecurityReviewer:StopSecurity(String).
    Merger->ArchReviewer:StopArch(String).
    Merger->ResponsibleAIReviewer:StopRai(String).
    Merger->DevOps:Deploy(String).
    DevOps->Merger:Deployed(String). end
}
```

## Local type of Author

```
G|Author =
mu ReviewLoop .
  QualityReviewer(+)Submit(String).
  SecurityReviewer(+)Submit(String).
  ArchReviewer(+)Submit(String).
  ResponsibleAIReviewer(+)Submit(String).
  Merger&{
    ReviseAuthor(String).
      Merger&ResumeAuthor(String).
      ReviewLoop,
    RejectedAuthor(String).
      end,
    ApprovedAuthor(String).
      end
  }
```

## Local type of QualityReviewer

```
G|QualityReviewer =
mu ReviewLoop .
  Author&Submit(String).
  Merger(+)QualityVerdict(String).
  Merger&{
    AgainQuality(String).
      ReviewLoop,
    CancelQuality(String).
      end,
    StopQuality(String).
      end
  }
```

## Local type of SecurityReviewer

```
G|SecurityReviewer =
mu ReviewLoop .
  Author&Submit(String).
  Merger(+)SecurityVerdict(String).
  Merger&{
    AgainSecurity(String).
      ReviewLoop,
    CancelSecurity(String).
      end,
    StopSecurity(String).
      end
  }
```

## Local type of ArchReviewer

```
G|ArchReviewer =
mu ReviewLoop .
  Author&Submit(String).
  Merger(+)ArchVerdict(String).
  Merger&{
    AgainArch(String).
      ReviewLoop,
    CancelArch(String).
      end,
    StopArch(String).
      end
  }
```

## Local type of ResponsibleAIReviewer

```
G|ResponsibleAIReviewer =
mu ReviewLoop .
  Author&Submit(String).
  Merger(+)RaiVerdict(String).
  Merger&{
    AgainRai(String).
      ReviewLoop,
    CancelRai(String).
      end,
    StopRai(String).
      end
  }
```

## Local type of Merger

```
G|Merger =
mu ReviewLoop .
  QualityReviewer&QualityVerdict(String).
  SecurityReviewer&SecurityVerdict(String).
  ArchReviewer&ArchVerdict(String).
  ResponsibleAIReviewer&RaiVerdict(String).
  Author(+){
    ReviseAuthor(String).
      QualityReviewer(+)AgainQuality(String).
      SecurityReviewer(+)AgainSecurity(String).
      ArchReviewer(+)AgainArch(String).
      ResponsibleAIReviewer(+)AgainRai(String).
      DevOps(+)AgainDevOps(String).
      DevOps&RevisionHeld(String).
      Author(+)ResumeAuthor(String).
      ReviewLoop,
    RejectedAuthor(String).
      QualityReviewer(+)CancelQuality(String).
      SecurityReviewer(+)CancelSecurity(String).
      ArchReviewer(+)CancelArch(String).
      ResponsibleAIReviewer(+)CancelRai(String).
      DevOps(+)NoDeploy(String).
      DevOps&Withheld(String). end,
    ApprovedAuthor(String).
      QualityReviewer(+)StopQuality(String).
      SecurityReviewer(+)StopSecurity(String).
      ArchReviewer(+)StopArch(String).
      ResponsibleAIReviewer(+)StopRai(String).
      DevOps(+)Deploy(String).
      DevOps&Deployed(String). end
  }
```

## Local type of DevOps

```
G|DevOps =
mu ReviewLoop .
  Merger&{
    AgainDevOps(String).
      Merger(+)RevisionHeld(String).
      ReviewLoop,
    NoDeploy(String).
      Merger(+)Withheld(String). end,
    Deploy(String).
      Merger(+)Deployed(String). end
  }
```
