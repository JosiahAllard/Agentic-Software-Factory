"""kitlib.lock.queue: holder_end (as the owner ruled it) and plan's order and
backfill, on a layout from fake hardware (no store)."""
import unittest

from .helpers import StoreCase

from kitlib.lock import api
from kitlib.lock import layout as lay
from kitlib.lock import queue as qm
from kitlib.lock import status as st

NOW = 1_800_000_000.0


def holder(rid, cores, held_at, expect_s, ticket=1):
    return {"id": rid, "ticket": ticket, "state": "held", "need": {"cpu": len(cores), "gpu": 0},
            "cores": cores, "gpus": [], "held_at": held_at, "expect_s": expect_s}


def waiter(rid, cpu, expect_s, ticket, **kw):
    e = {"id": rid, "ticket": ticket, "state": "waiting", "need": {"cpu": cpu, "gpu": 0},
         "cores": [], "gpus": [], "held_at": None, "expect_s": expect_s}
    e.update(kw)
    return e


class HolderEnd(unittest.TestCase):
    def test_before_its_expected_end_it_is_that_end(self):
        self.assertEqual(qm.holder_end(NOW - 100, 1000, NOW), NOW + 900)

    def test_overrun_half_is_now_plus_half_expected(self):
        self.assertEqual(qm.holder_end(NOW - 5000, 1000, NOW), NOW + 500)

    def test_overrun_half_is_rechecked_each_pass(self):
        later = NOW + 300
        self.assertEqual(qm.holder_end(NOW - 5000, 1000, later), later + 500)

    def test_no_held_at_counts_as_overrun(self):
        self.assertEqual(qm.holder_end(None, 1000, NOW), NOW + 500)


class Plan(unittest.TestCase):
    def setUp(self):
        # 8 threads, 2 to a core: 4 cpu slots; no gpu (one placeholder gpu slot).
        self.L = lay.derive(lay.fake_hardware(threads=8, smt=2, gpus=0))
        self.assertEqual(self.L["cpu_slots"], 4)

    def plan(self, entries):
        return qm.plan(self.L, {"ticket": 9, "entries": entries}, now=NOW)[0]

    def test_a_short_run_backfills_before_a_big_one(self):
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         waiter("r-big", 4, 100, 2), waiter("r-small", 2, 100, 3)])
        self.assertEqual(got["r-big"]["start"], NOW + 900)
        self.assertEqual(got["r-small"]["start"], NOW)
        self.assertTrue(got["r-small"]["now"])
        self.assertTrue(got["r-small"]["backfill"])
        self.assertEqual(got["r-small"]["cores"], [2, 3])

    def test_a_long_run_does_not_pass_the_one_ahead(self):
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         waiter("r-big", 4, 100, 2), waiter("r-long", 2, 2000, 3)])
        self.assertEqual(got["r-big"]["start"], NOW + 900)
        self.assertEqual(got["r-long"]["start"], NOW + 1000)
        self.assertFalse(got["r-long"]["backfill"])
        self.assertLess(got["r-big"]["position"], got["r-long"]["position"])

    def test_overrun_half_still_lets_a_short_run_through(self):
        es = [holder("r-h", [0, 1], NOW - 5000, 1000),
              waiter("r-big", 4, 100, 2), waiter("r-small", 2, 100, 3)]
        got = self.plan(es)
        self.assertEqual(got["r-big"]["start"], NOW + 500)
        self.assertEqual(got["r-small"]["start"], NOW)

    def resource_head(self, held_at, child_held_at=None):
        # H holds cores 2-3 and resource LAND (expect 1000). W, the head, needs the 2 cores free
        # now (0-1) and LAND, so LAND alone puts it off; W2 names LAND too; T, a long 2-core
        # run, is behind both. With child_held_at, H holds core 3 only and C, a run nested in
        # H that names LAND too (kitlib.lock.run.book), holds core 2 (expect 200).
        h = holder("r-h", [2, 3] if child_held_at is None else [3], held_at, 1000)
        h["resource"] = LAND
        kids = []
        if child_held_at is not None:
            kids = [dict(holder("r-c", [2], child_held_at, 200, ticket=2), parent="r-h",
                         resource=LAND)]
        return self.plan([h, *kids, land("r-w", 2, 100, 3), land("r-w2", 1, 100, 4),
                          waiter("r-t", 2, 2000, 5)])

    def test_a_head_put_off_by_an_overrun_resource_holder_leaves_free_cores_to_backfill(self):
        # H is overrun, so its end (now + 500) slides on every pass: W plans no slots at that
        # start, and T takes the cores free now instead of waiting behind a start that moves.
        got = self.resource_head(NOW - 5000)
        self.assertEqual((got["r-t"]["start"], got["r-t"]["cores"]), (NOW, [0, 1]))
        self.assertTrue(got["r-t"]["now"])
        self.assertEqual(got["r-w"]["start"], NOW + 500)        # its start and place unchanged
        self.assertLess(got["r-w"]["position"], got["r-t"]["position"])
        self.assertEqual(got["r-w2"]["start"], NOW + 600)       # resource order kept

    def test_a_head_put_off_by_an_on_time_resource_holder_keeps_its_cores(self):
        # H is on time (ends at now + 900): W keeps cores 0-1 from then, so T waits for H.
        got = self.resource_head(NOW - 100)
        self.assertEqual((got["r-w"]["start"], got["r-w"]["cores"]), (NOW + 900, [0, 1]))
        self.assertFalse(got["r-t"]["now"])
        self.assertEqual(got["r-t"]["start"], NOW + 900)

    def test_an_overrun_nested_holder_does_not_free_the_cores_of_a_head_its_on_time_parent_sets(self):
        # C is overrun (its end, now + 100, slides) but H, on time, lets LAND go last at now +
        # 900: that fixed end sets W's start, so W keeps cores 0-1 from then and T waits for H.
        got = self.resource_head(NOW - 100, child_held_at=NOW - 5000)
        self.assertEqual((got["r-w"]["start"], got["r-w"]["cores"]), (NOW + 900, [0, 1]))
        self.assertFalse(got["r-t"]["now"])
        self.assertEqual(got["r-t"]["start"], NOW + 900)

    def test_own_turn_entries_plan_first(self):
        got = self.plan([waiter("r-a", 4, 100, 2), waiter("r-held", 4, 100, 3, hold="h-x")])
        self.assertEqual(got["r-held"]["position"], 1)
        self.assertEqual(got["r-held"]["start"], NOW)
        self.assertEqual(got["r-a"]["start"], NOW + 100)

    def test_avoid_keeps_a_run_off_held_slots(self):
        got = self.plan([waiter("r-a", 2, 100, 2, avoid={"cpu": [0, 1]})])
        self.assertEqual(got["r-a"]["cores"], [2, 3])

    def test_background_slots_are_taken_last(self):
        bg = {"id": "r-bg", "ticket": 1, "state": "bg", "need": {"cpu": 1, "gpu": 0},
              "cores": [0], "gpus": [], "held_at": NOW, "expect_s": 100}
        got, soft = qm.plan(self.L, {"ticket": 2, "entries": [bg, waiter("r-a", 3, 10, 2)]},
                            now=NOW)
        self.assertEqual(soft["cpu"], {0})
        self.assertEqual(got["r-a"]["cores"], [1, 2, 3])


