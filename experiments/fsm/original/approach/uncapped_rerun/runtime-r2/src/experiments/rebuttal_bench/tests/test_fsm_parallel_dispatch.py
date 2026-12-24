import asyncio

from experiments.rebuttal_bench.fsm_replacement import dispatch


def test_one_model_cannot_occupy_workers_while_other_deployments_are_idle():
    async def check():
        started = set()
        all_models_started = asyncio.Event()
        release = asyncio.Event()
        slots = [{"key": [model, "case", "episode", str(number)]}
                 for model in ("slow", "other") for number in range(3)]

        async def worker(slot):
            started.add(slot["key"][0])
            if started == {"slow", "other"}:
                all_models_started.set()
            await release.wait()

        running = asyncio.create_task(dispatch(slots, worker, workers=2, workers_per_model=1))
        try:
            await asyncio.wait_for(all_models_started.wait(), 0.3)
            release.set()
            await running
        finally:
            if not running.done():
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)

    asyncio.run(check())


def test_dispatch_limits_each_model_and_global_workers():
    async def check():
        active = {}
        maximum = {}
        global_maximum = 0
        slots = [{"key": [model, "case", "episode", str(number)]}
                 for model in ("a", "b", "c") for number in range(6)]

        async def worker(slot):
            nonlocal global_maximum
            model = slot["key"][0]
            active[model] = active.get(model, 0) + 1
            maximum[model] = max(maximum.get(model, 0), active[model])
            global_maximum = max(global_maximum, sum(active.values()))
            await asyncio.sleep(0)
            active[model] -= 1

        await dispatch(slots, worker, workers=4, workers_per_model=2)
        assert maximum == {"a": 2, "b": 2, "c": 2}
        assert global_maximum <= 4
        assert sum(active.values()) == 0

    asyncio.run(check())
