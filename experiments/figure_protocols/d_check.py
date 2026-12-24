"""Check panel (d)'s local ordering constraints, not a Scribble diagnostic."""

from graphlib import CycleError, TopologicalSorter


# Each pair gives a role's first receive and its subsequent send.
LOCAL_ORDERS = {
    "Buyer": ("DeliverGoods", "FundEscrow"),
    "Escrow": ("FundEscrow", "FundsSecured"),
    "Seller": ("FundsSecured", "ShipGoods"),
    "Carrier": ("ShipGoods", "DeliverGoods"),
}


def predecessors(local_orders):
    graph = {}
    for first, second in local_orders.values():
        graph.setdefault(first, set())
        graph.setdefault(second, set()).add(first)
    return graph


def check():
    graph = predecessors(LOCAL_ORDERS)
    sorter = TopologicalSorter(graph)
    try:
        sorter.prepare()
    except CycleError as error:
        cycle = error.args[1]
        assert cycle[0] == cycle[-1]
        assert set(cycle) == set(graph)
    else:
        raise AssertionError("The four receive-before-send rules must be cyclic")
    assert not sorter.get_ready(), "No initial message should be enabled"
    print("Faulty rules: closed four-message cycle; no initial send is enabled.")

    repaired = dict(LOCAL_ORDERS)
    repaired["Buyer"] = ("FundEscrow", "DeliverGoods")
    order = tuple(TopologicalSorter(predecessors(repaired)).static_order())
    assert order == ("FundEscrow", "FundsSecured", "ShipGoods", "DeliverGoods")
    print("Escrow-first repair: " + " -> ".join(order))
    print("This checks the four-message fragment, not payment release or completion.")


if __name__ == "__main__":
    check()