class MixedOrder(unittest.TestCase):
    """A waiting gpu run whose gpu slots are free goes ahead of cpu-only runs for the
    cores (queue order only); no run passes one ahead of it unless it ends before that
    one starts."""

    def setUp(self):
        self.L = lay.derive(lay.fake_hardware(threads=8, smt=2, gpus=1))
        self.assertEqual((self.L["cpu_slots"], lay.size(self.L, "gpu")), (4, 2))

    def plan(self, entries):
        return qm.plan(self.L, {"ticket": 9, "entries": entries}, now=NOW)[0]

    def gpu_waiter(self, rid, cpu, gpu, expect_s, ticket):
        return waiter(rid, cpu, expect_s, ticket, need={"cpu": cpu, "gpu": gpu})

    def test_a_gpu_run_with_its_gpu_free_goes_ahead_for_the_cores(self):
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         waiter("r-cpu", 2, 100, 2), self.gpu_waiter("r-gpu", 2, 1, 100, 3)])
        self.assertEqual(got["r-gpu"]["position"], 1)
        self.assertEqual((got["r-gpu"]["start"], got["r-gpu"]["cores"]), (NOW, [2, 3]))
        self.assertEqual(got["r-cpu"]["position"], 2)
        self.assertGreater(got["r-cpu"]["start"], NOW)

    def test_a_gpu_run_whose_gpu_is_held_keeps_its_ticket_order(self):
        gh = {"id": "r-g", "ticket": 1, "state": "held", "need": {"cpu": 0, "gpu": 2},
              "cores": [], "gpus": [0, 1], "held_at": NOW - 100, "expect_s": 1000}
        got = self.plan([gh, waiter("r-cpu", 2, 100, 2), self.gpu_waiter("r-gpu", 2, 1, 100, 3)])
        self.assertEqual(got["r-cpu"]["position"], 1)
        self.assertEqual(got["r-cpu"]["start"], NOW)
        self.assertEqual(got["r-gpu"]["position"], 2)
        self.assertEqual(got["r-gpu"]["start"], NOW + 900)

    def test_nothing_passes_the_gpu_run_ahead_unless_it_ends_before_that_run_starts(self):
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         self.gpu_waiter("r-gpu", 4, 1, 100, 2),
                         waiter("r-long", 2, 2000, 3), waiter("r-short", 2, 100, 4)])
        self.assertEqual(got["r-gpu"]["start"], NOW + 900)
        self.assertEqual(got["r-long"]["start"], NOW + 1000)
        self.assertFalse(got["r-long"]["backfill"])
        self.assertEqual(got["r-short"]["start"], NOW)
        self.assertTrue(got["r-short"]["backfill"])
        self.assertLess(got["r-short"]["start"] + 100, got["r-gpu"]["start"])


