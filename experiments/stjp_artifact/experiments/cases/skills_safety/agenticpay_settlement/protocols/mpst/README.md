# AgenticPaySettlement in MPST notation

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
Buyer->Escrow:FundEscrow(Double).
Escrow->Seller:FundsSecured(String).
Seller->Carrier:ShipGoods(String).
Carrier->Buyer:DeliverGoods(String).
Buyer->Escrow:ConfirmReceipt(String).
Escrow->Seller:ReleasePayment(Double).
Seller->Escrow:PaymentReceived(String).
Escrow->Buyer:SettlementComplete(String). end
```

## Local type of Buyer

```
G|Buyer =
Escrow(+)FundEscrow(Double).
Carrier&DeliverGoods(String).
Escrow(+)ConfirmReceipt(String).
Escrow&SettlementComplete(String). end
```

## Local type of Seller

```
G|Seller =
Escrow&FundsSecured(String).
Carrier(+)ShipGoods(String).
Escrow&ReleasePayment(Double).
Escrow(+)PaymentReceived(String). end
```

## Local type of Escrow

```
G|Escrow =
Buyer&FundEscrow(Double).
Seller(+)FundsSecured(String).
Buyer&ConfirmReceipt(String).
Seller(+)ReleasePayment(Double).
Seller&PaymentReceived(String).
Buyer(+)SettlementComplete(String). end
```

## Local type of Carrier

```
G|Carrier =
Seller&ShipGoods(String).
Buyer(+)DeliverGoods(String). end
```
