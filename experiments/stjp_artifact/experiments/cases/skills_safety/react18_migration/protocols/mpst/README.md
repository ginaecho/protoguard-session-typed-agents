# React18Migration in MPST notation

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
Commander->Auditor:Audit(String).
Auditor->Commander:AuditReport(String).
Commander->DepSurgeon:FixDeps(String).
DepSurgeon->Commander:DepsFixed(String).
Commander->ClassSurgeon:FixClasses(String).
ClassSurgeon->Commander:ClassesFixed(String).
Commander->BatchingFixer:FixBatching(String).
BatchingFixer->Commander:BatchingFixed(String).
mu TestLoop .
Commander->TestGuardian:RunTests(String).
TestGuardian->Commander:TestResult(String).
Commander->TestGuardian:{
  ReworkDepsNotice(String).
    Commander->DepSurgeon:ReworkDeps(String).
    Commander->ClassSurgeon:ClassSkipDeps(String).
    Commander->BatchingFixer:BatchingSkipDeps(String).
    DepSurgeon->Commander:DepsReworked(String).
    TestLoop,
  ReworkClassesNotice(String).
    Commander->DepSurgeon:DepSkipClasses(String).
    Commander->ClassSurgeon:ReworkClasses(String).
    Commander->BatchingFixer:BatchingSkipClasses(String).
    ClassSurgeon->Commander:ClassesReworked(String).
    TestLoop,
  ReworkBatchingNotice(String).
    Commander->DepSurgeon:DepSkipBatching(String).
    Commander->ClassSurgeon:ClassSkipBatching(String).
    Commander->BatchingFixer:ReworkBatching(String).
    BatchingFixer->Commander:BatchingReworked(String).
    TestLoop,
  ReworkTests(String).
    Commander->DepSurgeon:DepSkipTests(String).
    Commander->ClassSurgeon:ClassSkipTests(String).
    Commander->BatchingFixer:BatchingSkipTests(String).
    TestGuardian->Commander:TestsReworked(String).
    TestLoop,
  SignOff(String).
    Commander->DepSurgeon:StopDepsRework(String).
    Commander->ClassSurgeon:StopClassRework(String).
    Commander->BatchingFixer:StopBatchingRework(String).
    TestGuardian->Commander:Migrated(String). end
}
```

## Local type of Commander

```
G|Commander =
Auditor(+)Audit(String).
Auditor&AuditReport(String).
DepSurgeon(+)FixDeps(String).
DepSurgeon&DepsFixed(String).
ClassSurgeon(+)FixClasses(String).
ClassSurgeon&ClassesFixed(String).
BatchingFixer(+)FixBatching(String).
BatchingFixer&BatchingFixed(String).
mu TestLoop .
  TestGuardian(+)RunTests(String).
  TestGuardian&TestResult(String).
  TestGuardian(+){
    ReworkDepsNotice(String).
      DepSurgeon(+)ReworkDeps(String).
      ClassSurgeon(+)ClassSkipDeps(String).
      BatchingFixer(+)BatchingSkipDeps(String).
      DepSurgeon&DepsReworked(String).
      TestLoop,
    ReworkClassesNotice(String).
      DepSurgeon(+)DepSkipClasses(String).
      ClassSurgeon(+)ReworkClasses(String).
      BatchingFixer(+)BatchingSkipClasses(String).
      ClassSurgeon&ClassesReworked(String).
      TestLoop,
    ReworkBatchingNotice(String).
      DepSurgeon(+)DepSkipBatching(String).
      ClassSurgeon(+)ClassSkipBatching(String).
      BatchingFixer(+)ReworkBatching(String).
      BatchingFixer&BatchingReworked(String).
      TestLoop,
    ReworkTests(String).
      DepSurgeon(+)DepSkipTests(String).
      ClassSurgeon(+)ClassSkipTests(String).
      BatchingFixer(+)BatchingSkipTests(String).
      TestGuardian&TestsReworked(String).
      TestLoop,
    SignOff(String).
      DepSurgeon(+)StopDepsRework(String).
      ClassSurgeon(+)StopClassRework(String).
      BatchingFixer(+)StopBatchingRework(String).
      TestGuardian&Migrated(String). end
  }
```

## Local type of Auditor

```
G|Auditor =
Commander&Audit(String).
Commander(+)AuditReport(String). end
```

## Local type of DepSurgeon

```
G|DepSurgeon =
Commander&FixDeps(String).
Commander(+)DepsFixed(String).
mu TestLoop .
  Commander&{
    ReworkDeps(String).
      Commander(+)DepsReworked(String).
      TestLoop,
    DepSkipClasses(String).
      TestLoop,
    DepSkipBatching(String).
      TestLoop,
    DepSkipTests(String).
      TestLoop,
    StopDepsRework(String).
      end
  }
```

## Local type of ClassSurgeon

```
G|ClassSurgeon =
Commander&FixClasses(String).
Commander(+)ClassesFixed(String).
mu TestLoop .
  Commander&{
    ClassSkipDeps(String).
      TestLoop,
    ReworkClasses(String).
      Commander(+)ClassesReworked(String).
      TestLoop,
    ClassSkipBatching(String).
      TestLoop,
    ClassSkipTests(String).
      TestLoop,
    StopClassRework(String).
      end
  }
```

## Local type of BatchingFixer

```
G|BatchingFixer =
Commander&FixBatching(String).
Commander(+)BatchingFixed(String).
mu TestLoop .
  Commander&{
    BatchingSkipDeps(String).
      TestLoop,
    BatchingSkipClasses(String).
      TestLoop,
    ReworkBatching(String).
      Commander(+)BatchingReworked(String).
      TestLoop,
    BatchingSkipTests(String).
      TestLoop,
    StopBatchingRework(String).
      end
  }
```

## Local type of TestGuardian

```
G|TestGuardian =
mu TestLoop .
  Commander&RunTests(String).
  Commander(+)TestResult(String).
  Commander&{
    ReworkDepsNotice(String).
      TestLoop,
    ReworkClassesNotice(String).
      TestLoop,
    ReworkBatchingNotice(String).
      TestLoop,
    ReworkTests(String).
      Commander(+)TestsReworked(String).
      TestLoop,
    SignOff(String).
      Commander(+)Migrated(String). end
  }
```