def moved(seq):
    return {"by": "owner", "name": "reserve_ui", "at": "2026-01-01T00:00:00Z", "seq": seq}


class MovedToTop(unittest.TestCase):
    """The owner's move to the top: a moved waiting run plans ahead of every other waiting run
    but own_turn ones, the latest move first; nothing behind it backfills across its start, and
    runs holding slots keep them."""

    def setUp(self):
        self.L = lay.derive(lay.fake_hardware(threads=8, smt=2, gpus=1))
        self.assertEqual((self.L["cpu_slots"], lay.size(self.L, "gpu")), (4, 2))

    def plan(self, entries):
        return qm.plan(self.L, {"ticket": 9, "entries": entries}, now=NOW)[0]

    def test_a_moved_run_plans_first_and_starts_when_the_holder_ends(self):
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         waiter("r-a", 4, 100, 2), waiter("r-b", 4, 100, 3),
                         waiter("r-m", 4, 100, 4, moved=moved(1))])
        self.assertEqual(got["r-m"]["position"], 1)
        self.assertEqual(got["r-m"]["start"], NOW + 900)
        self.assertEqual((got["r-a"]["position"], got["r-a"]["start"]), (2, NOW + 1000))
        self.assertEqual(got["r-b"]["position"], 3)

    def test_the_latest_move_goes_first(self):
        got = self.plan([waiter("r-a", 4, 100, 2, moved=moved(1)),
                         waiter("r-b", 4, 100, 3, moved=moved(2)), waiter("r-c", 4, 100, 4)])
        self.assertEqual([got[r]["position"] for r in ("r-b", "r-a", "r-c")], [1, 2, 3])

    def test_own_turn_entries_still_plan_first(self):
        got = self.plan([waiter("r-m", 4, 100, 2, moved=moved(1)),
                         waiter("r-held", 4, 100, 3, hold="h-x")])
        self.assertEqual(got["r-held"]["position"], 1)
        self.assertEqual(got["r-m"]["position"], 2)

    def test_a_moved_run_goes_ahead_of_a_gpu_run_whose_gpu_is_free(self):
        got = self.plan([waiter("r-gpu", 2, 100, 2, need={"cpu": 2, "gpu": 1}),
                         waiter("r-m", 4, 100, 3, moved=moved(1))])
        self.assertEqual(got["r-m"]["position"], 1)
        self.assertEqual(got["r-m"]["start"], NOW)

    def test_nothing_behind_it_backfills_across_its_start(self):
        # Without the move r-long (ticket 2) would start now and r-m would wait for it.
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         waiter("r-long", 2, 2000, 2), waiter("r-short", 2, 100, 3),
                         waiter("r-m", 4, 100, 4, moved=moved(1))])
        self.assertEqual(got["r-m"]["start"], NOW + 900)
        self.assertEqual(got["r-long"]["start"], NOW + 1000)
        self.assertFalse(got["r-long"]["backfill"])
        self.assertEqual(got["r-short"]["start"], NOW)
        self.assertTrue(got["r-short"]["backfill"])

    def test_it_starts_now_when_what_it_needs_is_free(self):
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         waiter("r-a", 4, 100, 2), waiter("r-m", 2, 2000, 3, moved=moved(1))])
        self.assertTrue(got["r-m"]["now"])
        self.assertFalse(got["r-m"]["backfill"])
        self.assertEqual(got["r-m"]["cores"], [2, 3])
        self.assertEqual(got["r-a"]["start"], NOW + 2000)

    def test_move_to_top_marks_the_entry_with_the_next_seq(self):
        q = {"ticket": 3, "entries": [waiter("r-a", 1, 10, 2, moved=moved(4)),
                                      waiter("r-b", 1, 10, 3)]}
        m = qm.move_to_top(q, q["entries"][1], "owner", "reserve_ui", "2026-01-01T00:00:00Z")
        self.assertEqual(m, {"by": "owner", "name": "reserve_ui", "at": "2026-01-01T00:00:00Z",
                             "seq": 5})
        self.assertIs(q["entries"][1]["moved"], m)
        self.assertEqual(q["entries"][1]["ticket"], 3)          # it keeps its ticket


LAND = "landing:q:\\repo\\.git"


def land(rid, cpu, expect_s, ticket, **kw):
    return waiter(rid, cpu, expect_s, ticket, priority="land", resource=LAND, **kw)


