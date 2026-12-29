"""在一次性私有副本上调用真实查询和选稿读取方。不装模型端，不提交任务。"""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from harness import Harness
from harness.controlled import ControlledExecutor
from studio.app import Studio
from studio.desk import Desk


def consumers(db, views, scratch):
    project, = {v.case["project"] for v in views}
    operator, = {db.execute("SELECT operator FROM runs WHERE run_id=?", (v.run,)).fetchone()[0] for v in views}
    with TemporaryDirectory(dir=scratch) as tmp:
        home = Path(tmp)
        with closing(sqlite3.connect(home / "harness.sqlite3")) as private:
            db.backup(private)
            harness = Harness(home, operator, project, ControlledExecutor(home / "controlled"))
            for view in views:
                refs = {r for group in view.refs.values() for r in group.values()} | set(view.case["files"])
                for row in view.case["requests"]:
                    refs.update(row[k] for k in ("task_ref", "sent_ref", "raw_ref") if row[k])
                for ref in refs:
                    if (raw := view.store.raw(ref)) is not None:
                        (home / "originals" / ref).write_bytes(raw)

            def requests():
                return private.execute("SELECT request_id,attempts,state,settled FROM requests ORDER BY rowid").fetchall()

            before = requests()
            studio = Studio(harness)
            results = {}
            for view in views:
                run = view.run
                current = studio.query(run)
                result = {key: current.get(key) for key in ("status", "reasons", "complete", "fulfilled",
                          "compared", "lacking", "requirements", "locks", "due", "promised", "gaps")}
                if current["status"] == "OK":
                    desk = Desk(studio, run, stand_in=True)
                    def page(options):
                        state = desk.state(options)
                        return {k: state[k] for k in ("status", "listed", "groups", "receipt", "complete", "fulfilled",
                                                      "lacking", "compared", "delivery")}
                    result["normal"] = page({})
                    result["limited"] = page({"total": ["3"]})
                    result["restored"] = page({})
                    result["history"] = page({"delivery": [view.case["delivery"]["key"]]})
                results[run] = result
            if before != requests():
                raise ValueError("读取改变了请求或消耗")
            return results
