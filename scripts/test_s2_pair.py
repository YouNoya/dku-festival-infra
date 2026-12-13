"""Offline checks using the same environment as the S2 worker."""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import notice_s2_growth_trial as s2
import measure_notice_load as load


class FestivalTest(unittest.TestCase):
    def test_visitors(self):
        with patch.object(load, "get", side_effect=lambda *args: {}):
            for rate in (2, 20, 40):
                ids = [load.scheduled_lookup(1,rate,i,5)["visitor"] for i in range(rate*15)]
                self.assertEqual(ids, list(range(1, rate*5+1))*3)

    def test_policy_needs_measured_pressure_and_evidence(self):
        row = dict(target=20, actual=19, sent=285, ok=285, matched=285, stop=None, vm_p95=12, db_sessions=228)
        self.assertTrue(s2.pool_policy(row))
        for changes in [dict(actual=18.99), dict(sent=284), dict(db_sessions=227),
                        dict(ok=282, matched=282), dict(matched=284), dict(vm_p95=None),
                        dict(stop="health_after"), dict(db_sessions=None), dict(target=10)]:
            with self.subTest(changes=changes):
                self.assertFalse(s2.pool_policy({**row, **changes}))

    def test_stale_tunnel_replaced_before_load(self):
        from contextlib import ExitStack, nullcontext
        items = [{"id":7}]
        rid = "a"*16
        headers = {"X-Notice-S2":rid, "X-Notice-Pool":"0"}
        calls = []
        def control(op, **fields):
            calls.append(op)
            if fields.get("host") == "stale":
                raise RuntimeError("unverified")
        with patch.object(s2,"trial_tunnel",side_effect=[nullcontext("stale"),nullcontext("fresh")]), patch.object(
                s2,"public_read",side_effect=[(200,headers,{"items":items}), (200,headers,items[0])]), patch.object(
                s2,"sleep"), ExitStack() as stack:
            s2.VisitorRoute(Path("."),rid,"test",control,stack).activate(0,items)
            self.assertEqual(calls, ["growth-on"]*4+["growth-off","growth-on"])
        self.assertEqual(calls[-1],"growth-off")

    def test_pool_transition_reconnects_and_never_counts_fallback(self):
        from contextlib import ExitStack, nullcontext
        rid = "c"*16
        items = [{"id":7}]
        def pair(size):
            headers = {"X-Notice-S2":rid, "X-Notice-Pool":str(size)}
            return [(200,headers,{"items":items}), (200,headers,items[0])]
        fallback = (200,{"X-Notice-S2":rid, "X-Notice-S2-Route":"fallback"},{"items":items})
        calls = []
        def control(op, **fields):
            calls.append((op, fields.get("host")))
        with patch.object(s2,"trial_tunnel",side_effect=[nullcontext("first"),nullcontext("new")]), patch.object(
                s2,"public_read",side_effect=pair(0)+[OSError(),fallback]+pair(4)), patch.object(
                s2,"sleep"), ExitStack() as stack:
            route = s2.VisitorRoute(Path("."),rid,"test",control,stack)
            route.activate(0,items)
            route.activate(4,items)
            self.assertEqual(calls,[("growth-on","first"),("growth-reconnect","new"),("growth-switched",None)])
        self.assertEqual(calls[-1],("growth-off",None))

    def test_pair_reuses_database(self):
        for sessions, expected in [(315, "complete"), (10, "partial")]:
            with self.subTest(sessions=sessions):
                self.run_pair(sessions, expected)

    def run_pair(self, sessions, expected):
        trial = Mock(container="same", base=["sudo", "-n","docker","compose"], api="one")
        trial.service_id.side_effect = lambda service: "same" if service == "db" else "two"
        visitor = Mock()
        calls = []
        items = [{"id":i} for i in range(1, 8)]
        def collect(_, port, *args, profile, progress, **kwargs):
            size = 4 if calls else 0
            self.assertEqual(port, s2.POOL_PORT if size else s2.PORT)
            stages = []
            for name, rate in profile:
                progress("stage_start", {"name":name})
                samples = [dict(visitor=1+j%(rate*5), status=200, error=None, slot=j, request_id=str(j),
                                started_at_utc="", client_ms=4, vm_log=None) for j in range(15*rate)]
                stages.append(dict(name=name, target_rps=rate, window_s=15, stop_reason=None, samples=samples,
                    db_before=dict(sessions=0,stats_reset=None),db_after=dict(sessions=sessions,stats_reset=None),
                    summary=dict(matched_success=len(samples),actual_rps=rate,vm_cpu_pct_peak=50,
                                 vm_mem_available_mib_min=550,status_counts={"200":len(samples)},vm_ms=dict(p95=3))))
            ok = dict(status=200,error=None,db_pool_size=size)
            return dict(conditions={}, version_before=ok, version_after=ok, final_list=ok,
                        final_health={"ready":ok}, stages=stages)
        with tempfile.TemporaryDirectory() as d, patch.object(s2, "published_notices",return_value=items), patch.object(
                s2, "request", return_value=(200,None,dict(items=items,has_next=False))), patch.object(
                s2,"run") as run, patch.object(s2,"get",side_effect=[dict(db_pool_size=0),dict(db_pool_size=4)]), patch.object(
                s2,"collect",collect):
            trial.directory = Path(d)
            result = {"stages":[]}
            status=s2.measure_pair(trial,lambda op,**kw:calls.append((op,kw)),result,[],visitor)
            self.assertEqual(status, expected)
            applied = expected == "complete"
            self.assertEqual([kw["index"] for op,kw in calls if op=="growth-stage"], list(range(11 if applied else 5)))
            self.assertEqual(result["policy_triggered"], applied)
            self.assertEqual(run.call_count, int(applied))
            if applied:
                self.assertEqual(run.call_args.args[0][-1],"pooled")
            self.assertEqual([c.args[0] for c in visitor.activate.call_args_list],[0,4] if applied else [0])
            self.assertEqual(trial.prepare.call_args.kwargs["published"],items)


if __name__ == "__main__":
    unittest.main()