class LandPriority(unittest.TestCase):
    """priority "land": behind own_turn and owner-moved entries, ahead of every other waiting
    entry (gpu-free ones too), ticket order among landings; backfill as for any run ahead."""

    def setUp(self):
        self.L = lay.derive(lay.fake_hardware(threads=8, smt=2, gpus=1))
        self.assertEqual((self.L["cpu_slots"], lay.size(self.L, "gpu")), (4, 2))

    def plan(self, entries):
        return qm.plan(self.L, {"ticket": 9, "entries": entries}, now=NOW)[0]

    def test_the_full_order(self):
        # Each run needs every core, so each starts only after the one ahead of it.
        es = [waiter("r-plain", 4, 100, 2),
              waiter("r-gpu", 4, 100, 3, need={"cpu": 4, "gpu": 1}),
              waiter("r-land2", 4, 100, 7, priority="land"),
              waiter("r-land1", 4, 100, 6, priority="land"),
              waiter("r-moved", 4, 100, 5, moved=moved(1)),
              waiter("r-own", 4, 100, 8, hold="h-x")]
        got = self.plan(es)
        self.assertEqual(sorted(got, key=lambda r: got[r]["position"]),
                         ["r-own", "r-moved", "r-land1", "r-land2", "r-gpu", "r-plain"])
        self.assertEqual([got[r]["start"] for r in ("r-own", "r-moved", "r-land1", "r-land2")],
                         [NOW, NOW + 100, NOW + 200, NOW + 300])

    def test_a_landing_goes_ahead_of_an_earlier_ordinary_run(self):
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         waiter("r-a", 4, 100, 2), waiter("r-l", 4, 100, 3, priority="land")])
        self.assertEqual((got["r-l"]["position"], got["r-l"]["start"]), (1, NOW + 900))
        self.assertEqual((got["r-a"]["position"], got["r-a"]["start"]), (2, NOW + 1000))

    def test_an_entry_without_the_fields_is_ordinary(self):
        # An older queue.json entry: no "priority", no "resource" key at all.
        old = waiter("r-old", 4, 100, 2)
        self.assertNotIn("priority", old)
        self.assertIsNone(qm.entry_priority(old))
        self.assertIsNone(qm.entry_resource(old))
        got = self.plan([old, waiter("r-l", 4, 100, 3, priority="land")])
        self.assertEqual(got["r-l"]["position"], 1)
        self.assertEqual(got["r-old"]["start"], NOW + 100)

    def test_an_unknown_priority_on_disk_plans_as_ordinary(self):
        got = self.plan([waiter("r-a", 4, 100, 2), waiter("r-x", 4, 100, 3, priority="urgent")])
        self.assertEqual(got["r-a"]["position"], 1)

    def test_a_short_run_backfills_ahead_of_a_landing_only_if_it_ends_first(self):
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         land("r-l", 4, 100, 2),
                         waiter("r-long", 2, 2000, 3), waiter("r-short", 2, 900, 4)])
        self.assertEqual(got["r-l"]["start"], NOW + 900)
        self.assertEqual((got["r-short"]["start"], got["r-short"]["backfill"]), (NOW, True))
        self.assertLessEqual(got["r-short"]["start"] + 900, got["r-l"]["start"])
        self.assertEqual((got["r-long"]["start"], got["r-long"]["backfill"]), (NOW + 1000, False))

    def test_one_second_too_long_does_not_backfill(self):
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         land("r-l", 4, 100, 2), waiter("r-over", 2, 901, 3)])
        self.assertEqual(got["r-l"]["start"], NOW + 900)
        self.assertEqual(got["r-over"]["start"], NOW + 1000)


