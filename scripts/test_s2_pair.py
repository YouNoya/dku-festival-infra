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

    def test_pair_reuses_database(self):
        trial = Mock(container="same", base=["sudo", "-n","docker","compose"],api="one")
        trial.service_id.side_effect = lambda service: "same" if service == "db" else "two"
        calls = []
        def collect(*args, profile, progress, **kwargs):
            size = 4 if calls else 0
            for name, rate in profile:
                progress("stage_start", {"name":name})
            ok = dict(status=200,error=None,db_pool_size=size)
            return dict(conditions={}, version_before=ok,version_after=ok, final_list=ok,final_health={"ready":ok},
                        stages=[dict(name=k,target_rps=v,window_s=15,stop_reason=None,samples=[],
                            summary=dict(matched_success=0,actual_rps=0,vm_cpu_pct_peak=None,vm_mem_available_mib_min=None))
                            for k,v in profile])
        with tempfile.TemporaryDirectory() as d, patch.object(s2,"request",
                return_value=(200,None,dict(items=[{}]*6,has_next=False))), patch.object(s2,"run") as run, patch.object(
                s2,"get",side_effect=[dict(db_pool_size=0),dict(db_pool_size=4)]), patch.object(s2,"collect",collect):
            trial.directory = Path(d)
            status=s2.measure_pair(trial,lambda op,**kw:calls.append(kw["index"]),{"stages":[]},[])
            self.assertEqual(status,"complete")
            self.assertEqual(calls, list(range(11)))
            self.assertIn("NOTICES_DB_POOL_SIZE=4",run.call_args.args[0])
            self.assertEqual(run.call_args.args[0][-1],"api")
            self.assertEqual(len(trial.prepare.call_args.kwargs["festival"]),6)


if __name__ == "__main__":
    unittest.main()