class ResourceExclusion(unittest.TestCase):
    """An entry naming a resource never starts while another live entry holds it, and two
    entries naming it are never planned to overlap, however many slots are free."""

    def setUp(self):
        self.L = lay.derive(lay.fake_hardware(threads=8, smt=2, gpus=0))

    def plan(self, entries):
        return qm.plan(self.L, {"ticket": 9, "entries": entries}, now=NOW)[0]

    def test_a_held_entry_with_the_resource_keeps_a_waiting_one_out(self):
        h = holder("r-h", [0], NOW - 100, 1000)
        h["resource"] = LAND
        got = self.plan([h, land("r-l", 1, 100, 2)])
        self.assertFalse(got["r-l"]["now"])
        self.assertEqual(got["r-l"]["start"], NOW + 900)
        del h["resource"]                                   # slots alone let it start now
        self.assertTrue(self.plan([h, land("r-l", 1, 100, 2)])["r-l"]["now"])

    def test_another_resource_or_none_does_not(self):
        h = holder("r-h", [0], NOW - 100, 1000)
        h["resource"] = "landing:q:\\other\\.git"
        got = self.plan([h, land("r-l", 1, 100, 2), waiter("r-a", 1, 100, 3, resource=None)])
        self.assertTrue(got["r-l"]["now"])
        self.assertTrue(got["r-a"]["now"])

    def test_two_waiting_entries_with_it_never_overlap(self):
        got = self.plan([land("r-1", 1, 300, 2), land("r-2", 1, 100, 3), waiter("r-3", 1, 50, 4,
                                                                                 resource=LAND)])
        self.assertEqual(got["r-1"]["start"], NOW)
        self.assertEqual(got["r-2"]["start"], NOW + 300)
        self.assertEqual(got["r-3"]["start"], NOW + 400)
        spans = sorted((got[r]["start"], got[r]["start"] + e) for r, e in
                       (("r-1", 300), ("r-2", 100), ("r-3", 50)))
        for (a0, a1), (b0, _b1) in zip(spans, spans[1:]):
            self.assertLessEqual(a1, b0)

    def test_a_landing_waiting_only_for_its_resource_does_not_hold_back_unrelated_runs(self):
        # Sixteen cpu slots (fake hardware). X1 lands repo X on a quarter of them, 30 min left;
        # X2, repo X's next landing, waits for X1 alone (its cores are free now). A landing of
        # repo Y and a 60-min ordinary run start now on idle cores; X3, repo X's third, still
        # waits for X2.
        L = lay.derive(lay.fake_hardware(threads=32, smt=2, gpus=0))
        self.assertEqual(L["cpu_slots"], 16)
        other = "landing:q:\\other\\.git"

        def plan(extra):
            x1 = holder("r-x1", [0, 1, 2, 3], NOW - 600, 2400)
            x1.update(resource=LAND, priority="land")
            es = [x1, land("r-x2", 4, 1200, 2)] + extra
            return qm.plan(L, {"ticket": 9, "entries": es}, now=NOW)[0]
        alone = plan([])["r-x2"]["start"]
        self.assertEqual(alone, NOW + 1800)
        got = plan([waiter("r-y", 4, 2700, 3, priority="land", resource=other),
                    waiter("r-run", 4, 3600, 4), land("r-x3", 4, 600, 5)])
        self.assertEqual(got["r-x2"]["start"], alone)               # no later than it would have
        self.assertTrue(got["r-y"]["now"], got["r-y"])
        self.assertTrue(got["r-run"]["now"], got["r-run"])
        self.assertFalse(got["r-y"]["backfill"] or got["r-run"]["backfill"])
        self.assertEqual(got["r-x3"]["start"], NOW + 1800 + 1200)   # after X2, never beside it
        x2 = set(got["r-x2"]["cores"])
        self.assertFalse(x2 & (set(got["r-y"]["cores"]) | set(got["r-run"]["cores"])))

    def test_a_resource_delayed_landing_still_gets_its_cores_from_a_run_behind_it(self):
        # Every core but X1's is wanted by the run behind X2 for longer than X1 has left: the
        # run may not take X2's cores, so it waits for X2 to end, and X2 starts as X1 ends.
        L = lay.derive(lay.fake_hardware(threads=32, smt=2, gpus=0))
        x1 = holder("r-x1", [0, 1, 2, 3], NOW - 600, 2400)
        x1["resource"] = LAND
        got = qm.plan(L, {"ticket": 9, "entries": [x1, land("r-x2", 4, 1200, 2),
                                                   waiter("r-big", 16, 3600, 3)]}, now=NOW)[0]
        self.assertEqual(got["r-x2"]["start"], NOW + 1800)
        self.assertEqual(got["r-big"]["start"], NOW + 3000)

    def test_a_parked_landing_waiting_for_its_resource_stays_a_barrier(self):
        # A parked entry is never passed by a run behind it, whatever put its start off.
        L = lay.derive(lay.fake_hardware(threads=32, smt=2, gpus=0))
        x1 = holder("r-x1", [0, 1, 2, 3], NOW - 600, 2400)
        x1["resource"] = LAND
        x2 = land("r-x2", 4, 1200, 2, parked=True, clear_at=NOW, avoid_after={})
        got = qm.plan(L, {"ticket": 9, "entries": [x1, x2, waiter("r-run", 4, 3600, 3)]},
                      now=NOW)[0]
        self.assertEqual(got["r-x2"]["start"], NOW + 1800)
        self.assertEqual(got["r-run"]["start"], NOW + 1800)

    def test_a_landing_whose_cores_are_busy_too_still_holds_back_a_long_run(self):
        # X2 needs one core more than X1 leaves free: it waits for X1's cores as well as its
        # resource, so it stays a barrier. The 3-core run behind it would fit beside
        # it, yet it may not start ahead of it and still run when X2 starts.
        L = lay.derive(lay.fake_hardware(threads=32, smt=2, gpus=0))
        x1 = holder("r-x1", [0, 1, 2, 3], NOW - 600, 2400)
        x1["resource"] = LAND
        got = qm.plan(L, {"ticket": 9, "entries": [x1, land("r-x2", 13, 1200, 2),
                                                   waiter("r-run", 3, 3600, 3)]}, now=NOW)[0]
        self.assertEqual(got["r-x2"]["start"], NOW + 1800)
        self.assertEqual(got["r-run"]["start"], NOW + 1800)

    def test_two_landings_of_a_repo_and_a_backfill_candidate(self):
        # A holder leaves two of the four slots busy for 900 s. Landing 1 needs all four, so it
        # waits for the slots (a barrier); landing 2 names the same resource and follows it.
        # Only a run that ends by landing 1's start may go ahead; none passes landing 2 by it.
        def plan(candidate):
            es = [holder("r-h", [0, 1], NOW - 100, 1000), land("r-l1", 4, 100, 2),
                  land("r-l2", 4, 100, 3), candidate]
            return self.plan(es)
        got = plan(waiter("r-fits", 2, 900, 4))
        self.assertEqual((got["r-fits"]["start"], got["r-fits"]["backfill"]), (NOW, True))
        self.assertEqual(got["r-l1"]["start"], NOW + 900)
        self.assertEqual(got["r-l2"]["start"], NOW + 1000)      # never beside landing 1
        got = plan(waiter("r-over", 2, 901, 4))
        self.assertFalse(got["r-over"]["backfill"])
        self.assertGreaterEqual(got["r-over"]["start"], got["r-l1"]["start"])
        self.assertEqual(got["r-l1"]["start"], NOW + 900)       # the candidate cost it nothing
        self.assertEqual(got["r-l2"]["start"], NOW + 1000)
        self.assertLess(got["r-l1"]["position"], got["r-l2"]["position"])

    def test_a_background_run_naming_it_holds_it_but_its_slots_still_yield(self):
        bg = {"id": "r-bg", "ticket": 1, "state": "bg", "need": {"cpu": 1, "gpu": 0},
              "cores": [0], "gpus": [], "held_at": NOW, "expect_s": 600, "resource": LAND}
        got, soft = qm.plan(self.L, {"ticket": 3, "entries": [bg, land("r-l", 1, 100, 2),
                                                             waiter("r-a", 4, 10, 3)]}, now=NOW)
        self.assertEqual(soft["cpu"], {0})
        self.assertEqual(got["r-l"]["start"], NOW + 600)
        self.assertTrue(got["r-a"]["now"])                  # background slots yield as before

    def test_its_parent_holding_it_does_not_keep_it_out(self):
        p = holder("r-p", [0], NOW - 100, 1000)
        p["resource"] = LAND
        got = self.plan([p, land("r-child", 1, 100, 2, parent="r-p"),
                         land("r-other", 1, 100, 3)])
        self.assertTrue(got["r-child"]["now"])
        self.assertFalse(got["r-other"]["now"])

    def test_an_own_turn_entry_waits_for_it_too(self):
        h = holder("r-h", [0], NOW - 100, 1000)
        h["resource"] = LAND
        got = self.plan([h, land("r-l", 1, 100, 2, hold="h-x")])
        self.assertEqual(got["r-l"]["start"], NOW + 900)

    def test_the_resource_holder_is_named_in_why_it_waits(self):
        h = holder("r-h", [0], NOW - 100, 1000)
        h.update(resource=LAND, repo="kit", slug="other")
        e = land("r-l", 1, 100, 2)
        q = {"ticket": 3, "entries": [h, e]}
        why = qm.busy_text(self.L, q, e, qm.plan(self.L, q, now=NOW)[0])
        self.assertIn("resource %s is held by" % LAND, why)
        self.assertIn("r-h", why)

    def test_join_carries_both_and_leaves_them_none_for_an_ordinary_run(self):
        q = {"ticket": 0, "entries": []}
        rec = {"id": "r-x", "repo": "kit", "slug": "s", "kind": "engine-test", "pid": 1,
               "ctime": 1, "expect_s": 60, "resource": LAND, "priority": "land"}
        e = qm.join(q, rec, {"cpu": 1, "gpu": 0})
        self.assertEqual((e["resource"], e["priority"]), (LAND, "land"))
        rec2 = {k: v for k, v in rec.items() if k not in ("resource", "priority")}
        rec2["id"] = "r-y"
        e2 = qm.join(q, rec2, {"cpu": 1, "gpu": 0})
        self.assertEqual((e2["resource"], e2["priority"]), (None, None))


class Successor(unittest.TestCase):
    """book(succeeds=): a run that takes over a run its process holds (a landing's second
    booking, docs/lock-api.md) is planned first, on its predecessor's slots and resource, only
    while that predecessor is held (or bg) by the same pid; else it plans as any other."""

    def setUp(self):
        self.L = lay.derive(lay.fake_hardware(threads=8, smt=2, gpus=0))   # 4 cpu slots

    def entries(self, pred=None, **succ):
        p = holder("r-p", [0], NOW - 100, 1000)
        p.update(resource=LAND, priority="land", pid=7)
        p.update(pred or {})
        return [p, land("r-w", 1, 100, 2, pid=8),
                land("r-s", 4, 100, 3, **dict(dict(succeeds="r-p", pid=7), **succ))]

    def plan(self, es):
        return qm.plan(self.L, {"ticket": 9, "entries": es}, now=NOW)[0]

    def test_it_plans_first_on_its_predecessors_slots_and_resource(self):
        es = self.entries()
        q = {"ticket": 9, "entries": es}
        self.assertIs(qm.predecessor(q, es[2]), es[0])
        self.assertTrue(qm.own_turn(q, es[2]))
        got = self.plan(es)
        self.assertTrue(got["r-s"]["now"], got["r-s"])
        self.assertEqual(got["r-s"]["cores"], [0, 1, 2, 3])
        self.assertFalse(got["r-w"]["now"])          # the resource stays with the landing
        self.assertLess(got["r-s"]["position"], got["r-w"]["position"])
        self.assertEqual(qm.resource_holders(q, es[2]), [])
        self.assertEqual([x["id"] for x in qm.resource_holders(q, es[1])], ["r-p"])

    def test_no_live_predecessor_of_its_pid_plans_it_as_any_other(self):
        for case in ({"succ": {"succeeds": "r-gone"}}, {"pred": {"state": "waiting"}},
                     {"pred": {"pid": 9}}, {"succ": {"succeeds": "r-s"}}):
            with self.subTest(case=case):
                es = self.entries(case.get("pred"), **case.get("succ", {}))
                q = {"ticket": 9, "entries": es}
                self.assertIsNone(qm.predecessor(q, es[2]))
                self.assertFalse(qm.own_turn(q, es[2]))
                self.assertFalse(self.plan(es)["r-s"]["now"])

    def test_join_carries_it(self):
        q = {"ticket": 0, "entries": []}
        rec = {"id": "r-x", "repo": "kit", "slug": "s", "kind": "engine-test", "pid": 1,
               "ctime": 1, "expect_s": 60, "resource": LAND, "succeeds": "r-p"}
        self.assertEqual(qm.join(q, rec, {"cpu": 1, "gpu": 0})["succeeds"], "r-p")
        del rec["succeeds"]
        rec["id"] = "r-y"
        self.assertIsNone(qm.join(q, rec, {"cpu": 1, "gpu": 0})["succeeds"])


class WaitCause(unittest.TestCase):
    """plan's why and by: what kept each waiting entry from starting now, read at its first
    planned time; None for an entry planned now. wait_cause: one look's cause in acquire."""

    def setUp(self):
        self.L = lay.derive(lay.fake_hardware(threads=8, smt=2, gpus=0))     # 4 cpu slots

    def plan(self, entries):
        return qm.plan(self.L, {"ticket": 9, "entries": entries}, now=NOW)[0]

    def why(self, info):
        return info.get("why"), info.get("by")

    def test_too_few_free_is_slots_and_names_the_pool(self):
        got = self.plan([holder("r-h", [0, 1, 2], NOW - 100, 1000),
                         waiter("r-a", 2, 100, 2), waiter("r-b", 1, 100, 3)])
        self.assertEqual(self.why(got["r-a"]), ("slots", "cpu"))
        self.assertTrue(got["r-b"]["now"])
        self.assertEqual(self.why(got["r-b"]), (None, None))

    def test_barred_behind_the_head_is_backfill_and_names_the_head(self):
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         waiter("r-big", 4, 100, 2), waiter("r-long", 2, 2000, 3)])
        self.assertEqual(self.why(got["r-big"]), ("slots", "cpu"))
        self.assertEqual(self.why(got["r-long"]), ("backfill", "r-big"))

    def test_barred_from_a_within_set_is_backfill_and_names_that_run(self):
        # r-w waits on its within slots 0-2 (planned on 0-1); r-x would fit on 2-3 now but may
        # not take slot 2, which r-w may still get.
        got = self.plan([holder("r-h", [0, 1], NOW - 100, 1000),
                         waiter("r-w", 2, 100, 2, within={"cpu": [0, 1, 2]}),
                         waiter("r-x", 2, 2000, 3)])
        self.assertEqual(self.why(got["r-w"]), ("slots", "cpu"))
        self.assertEqual(self.why(got["r-x"]), ("backfill", "r-w"))

    def test_slots_free_and_the_resource_held_is_resource_and_names_it(self):
        h = holder("r-h", [0], NOW - 100, 1000)
        h["resource"] = LAND
        got = self.plan([h, land("r-l", 1, 100, 2)])
        self.assertEqual(self.why(got["r-l"]), ("resource", LAND))

    def test_a_parked_entry_is_hold_and_names_the_holds(self):
        got = self.plan([waiter("r-p", 1, 100, 2, parked=True, clear_at=NOW + 600,
                                avoid_after={}, blocked_by=["h-1", "h-2"])])
        self.assertEqual(self.why(got["r-p"]), ("hold", "h-1,h-2"))

    def test_a_hand_edited_blocked_by_never_breaks_the_plan(self):
        # queue.json is a file a person may edit: a non-string id is written as text, and a
        # blocked_by that is no list names no hold.
        got = self.plan([waiter("r-p", 1, 100, 2, parked=True, clear_at=NOW + 600,
                                avoid_after={}, blocked_by=["h-1", 7, None]),
                         waiter("r-q", 1, 100, 3, parked=True, clear_at=NOW + 600,
                                avoid_after={}, blocked_by="h-9")])
        self.assertEqual(self.why(got["r-p"]), ("hold", "h-1,7,None"))
        self.assertEqual(self.why(got["r-q"]), ("hold", None))

    def test_wait_cause_tests_hold_then_plan_then_bg(self):
        now = {"now": True, "why": None, "by": None}
        later = {"now": False, "why": "backfill", "by": "r-big"}
        bg = {"cpu": [{"id": "r-bg"}], "gpu": []}
        self.assertEqual(qm.wait_cause(later, ["h-1"], {}), ("hold", "h-1"))
        self.assertEqual(qm.wait_cause(later, [], {}), ("backfill", "r-big"))
        self.assertEqual(qm.wait_cause({"now": False}, [], {}), ("slots", None))
        self.assertEqual(qm.wait_cause(now, [], bg), ("bg", "r-bg"))
        self.assertEqual(qm.wait_cause(now, [], {"cpu": [], "gpu": []}), (None, None))

    def test_a_run_in_the_way_with_an_empty_id_is_still_bg(self):
        # queue.load takes any string id: a run in the way keeps the waiter out whatever it is.
        now = {"now": True, "why": None, "by": None}
        self.assertEqual(qm.wait_cause(now, [], {"cpu": [{"id": ""}], "gpu": []}), ("bg", ""))


class Tally(unittest.TestCase):
    """WaitTally: each note's time goes to the note before it; fields() is the record's
    wait_by and wait_on."""

    def tally(self, notes):
        clock = iter([at for at, _c, _b in notes])
        t = qm.WaitTally(clock=lambda: next(clock))
        for _at, c, b in notes:
            t.note(c, b)
        return t.fields()

    def test_seconds_go_to_the_cause_before_and_the_longest_blocker_is_named(self):
        got = self.tally([(0, "slots", "cpu"), (10, "backfill", "r-x"), (15, "slots", "cpu"),
                          (20, "backfill", "r-y"), (50, None, None)])
        self.assertEqual(got["wait_by"], {"slots": 15.0, "backfill": 35.0})
        self.assertEqual(got["wait_on"], {"slots": ["cpu", 15.0], "backfill": ["r-y", 30.0]})

    def test_a_run_that_takes_its_slots_at_its_first_look_waited_on_nothing(self):
        self.assertEqual(self.tally([(5, None, None)]), {"wait_by": {}, "wait_on": {}})

    def test_a_cause_with_no_blocker_has_no_wait_on(self):
        got = self.tally([(0, "mem", None), (2.5, None, None)])
        self.assertEqual(got, {"wait_by": {"mem": 2.5}, "wait_on": {}})


class BackfillLabel(StoreCase):
    """What status (and the wait line, which shares queue.BACKFILL_TEXT) says of a backfill:
    planned before a run ahead of it, never that it starts now."""

    def test_status_says_a_backfill_is_planned_before_a_run_ahead_of_it(self):
        snap = api.snapshot(self.store)
        row = {"id": "r-t", "position": 2, "repo": "kit", "slug": "t", "kind": "test",
               "needs": {"cpu": 2, "gpu": 0}, "since": None, "est_start": None,
               "backfill": True, "moved": None, "resource": None, "priority": None,
               "within_slots": None, "why": ""}
        snap["queue"]["entries"] = [row, dict(row, id="r-u", position=3, backfill=False)]
        lines = [x for x in st.render(snap) if x.startswith("waiting: ")]
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(lines[0].endswith(
            "queue position 2, expected to start once what keeps it waiting ends "
            "(planned to start before a run ahead of it in the queue)"), lines[0])
        self.assertTrue(lines[1].endswith(
            "queue position 3, expected to start once what keeps it waiting ends"), lines[1])
        self.assertFalse(any("ahead of its turn" in x for x in lines))
        self.assertEqual(qm.BACKFILL_TEXT,
                         " (planned to start before a run ahead of it in the queue)")


if __name__ == "__main__":
    unittest.main()
